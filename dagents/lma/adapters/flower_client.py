"""An LMA as a Flower ClientApp: jobs arrive as Flower messages, and the answers leave as replies.

:func:`create_client_app` builds the ``ClientApp`` an application names in its
Flower app. For a job message it calls the LMA's
:class:`~dagents.lma.application.federation_jobs.FederationJobService`, the
service behind ``POST /api/v1/federation/jobs:run``, so the site makes the
same checks and its Guard stands at the same boundaries: ``before_train``,
``before_read`` and ``before_send``.

**What the reply holds.** The site's acceptance and result, with the update's
digest and norm. The update itself is added in a record of its own, only when
the training job completed and only as the vector the ``before_send`` Guard
returned (:class:`ReplyUpdateChannel`). The raw update has no way out: the
channel never receives it. An error becomes a code, and its text goes to the
site's log without addresses.

**Settings.** Without ``build``, the LMA is built from the ``LMA_*`` variables
of the SuperNode's environment, as the LMA service is.

**One process per message.** With ``--isolation subprocess``, the default, a
SuperNode starts a new process for each message. An audit chain or a job log
in memory ends with that process, and so does the site's memory of the rounds
it was offered. Keep the first two in Postgres (``LMA_AUDIT_TABLE``,
``LMA_JOB_LOG_TABLE``); an LMA built from settings logs a warning for each one
that is not set.

**Who sends the code.** Flower sends the app's code from the run to the
SuperNodes, so a run could bring a ClientApp without this module. A site
should accept only apps that parties it trusts have signed
(``flower-supernode --trusted-entities``).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Mapping, Sequence

from dagents.common.domain.errors import DagentsError
from dagents.common.domain.federation import FederatedJob, JobRun
from dagents.common.extensions import ModelKind
from dagents.common.infrastructure.agent_client import without_addresses
from dagents.common.infrastructure.flower_messages import (
    JOB_ACTION,
    JOB_MESSAGE_TYPES,
    REGISTRATION_ACTION,
    UnreadableMessage,
    error_content,
    new_client_app,
    read_job,
    registration_content,
    require_flower,
    run_content,
)
from dagents.lma.adapters.http_update_channel import UpdateChannelError
from dagents.lma.application.federation_jobs import ChannelFactory
from dagents.lma.config import Settings
from dagents.lma.di import LmaDeps, LmaRuntime, build_runtime

logger = logging.getLogger(__name__)

#: Builds the site's LMA around the channel its updates go to.
RuntimeBuilder = Callable[[ChannelFactory], LmaRuntime]


class ReplyUpdateChannel:
    """Holds a training job's bounded update until the reply to the job is written.

    The worker hands a channel the vector the ``before_send`` Guard returned,
    never the runner's raw output. Each update can be taken once.
    """

    def __init__(self) -> None:
        self._held: dict[tuple[str, str], tuple[str, dict[str, float]]] = {}
        self._lock = threading.Lock()

    def for_kind(self, kind: ModelKind) -> _KindChannel:
        """The channel for jobs whose model is of this kind."""
        return _KindChannel(self, kind)

    def hold(self, job: FederatedJob, digest: str, update: dict[str, float]) -> None:
        """Keep the update for the reply to this job."""
        with self._lock:
            self._held[(job.round_id, job.manifest_digest)] = (digest, update)

    def take(self, job: FederatedJob) -> tuple[str, dict[str, float]] | None:
        """The digest and the update held for this job, which are then no longer held."""
        with self._lock:
            return self._held.pop((job.round_id, job.manifest_digest), None)


class _KindChannel:
    def __init__(self, held: ReplyUpdateChannel, kind: ModelKind) -> None:
        self._held = held
        self._kind = kind

    def submit(self, job: FederatedJob, update: Mapping[str, float]) -> str:
        """Hold the update for the reply and return the model kind's digest of it."""
        if job.task != "train":
            raise UpdateChannelError("only a training job sends a model update")
        checked = dict(self._kind.check_update(update))  # type: ignore[attr-defined]
        digest = str(self._kind.update_digest(checked))  # type: ignore[attr-defined]
        self._held.hold(job, digest, checked)
        return digest


def _runtime_from_env(channel_factory: ChannelFactory) -> LmaRuntime:
    settings = Settings.from_env()
    for name, table in (("LMA_AUDIT_TABLE", settings.audit_table), ("LMA_JOB_LOG_TABLE", settings.job_log_table)):
        if table is None:
            logger.warning("%s is not set: what it would keep ends with this ClientApp process", name)
    return build_runtime(settings, LmaDeps(channel_factory=channel_factory))


class _Site:
    """The site's LMA, built when the first message arrives."""

    def __init__(self, build: RuntimeBuilder) -> None:
        self._build = build
        self._updates = ReplyUpdateChannel()
        self._runtime: LmaRuntime | None = None
        self._lock = threading.Lock()

    def runtime(self) -> LmaRuntime:
        with self._lock:
            if self._runtime is None:
                runtime = self._build(self._updates.for_kind)
                if runtime.site is None or runtime.jobs is None:
                    runtime.close()
                    raise ValueError("a Flower ClientApp needs an LMA started for a site: set LMA_SITE_ID")
                self._runtime = runtime
            return self._runtime

    def run(self, message: Any) -> Any:
        job = read_job(message.content)
        if message.metadata.message_type != JOB_MESSAGE_TYPES[job.task]:
            raise UnreadableMessage("the message's type is not the type of its job")
        jobs = self.runtime().jobs
        assert jobs is not None  # checked by runtime()
        try:
            answer = jobs.run(job)
        finally:
            held = self._updates.take(job)
        return run_content(answer, _update_to_send(answer, held))

    def register(self, message: Any) -> Any:
        site = self.runtime().site
        assert site is not None  # checked by runtime()
        return registration_content(site.registration())


def _update_to_send(answer: JobRun, held: tuple[str, dict[str, float]] | None) -> dict[str, float] | None:
    """The held update, when the job completed and its result names this update's digest."""
    result = answer.result
    if held is None or result is None or result.participation != "completed":
        return None
    digest, update = held
    return update if result.update_digest == digest else None


def create_client_app(build: RuntimeBuilder | None = None, *, mods: Sequence[Any] = ()) -> Any:
    """Build the Flower ``ClientApp`` that runs a site's federated jobs.

    Params:
    - `build`: builds the LMA. It gets the channel factory to put into
      ``LmaDeps.channel_factory``. Without it, the LMA is built from the
      ``LMA_*`` variables.
    - `mods`: Flower mods for every message. A mod sees what the message and
      the reply hold, never the site's records.

    Raises :class:`~dagents.common.infrastructure.flower_messages.FlowerNotInstalledError`
    without Flower.
    """
    flower = require_flower()
    app = new_client_app(list(mods))
    site = _Site(build or _runtime_from_env)

    def answering(answer: Callable[[Any], Any]) -> Callable[[Any, Any], Any]:
        def handler(message: Any, context: Any) -> Any:
            return flower.Message(_answer(answer, message), reply_to=message)

        return handler

    for register in (app.train, app.evaluate, app.query):
        register(JOB_ACTION)(answering(site.run))
    app.query(REGISTRATION_ACTION)(answering(site.register))
    return app


def _answer(answer: Callable[[Any], Any], message: Any) -> Any:
    """The reply's content. An error is logged here and becomes a code, so Flower never sends its text."""
    try:
        return answer(message)
    except UnreadableMessage as error:
        logger.warning("a Flower message was refused: %s", error)
        return error_content("invalid_request")
    except DagentsError as error:
        logger.warning("a Flower message failed (%s): %s", error.code, without_addresses(str(error)))
        return error_content(error.code)
    except Exception as error:  # noqa: BLE001 - whatever the site raised, only a code may leave it
        logger.error("a Flower message failed: %s: %s", type(error).__name__, without_addresses(str(error)))
        return error_content("server_error")


__all__ = ["ReplyUpdateChannel", "RuntimeBuilder", "create_client_app"]
