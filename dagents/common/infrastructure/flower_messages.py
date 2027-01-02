"""How a federated job and a site's answer travel as Flower messages.

The GMA's Flower engine
(:mod:`dagents.gma.adapters.flower_federation_engine`) and an LMA's ClientApp
(:mod:`dagents.lma.adapters.flower_client`) share this module, so both read
and write the same records. It is the only module of the package that imports
``flwr``, and it does so when a function first needs it. Flower is optional:
without it, :func:`require_flower` raises :class:`FlowerNotInstalledError`.

| Message | Request | Reply |
|---|---|---|
| ``train.dagents_job``, ``evaluate.dagents_job``, ``query.dagents_job`` | ``dagents.job``: one site's :class:`FederatedJob` as JSON | ``dagents.run``: the site's :class:`JobRun` as JSON. After a completed training job, also ``dagents.update``: the update the ``before_send`` Guard returned, one 64-bit float per parameter name |
| ``query.dagents_registration`` | empty | ``dagents.registration``: the site's :class:`SiteRegistration` as JSON |

A site that could not run the job replies with ``dagents.error`` instead: one
short code, such as ``conflict`` or ``store_unavailable``, and no detail,
because an error's text can name a database host. The update travels in a
record of its own, so the :class:`JobRun` never holds it.

A record that is missing or cannot be read raises :class:`UnreadableMessage`,
whose text names the record and never its contents.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from types import ModuleType
from typing import Any, Mapping, TypeVar

from pydantic import BaseModel, ValidationError

from dagents.common.domain.federation import FederatedJob, JobRun, SiteRegistration

JOB_ACTION = "dagents_job"
REGISTRATION_ACTION = "dagents_registration"

#: The Flower message type each task is sent as. Flower allows only
#: ``train``, ``evaluate`` and ``query``, so a profile job is a query.
JOB_MESSAGE_TYPES: dict[str, str] = {
    "train": f"train.{JOB_ACTION}",
    "evaluate": f"evaluate.{JOB_ACTION}",
    "profile": f"query.{JOB_ACTION}",
}
REGISTRATION_MESSAGE_TYPE = f"query.{REGISTRATION_ACTION}"

JOB_RECORD = "dagents.job"
RUN_RECORD = "dagents.run"
UPDATE_RECORD = "dagents.update"
REGISTRATION_RECORD = "dagents.registration"
ERROR_RECORD = "dagents.error"

_CODE = re.compile(r"[a-z][a-z_]{0,39}")

M = TypeVar("M", bound=BaseModel)


class FlowerNotInstalledError(RuntimeError):
    """``flwr`` is missing, or is a version without the API this package uses."""


class UnreadableMessage(ValueError):
    """A Flower message does not hold the records Dagents sends."""


def require_flower() -> ModuleType:
    """Import ``flwr.app`` and return it. Raises :class:`FlowerNotInstalledError` when it cannot be used."""
    try:
        import flwr.app
        import flwr.clientapp
        import flwr.serverapp  # noqa: F401 - checked here so a caller gets one clear error
    except ImportError as error:
        raise FlowerNotInstalledError(
            'running rounds over Flower needs flwr 1.47: pip install "dagents[flower]"'
        ) from error
    return flwr.app


def new_client_app(mods: list[Any]) -> Any:
    """An empty Flower ``ClientApp`` with these mods."""
    require_flower()
    from flwr.clientapp import ClientApp

    return ClientApp(mods=mods)


@dataclass(frozen=True)
class SiteAnswer:
    """A site's reply to a job: ``run`` and, for a completed training job, ``update``; or only ``error``."""

    run: JobRun | None = None
    update: dict[str, float] | None = None
    error: str | None = None


# --- Writing ---------------------------------------------------------------------


def _json_record(model: BaseModel) -> Any:
    return require_flower().ConfigRecord({"json": model.model_dump_json()})


def job_content(job: FederatedJob) -> Any:
    """The content of a job message."""
    return require_flower().RecordDict({JOB_RECORD: _json_record(job)})


def registration_request() -> Any:
    """The content of a registration query: nothing."""
    return require_flower().RecordDict()


def registration_content(registration: SiteRegistration) -> Any:
    """The content of a reply to a registration query."""
    return require_flower().RecordDict({REGISTRATION_RECORD: _json_record(registration)})


def run_content(run: JobRun, update: Mapping[str, float] | None) -> Any:
    """The content of a reply to a job. ``update`` must be the vector the ``before_send`` Guard returned."""
    flower = require_flower()
    content = flower.RecordDict({RUN_RECORD: _json_record(run)})
    if update is not None:
        import numpy

        content[UPDATE_RECORD] = flower.ArrayRecord(
            {name: flower.Array(numpy.asarray(float(value), dtype=numpy.float64)) for name, value in update.items()}
        )
    return content


def error_content(code: str) -> Any:
    """The content of a reply that says only which kind of error stopped the site."""
    flower = require_flower()
    return flower.RecordDict({ERROR_RECORD: flower.ConfigRecord({"code": code})})


# --- Reading ---------------------------------------------------------------------


def _parsed(content: Any, name: str, model: type[M]) -> M:
    record = content.config_records.get(name)
    text = record.get("json") if record is not None else None
    if not isinstance(text, str):
        raise UnreadableMessage(f"the message holds no {name} record")
    try:
        return model.model_validate_json(text)
    except ValidationError:
        # The validation error repeats the values, so it is not passed on.
        raise UnreadableMessage(f"the message's {name} record does not fit its schema") from None


def read_job(content: Any) -> FederatedJob:
    """The job in a job message."""
    return _parsed(content, JOB_RECORD, FederatedJob)


def read_registration(content: Any) -> SiteRegistration:
    """The registration in a reply to a registration query."""
    return _parsed(content, REGISTRATION_RECORD, SiteRegistration)


def read_answer(content: Any) -> SiteAnswer:
    """What a site replied to a job. The caller checks that it belongs to the job it sent."""
    error = content.config_records.get(ERROR_RECORD)
    if error is not None:
        code = error.get("code")
        return SiteAnswer(error=code if isinstance(code, str) and _CODE.fullmatch(code) else "server_error")
    return SiteAnswer(run=_parsed(content, RUN_RECORD, JobRun), update=_read_update(content))


def _read_update(content: Any) -> dict[str, float] | None:
    record = content.array_records.get(UPDATE_RECORD)
    if record is None:
        return None
    update: dict[str, float] = {}
    for name, array in record.items():
        try:
            value = array.numpy()
            if value.shape != () or value.dtype != "float64":
                raise ValueError("not one 64-bit float")
        except Exception:  # noqa: BLE001 - numpy raises several types for bytes it cannot read
            raise UnreadableMessage(f"the message's {UPDATE_RECORD} record holds a value that is not one number") from None
        update[name] = float(value)
    return update


__all__ = [
    "FlowerNotInstalledError",
    "JOB_ACTION",
    "JOB_MESSAGE_TYPES",
    "REGISTRATION_ACTION",
    "REGISTRATION_MESSAGE_TYPE",
    "SiteAnswer",
    "UnreadableMessage",
    "error_content",
    "job_content",
    "new_client_app",
    "read_answer",
    "read_job",
    "read_registration",
    "registration_content",
    "registration_request",
    "require_flower",
    "run_content",
]
