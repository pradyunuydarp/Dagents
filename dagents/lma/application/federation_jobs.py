"""The site's side of a federated round, as an LMA serves it to the GMA.

The GMA offers each selected site a job, then asks it to execute the job if
the site accepted. Before any data is read, this service gathers the facts
only the site knows, such as the digest of the job's model parameters, and the
planner decides (``dagentsc federation job check``). It checks, in this order:

1. this is the first job offered for the round, or the job the site accepted;
2. the job is addressed to this site, for the round its manifest names, and
   the manifest is for this site's condition;
3. the job's task is the task of the round's phase;
4. the job carries a model, for the manifest's model version and digest; a
   model kind the site's extensions contribute runs it; the parameters match
   their digest; the manifest's training code digest is the code the kind
   runs; and a training job's kind can be trained;
5. the site has a label for a job that needs one;
6. the job's digest is the one the planner computes from the manifest;
7. the site produces the round's feature contract, and approved at least one
   of its fields.

Then :class:`LocalFederatedWorker` runs the ``before_train`` Guard with the
site's cohort size.

A refusal at any step is an answer, not an error. It is recorded in the
site's audit chain and in the job log. A planner failure refuses the job.

Executing asks the planner again and runs :class:`LocalFederatedWorker` on
the Guard's payload. A training job's clipped update goes to the update
channel, which sends it to the GMA's update store; the result carries only its
norm and digest. Each accepted offer can be executed once, with the same job.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import logging
import threading
from typing import Any, Callable

from dagents.common.application.federation_worker import LocalFederatedWorker, LocalRunOutcome, UpdateChannel
from dagents.common.application.job_check import JOB_NOT_CHECKED, JobAnswer, JobChecks
from dagents.common.application.ports import JobLog
from dagents.common.domain.errors import ModelVerificationError, RoundConflict
from dagents.common.domain.federation import (
    FederatedJob,
    JobAcceptance,
    JobModel,
    JobRun,
    SiteResult,
)
from dagents.common.domain.site import JobLogEntry
from dagents.common.extensions import ExtensionError, ModelKind, TrainingOutcome
from dagents.common.infrastructure.dagents_runner import PlannerUnavailableError
from dagents.lma.application.site_service import SiteService, has_label

logger = logging.getLogger(__name__)

#: How many rounds the service remembers: offered rounds and accepted jobs.
REMEMBERED_ROUNDS = 1024

#: Refusals of the call itself, which the caller gets as a 409. Every other refusal is the site's answer to the job.
_STEP_REFUSALS = frozenset({"already_offered", "not_accepted", "job_differs"})

#: Builds the update channel for a trainable model kind.
ChannelFactory = Callable[[ModelKind], UpdateChannel]


def _canonical(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class SourceDataSource:
    """The records a job at this site may consider: the site's records, read now.

    The label is kept for evaluation and training, which need it, and stays at
    the site: the job returns metrics and a bounded update, never rows. The
    label is removed for profile jobs, so profiling code never reads an
    individual outcome.
    """

    def __init__(self, site: SiteService) -> None:
        self._site = site

    def records(self, job: FederatedJob) -> list[dict[str, Any]]:
        rows = self._site.job_records()
        label = self._site.label_field
        if job.task == "profile" and label is not None:
            return [{key: value for key, value in row.items() if key != label} for row in rows]
        return rows

    def cohort_size(self, job: FederatedJob) -> int:
        return len(self._site.job_records())


class KindRunner:
    """What a site computes for each task, on the Guard's payload.

    - ``profile``: :meth:`SiteService.profile_metrics`.
    - ``evaluate``: the model kind's ``evaluate`` on the labelled records of
      the payload. ``examples`` is how many there are.
    - ``train``: the model kind's ``train`` on the labelled records of the
      payload. The update goes to the worker, which bounds it with the Guard.
    """

    def __init__(self, site: SiteService, kind: ModelKind | None, model: JobModel | None) -> None:
        self._site = site
        self._kind = kind
        self._model = model

    def run(self, job: FederatedJob, records: list[dict[str, Any]]) -> LocalRunOutcome:
        pointer = f"site-local://{self._site.site_id}/rounds/{job.round_id}/evidence"
        if job.task == "profile":
            return LocalRunOutcome(metrics=self._site.profile_metrics(records), examples=len(records), evidence_pointer=pointer)
        if self._kind is None or self._model is None:
            raise ModelVerificationError("the job carries no model")
        label = self._site.label_field
        labelled = [record for record in records if has_label(record, label)]
        if job.task == "evaluate":
            metrics = self._kind.evaluate(self._model.params, labelled, label)
            return LocalRunOutcome(metrics=_floats(metrics), examples=len(labelled), evidence_pointer=pointer)
        outcome = self._kind.train(self._model.params, labelled, label)  # type: ignore[attr-defined]
        if not isinstance(outcome, TrainingOutcome):
            outcome = TrainingOutcome.model_validate(outcome)
        return LocalRunOutcome(
            metrics=_floats(outcome.metrics),
            examples=outcome.examples,
            evidence_pointer=pointer,
            update=dict(outcome.update) if outcome.update is not None else None,
        )


def _floats(metrics: dict[str, Any]) -> dict[str, float]:
    return {str(name): float(value) for name, value in metrics.items()}


@dataclass(frozen=True)
class _Accepted:
    fingerprint: str


class FederationJobService:
    """Offers, executions and the job log of one site.

    Params:
    - `site`: the site's service: identity, records, Guard and model kinds.
    - `job_log`: where each refusal and each result is recorded.
    - `channel_factory`: builds the update channel for a trainable kind.
      Without one, a training job is refused by the worker, because the only
      other place for the update is the result the coordinator reads.
    """

    def __init__(
        self,
        site: SiteService,
        *,
        job_log: JobLog,
        channel_factory: ChannelFactory | None = None,
    ) -> None:
        self._site = site
        self._log = job_log
        self._channels = channel_factory
        self._checks = JobChecks(site.governance.decisions)
        self._lock = threading.Lock()
        self._offered: OrderedDict[str, None] = OrderedDict()
        self._accepted: OrderedDict[str, _Accepted] = OrderedDict()

    @property
    def site_id(self) -> str:
        return self._site.site_id

    # --- Offer -----------------------------------------------------------------

    def offer(self, job: FederatedJob) -> JobAcceptance:
        """Check the job before any data is read. Raises :class:`RoundConflict` for a second offer of a round."""
        with self._lock:
            already_offered = job.round_id in self._offered
            self._offered[job.round_id] = None
            while len(self._offered) > REMEMBERED_ROUNDS:
                self._offered.popitem(last=False)

        facts, kind, model = self._facts(job)
        try:
            answer = self._ask(job, {"kind": "offer", "already_offered": already_offered}, facts)
        except PlannerUnavailableError:
            logger.warning("site %s: the planner could not check the job for round %s", self.site_id, job.round_id)
            return self._declined(job, JOB_NOT_CHECKED, verified_digest=False)
        if not answer.allowed:
            return self._declined(job, answer.reason, verified_digest=answer.digest_verified)

        assert kind is not None  # the planner permits only a kind this site has
        acceptance = self._worker(kind, model).offer(job, answer)
        if acceptance.accepted:
            with self._lock:
                self._accepted[job.round_id] = _Accepted(_canonical(job.model_dump(mode="json")))
                while len(self._accepted) > REMEMBERED_ROUNDS:
                    self._accepted.popitem(last=False)
        else:
            self._log_refusal(job, acceptance.reason)
        return acceptance

    def _declined(self, job: FederatedJob, reason: str, *, verified_digest: bool) -> JobAcceptance:
        self._log_refusal(job, reason)
        return JobAcceptance(
            round_id=job.round_id,
            site_id=self.site_id,
            accepted=False,
            reason=reason,
            verified_digest=verified_digest,
            feature_contract_version=self._site.feature_contract_version,
        )

    def _facts(self, job: FederatedJob) -> tuple[dict[str, Any], ModelKind | None, JobModel | None]:
        """What this site finds out about the job's model, with the kind and the model when it has them.

        It computes digests and looks the model kind up. It compares nothing:
        whether the facts fit the round is the planner's decision.
        """
        try:
            model = JobModel.from_parameters(job.parameters)
        except ValueError:
            return {"state": "malformed"}, None, None
        if model is None:
            return {"state": "missing"}, None, None
        facts: dict[str, Any] = {
            "state": "given",
            "version": model.version,
            "digest": model.digest,
            "kind": model.kind,
        }
        try:
            kind = self._site.registry.model_kind(model.kind)
        except ExtensionError:
            return {**facts, "runtime": "unknown_kind"}, None, model
        try:
            digest = kind.parameter_digest(model.params)
        except (ModelVerificationError, TypeError, ValueError) as error:
            return {**facts, "runtime": "invalid_parameters", "parameter_error": str(error)}, kind, model
        return (
            {
                **facts,
                "runtime": "known_kind",
                "parameter_digest": digest,
                "code_digest": kind.code_digest(),
                "trainable": bool(getattr(kind, "trainable", False)),
            },
            kind,
            model,
        )

    def _ask(self, job: FederatedJob, step: dict[str, Any], facts: dict[str, Any]) -> JobAnswer:
        """The planner's answer about the job. Raises :class:`RoundConflict` when the step itself is refused."""
        site = self._site
        answer = self._checks.check(
            job,
            step,
            facts,
            {
                "site_id": site.site_id,
                "condition_id": site.condition_id,
                "feature_contract_version": site.feature_contract_version,
                "approved_fields": list(site.approved_fields),
                "has_label": site.label_field is not None,
                "round_digest": None,
            },
        )
        if answer.refusal in _STEP_REFUSALS:
            raise RoundConflict(answer.reason)
        return answer

    def _worker(self, kind: ModelKind, model: JobModel | None) -> LocalFederatedWorker:
        site = self._site
        trainable = bool(getattr(kind, "trainable", False))
        return LocalFederatedWorker(
            site_id=site.site_id,
            governance=site.governance,
            data_source=SourceDataSource(site),
            runner=KindRunner(site, kind, model),
            classification_id=site.classification.classification_id,
            feature_contract_version=site.feature_contract_version,
            approved_fields=site.approved_fields,
            approved_purposes=site.approved_purposes,
            update_channel=self._channels(kind) if trainable and self._channels is not None else None,
            update_digest=kind.update_digest if trainable else None,  # type: ignore[attr-defined]
        )

    # --- Execute -----------------------------------------------------------------

    def execute(self, job: FederatedJob) -> SiteResult:
        """Run an accepted job once. Raises :class:`RoundConflict` for a job this site did not accept, or ran already."""
        with self._lock:
            accepted = self._accepted.pop(job.round_id, None)
        if accepted is None:
            which = "none"
        elif accepted.fingerprint == _canonical(job.model_dump(mode="json")):
            which = "this_job"
        else:
            which = "another_job"
        facts, kind, model = self._facts(job)
        try:
            answer = self._ask(job, {"kind": "run", "accepted": which}, facts)
        except PlannerUnavailableError:
            result = self._ended(job, "rejected", JOB_NOT_CHECKED)
            self._log_result(job, result)
            return result
        if not answer.allowed:
            result = self._ended(job, "rejected", answer.reason)
            self._log_result(job, result)
            return result

        assert kind is not None  # the planner permits only a kind this site has
        try:
            result = self._worker(kind, model).execute(job, answer)
        except (ModelVerificationError, ExtensionError) as error:
            result = self._ended(job, "rejected", str(error))
            self._checks.refuse(job, str(error))
        except Exception as error:  # noqa: BLE001 - a local failure is a failed result, never a crash
            logger.warning(
                "site %s: the local run of round %s failed with %s", self.site_id, job.round_id, type(error).__name__
            )
            result = self._ended(job, "failed", f"the local run failed ({type(error).__name__})")
            self._checks.refuse(job, str(result.refusal_reason))
        self._log_result(job, result)
        return result

    # --- Run ---------------------------------------------------------------------

    def run(self, job: FederatedJob) -> JobRun:
        """Offer the job and, when the site accepts it, execute it: the two steps of :meth:`offer` and :meth:`execute`.

        A refused job has no result. Raises what :meth:`offer` and
        :meth:`execute` raise, such as :class:`RoundConflict` for a round this
        site was offered before.
        """
        acceptance = self.offer(job)
        if not acceptance.accepted:
            return JobRun(acceptance=acceptance)
        return JobRun(acceptance=acceptance, result=self.execute(job))

    def _ended(self, job: FederatedJob, participation: str, reason: str) -> SiteResult:
        return SiteResult(
            round_id=job.round_id,
            site_id=self.site_id,
            job_digest=job.manifest_digest,
            participation=participation,  # type: ignore[arg-type]
            code_verified=False,
            privacy_checks_passed=False,
            contributed_examples=0,
            metrics={},
            local_evidence_pointer=f"site-local://{self.site_id}/{job.round_id}#refused:{reason}",
            refusal_reason=reason,
        )

    # --- The job log -------------------------------------------------------------

    def _log_refusal(self, job: FederatedJob, reason: str) -> None:
        self._log.append(
            JobLogEntry(
                round_id=job.round_id,
                phase=job.manifest.phase,
                participation="rejected",
                contributed_examples=0,
                job_digest=job.manifest_digest,
                metrics={},
                reason=reason or "the site refused the job",
            )
        )

    def _log_result(self, job: FederatedJob, result: SiteResult) -> None:
        self._log.append(
            JobLogEntry(
                round_id=job.round_id,
                phase=job.manifest.phase,
                participation=result.participation,
                contributed_examples=result.contributed_examples,
                update_norm=result.update_norm,
                update_digest=result.update_digest,
                job_digest=result.job_digest,
                metrics=dict(result.metrics),
                reason=result.refusal_reason,
            )
        )

    def recent(self, limit: int = 20) -> list[JobLogEntry]:
        """The site's job log, newest first."""
        return self._log.recent(limit)
