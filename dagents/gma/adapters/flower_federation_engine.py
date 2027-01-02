"""The Flower engine: a federated round whose jobs and answers travel as Flower messages.

Flower carries the messages. The round controller, the planner, each site's
Guard, the update store, the aggregation and the model registry are the ones
the HTTP engine uses. For each site the plan selected, the engine sends one
message with the site's job to the site's Flower node, whose ClientApp
(:mod:`dagents.lma.adapters.flower_client`) offers the job to the site's LMA
and, when the LMA accepts it, runs it. :mod:`dagents.common.infrastructure.flower_messages`
describes the messages.

**Where it runs.** The engine needs a Flower ``Grid``. Flower 1.47 gives a
``Grid`` only to a ``ServerApp``, for the run it belongs to, so the
coordinator's round controller runs inside the ``ServerApp``'s main function.
One run can hold a whole study. The GMA's web app runs outside a Flower run
and cannot use this engine, so ``GMA_ENGINE`` has no value for it.

**What each answer becomes.** Acceptances and results are sorted by site, and
every selected site gets both:

- A site that refuses the job, or whose Guard denies it, gets the result the
  HTTP engine records for it.
- A site with no node, whose node is not connected, whose message Flower did
  not accept, that answers with an error, whose answer cannot be read, or that
  does not answer within ``reply_timeout_s`` gets a ``failed`` result with the
  reason.
- A training answer carries the update the site's ``before_send`` Guard
  returned. The engine computes its digest with the model kind and compares it
  with the digest in the site's result. When they differ, when one of the two
  is missing, or when an answer that should hold no update has one, the site's
  result is ``failed`` and nothing is stored. Otherwise the update goes
  through :class:`~dagents.gma.application.update_intake.UpdateIntake`, as an
  upload over HTTP does: the planner decides whether the round takes it, and
  the audit chain records the answer.

Results show an error's code only. Its text goes to the log, without addresses.

The aggregation is in :mod:`dagents.gma.adapters.stored_update_engine`. The
model kind combines the updates, and no Flower strategy is used.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import time
from typing import Any, Iterable, Mapping, Sequence

from dagents.common.application.federation import FederatedRoundController
from dagents.common.domain.errors import DagentsError
from dagents.common.domain.federation import (
    DispatchCall,
    FederatedJob,
    JobAcceptance,
    JobModel,
    RoundManifest,
    RoundPlan,
    RoundRecord,
    RoundSubmission,
    SiteRegistration,
    SiteResult,
    UpdateUpload,
)
from dagents.common.infrastructure.agent_client import without_addresses
from dagents.common.infrastructure.flower_messages import (
    JOB_MESSAGE_TYPES,
    REGISTRATION_MESSAGE_TYPE,
    SiteAnswer,
    UnreadableMessage,
    job_content,
    read_answer,
    read_registration,
    registration_request,
    require_flower,
)
from dagents.gma.adapters.stored_update_engine import (
    DEFAULT_HISTORY,
    RoundState,
    StoredUpdateEngine,
    failed_result,
    not_accepted,
    round_job,
    site_outcome,
)
from dagents.gma.application.model_registry import ModelRegistry
from dagents.gma.application.update_intake import UpdateIntake
from dagents.gma.infrastructure.update_store import UpdateStore, checked_update

logger = logging.getLogger(__name__)

#: How long the engine waits for the sites' answers to a round.
DEFAULT_REPLY_TIMEOUT_S = 120.0
#: How long the engine waits between two questions to Flower for answers.
DEFAULT_POLL_INTERVAL_S = 0.5


def _check_seconds(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number of seconds above 0")
    return float(value)


class FlowerFederationEngine(StoredUpdateEngine):
    """Send a round's jobs as Flower messages and aggregate the updates that come back.

    Params:
    - `grid`: the ``Grid`` Flower gives the ``ServerApp``'s main function.
    - `nodes`: each site's Flower node id. :func:`discover_sites` finds them.
    - `models`: the model registry. Jobs carry its models; candidates go into it.
    - `updates`: where the sites' updates wait for the aggregation.
    - `reply_timeout_s`: how long to wait for the answers to a round. It is
      also the messages' time to live in Flower.
    - `poll_interval_s`: how long to wait between two questions for answers.
    - `history`, `round_ids_survive_restart`: see :class:`StoredUpdateEngine`.

    Raises :class:`~dagents.common.infrastructure.flower_messages.FlowerNotInstalledError`
    without Flower, and ``ValueError`` when two sites name one node or a
    number of seconds is not above 0.
    """

    name = "flower"

    def __init__(
        self,
        grid: Any,
        *,
        nodes: Mapping[str, int],
        models: ModelRegistry,
        updates: UpdateStore,
        reply_timeout_s: float = DEFAULT_REPLY_TIMEOUT_S,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        history: int = DEFAULT_HISTORY,
        round_ids_survive_restart: bool = False,
    ) -> None:
        require_flower()
        if len(set(nodes.values())) != len(nodes):
            raise ValueError("two sites cannot use one Flower node")
        super().__init__(
            models=models, updates=updates, history=history, round_ids_survive_restart=round_ids_survive_restart
        )
        self._grid = grid
        self._nodes = dict(nodes)
        self._timeout = _check_seconds("reply_timeout_s", reply_timeout_s)
        self._poll = _check_seconds("poll_interval_s", poll_interval_s)
        self._intake: UpdateIntake | None = None

    def use_rounds(self, rounds: FederatedRoundController) -> None:
        """Take the controller that holds the rounds. The controller calls this when it is built around the engine."""
        self._intake = UpdateIntake(rounds, self._models, self._updates)

    def submit_round(self, manifest: RoundManifest, plan: RoundPlan) -> RoundSubmission:
        """Send the round's job to every selected site, and wait for the answers.

        Raises :class:`~dagents.common.domain.errors.ModelVerificationError`
        when the starting model is not in the registry or does not match the
        manifest's digest; no message is sent then.
        """
        model = self._models.load(manifest.model_version, manifest.model_artifact_digest)
        jobs = {site: round_job(manifest, plan, model, site) for site in plan.selected_sites}
        answers = self._ask(jobs)
        state = RoundState()
        outcomes = []
        for site, job in jobs.items():
            reply = answers[site]
            acceptance, result = self._outcome(manifest, plan, model, job, reply)
            outcomes.append((acceptance, result))
            refused = reply.failure is None and not acceptance.accepted and result.participation == "rejected"
            state.calls.append(
                DispatchCall(
                    site_id=site,
                    step="run",
                    status_code=None,
                    ms=reply.ms,
                    outcome="refused" if refused else result.participation,
                )
            )
        return self._submitted(manifest, plan, outcomes, state)

    # --- Messages -------------------------------------------------------------------

    def _ask(self, jobs: Mapping[str, FederatedJob]) -> dict[str, _Reply]:
        """Send each job to its site's node, and return one answer or one failure per site."""
        answers: dict[str, _Reply] = {}
        if not jobs:
            return answers
        try:
            connected = set(self._grid.get_node_ids())
        except Exception as error:  # noqa: BLE001 - Flower documents no error types for its grid
            _log_failure("Flower did not list its nodes", error)
            return {site: _Reply(failure="Flower did not answer") for site in jobs}
        requests: dict[str, tuple[int, str, Any]] = {}
        for site, job in jobs.items():
            node = self._nodes.get(site)
            if node is None:
                answers[site] = _Reply(failure="the site has no Flower node")
            elif node not in connected:
                answers[site] = _Reply(failure="the site's Flower node is not connected")
            else:
                requests[site] = (node, JOB_MESSAGE_TYPES[job.task], job_content(job))
        round_id = next(iter(jobs.values())).round_id
        answers.update(
            _exchange(self._grid, requests, group=round_id, timeout_s=self._timeout, poll_interval_s=self._poll)
        )
        return answers

    # --- Answers --------------------------------------------------------------------

    def _outcome(
        self, manifest: RoundManifest, plan: RoundPlan, model: JobModel, job: FederatedJob, reply: _Reply
    ) -> tuple[JobAcceptance, SiteResult]:
        """The acceptance and the result to record for one site. Stores the update of a valid training answer."""
        if reply.failure is not None:
            return not_accepted(job, f"the job run failed: {reply.failure}")
        try:
            answer = read_answer(reply.content)
        except UnreadableMessage as error:
            logger.warning("site %s, round %s: %s", job.site_id, job.round_id, error)
            return not_accepted(job, "the job run failed: the site's answer could not be read")
        if answer.run is None:
            return not_accepted(job, f"the job run failed: the LMA answered with an error ({answer.error})")
        acceptance, result = site_outcome(job, answer.run)
        problem = self._keep_update(manifest, plan, model, result, answer)
        if problem is not None:
            return acceptance, failed_result(job, problem)
        return acceptance, result

    def _keep_update(
        self, manifest: RoundManifest, plan: RoundPlan, model: JobModel, result: SiteResult, answer: SiteAnswer
    ) -> str | None:
        """Check the update in a site's answer and store it. Returns why the answer cannot count, or ``None``."""
        if self._intake is None:
            raise RuntimeError("the Flower engine works only inside a round controller")
        update = answer.update
        if result.participation != "completed":
            return None if update is None or result.participation == "failed" else "a refused job carried an update"
        if update is None:
            return "the answer names an update digest but holds no update" if result.update_digest else None
        now = int(time.time())
        record = RoundRecord(manifest=manifest, plan=plan, status="dispatched", created_at=now, updated_at=now)
        upload = UpdateUpload(job_digest=result.job_digest, update=update)
        try:
            kind = self._models.kind(model.kind)
            _, digest = checked_update(record, upload, kind)
            if digest != result.update_digest:
                return "the update's digest is not the digest the site reported"
            self._intake.store(result.round_id, result.site_id, upload)
        except DagentsError as error:
            _log_failure(f"site {result.site_id}, round {result.round_id}", error)
            return f"the update was not stored ({error.code})"
        return None


# ---------------------------------------------------------------------------
# Which node speaks for which site
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowerSite:
    """One site's Flower node and the enrolment its LMA answered with."""

    node_id: int
    registration: SiteRegistration


def discover_sites(
    grid: Any,
    *,
    sites: Sequence[str],
    timeout_s: float = DEFAULT_REPLY_TIMEOUT_S,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
) -> dict[str, FlowerSite]:
    """Ask each connected node which site it serves, and return the expected sites that answered, in id order.

    This is enrolment, not a round: every connected node gets a query, and no
    job is sent. It returns when every site in ``sites`` has answered, and at
    the latest after ``timeout_s``, so it also waits for nodes that connect
    late. The caller registers the enrolments with the round controller and
    gives the node ids to :class:`FlowerFederationEngine`.

    A node that names a site not in ``sites`` is left out, and so is a site
    that two nodes name, each with a warning. A node's answer is its own
    claim. Only Flower's SuperNode authentication shows which party runs a
    node, so a deployment should turn it on. An error Flower raises while it
    lists its nodes is raised here too.
    """
    require_flower()
    timeout = _check_seconds("timeout_s", timeout_s)
    poll = _check_seconds("poll_interval_s", poll_interval_s)
    deadline = time.monotonic() + timeout
    asked: set[int] = set()
    claims: dict[str, list[FlowerSite]] = {}
    exchange = _Exchange(grid, group="dagents-enrolment", ttl_s=timeout)
    while True:
        new = [node for node in grid.get_node_ids() if node not in asked]
        asked.update(new)
        exchange.send({str(node): (node, REGISTRATION_MESSAGE_TYPE, registration_request()) for node in new})
        exchange.receive()
        for name, reply in exchange.take().items():
            found = _claimed_site(int(name), reply)
            if found is None:
                continue
            if found.registration.site_id not in sites:
                logger.warning("Flower node %s names a site that is not expected", name)
                continue
            claims.setdefault(found.registration.site_id, []).append(found)
        if (not exchange.waiting and set(claims) >= set(sites)) or time.monotonic() >= deadline:
            break
        time.sleep(min(poll, max(0.0, deadline - time.monotonic())))
    for site, found_nodes in claims.items():
        if len(found_nodes) > 1:
            logger.warning("%s Flower nodes name the site %s; it is left out", len(found_nodes), site)
    return {site: claims[site][0] for site in sorted(claims) if len(claims[site]) == 1}


def _claimed_site(node: int, reply: _Reply) -> FlowerSite | None:
    if reply.failure is not None:
        logger.warning("Flower node %s did not enrol: %s", node, reply.failure)
        return None
    try:
        return FlowerSite(node_id=node, registration=read_registration(reply.content))
    except UnreadableMessage as error:
        logger.warning("Flower node %s did not enrol: %s", node, error)
        return None


# ---------------------------------------------------------------------------
# Sending and receiving
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Reply:
    """A reply's content, or why there is none. ``ms`` is the time from sending to reading it."""

    content: Any = None
    failure: str | None = None
    ms: float = 0.0


def _log_failure(what: str, error: BaseException) -> None:
    logger.warning("%s: %s: %s", what, type(error).__name__, without_addresses(str(error)))


class _Exchange:
    """Messages sent through a grid and the replies to them, by the name the caller gives each message.

    Flower's own ``Grid.send_and_receive`` waits 3 seconds between two
    questions and returns no reason for a missing reply, so this class uses
    ``push_messages`` and ``pull_messages``. No method raises for a grid that
    fails: each message that waits for a reply gets a failure.
    """

    def __init__(self, grid: Any, *, group: str, ttl_s: float) -> None:
        self._grid = grid
        self._group = group
        self._ttl = ttl_s
        self._sent: dict[str, tuple[str, int, float]] = {}
        self._replies: dict[str, _Reply] = {}

    @property
    def waiting(self) -> bool:
        """Whether a message has no reply yet."""
        return bool(self._sent)

    def take(self) -> dict[str, _Reply]:
        """The replies since the last call."""
        replies, self._replies = self._replies, {}
        return replies

    def send(self, requests: Mapping[str, tuple[int, str, Any]]) -> None:
        """Send one message per entry: the node, the message type and the content."""
        if not requests:
            return
        message = require_flower().Message
        started = time.monotonic()
        try:
            ids = list(
                self._grid.push_messages(
                    [
                        message(content, node, kind, ttl=self._ttl, group_id=self._group)
                        for node, kind, content in requests.values()
                    ]
                )
            )
        except Exception as error:  # noqa: BLE001 - Flower documents no error types for its grid
            _log_failure("Flower did not take the messages", error)
            ids = []
        if len(ids) != len(requests):
            ids = [""] * len(requests)
        for (name, (node, _, _)), message_id in zip(requests.items(), ids):
            if message_id:
                self._sent[message_id] = (name, node, started)
            else:
                self._replies[name] = _Reply(failure="Flower did not accept the message")

    def receive(self) -> None:
        """Ask the grid once for replies."""
        if not self._sent:
            return
        try:
            messages: Iterable[Any] = list(self._grid.pull_messages(list(self._sent)))
        except Exception as error:  # noqa: BLE001 - Flower documents no error types for its grid
            _log_failure("Flower did not return the answers", error)
            self._fail("Flower did not return the answer")
            return
        for reply in messages:
            sent = self._sent.pop(reply.metadata.reply_to_message_id, None)
            if sent is None:
                continue
            name, node, started = sent
            elapsed = (time.monotonic() - started) * 1000.0
            if reply.has_error():
                logger.warning(
                    "Flower node %s answered with error %s: %s",
                    node,
                    reply.error.code,
                    without_addresses(str(reply.error.reason)),
                )
                self._replies[name] = _Reply(failure=f"Flower answered with error {reply.error.code}", ms=elapsed)
            elif reply.metadata.src_node_id != node:
                self._replies[name] = _Reply(failure="another Flower node answered", ms=elapsed)
            else:
                self._replies[name] = _Reply(content=reply.content, ms=elapsed)

    def give_up(self) -> None:
        """Record every message without a reply as not answered in time."""
        self._fail(f"no answer within {self._ttl:g} s")

    def _fail(self, reason: str) -> None:
        now = time.monotonic()
        for name, _, started in self._sent.values():
            self._replies[name] = _Reply(failure=reason, ms=(now - started) * 1000.0)
        self._sent.clear()


def _exchange(
    grid: Any,
    requests: Mapping[str, tuple[int, str, Any]],
    *,
    group: str,
    timeout_s: float,
    poll_interval_s: float,
) -> dict[str, _Reply]:
    """Send the messages and wait for the replies, for at most ``timeout_s``. Every name gets a :class:`_Reply`."""
    exchange = _Exchange(grid, group=group, ttl_s=timeout_s)
    deadline = time.monotonic() + timeout_s
    exchange.send(requests)
    exchange.receive()
    while exchange.waiting and time.monotonic() < deadline:
        time.sleep(min(poll_interval_s, max(0.0, deadline - time.monotonic())))
        exchange.receive()
    exchange.give_up()
    return exchange.take()


__all__ = [
    "DEFAULT_POLL_INTERVAL_S",
    "DEFAULT_REPLY_TIMEOUT_S",
    "FlowerFederationEngine",
    "FlowerSite",
    "discover_sites",
]
