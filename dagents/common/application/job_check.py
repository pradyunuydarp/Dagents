"""Ask the planner whether a site takes a round's job, and record the refusal.

A site checks a job before any data is read: that the job is addressed to it,
that its model and code are the ones the round names, that the round digest is
the manifest's, and that the site can produce what the round asks for. Those
rules are in the planner (``dagentsc federation job check``). The caller
gathers the facts only the site knows; :class:`JobChecks` asks and records.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, ValidationError

from dagents.common.application.decision_log import CheckAnswer, DecisionLog, check_summary, parse_check
from dagents.common.domain.federation import FederatedJob
from dagents.common.infrastructure.dagents_runner import PlannerUnavailableError, check_job

#: The reason a site gives when its planner could not check the job.
JOB_NOT_CHECKED = "the site could not check the job with its planner, so it refuses the job"

#: The model facts of a caller that leaves the model to its runner.
MODEL_NOT_CHECKED: dict[str, Any] = {"state": "not_checked"}


class JobAnswer(CheckAnswer):
    """The planner's answer about one job.

    ``digest_verified`` says whether the job's digest is the one the planner
    computed from the manifest. ``permitted_fields`` are the fields a
    permitted job may touch at this site.
    """

    digest_verified: bool
    permitted_fields: list[str] = Field(default_factory=list)


class JobChecks:
    """The checks before a site takes or runs a job.

    Params:
    - `decisions`: the site's audit chain, where refusals are recorded. A
      permitted job is recorded by the Guard decision that follows it.
    """

    def __init__(self, decisions: DecisionLog) -> None:
        self._decisions = decisions

    def check(
        self, job: FederatedJob, step: dict[str, Any], model: dict[str, Any], site: dict[str, Any]
    ) -> JobAnswer:
        """The planner's answer. A refusal is an answer, not an error.

        Raises :class:`PlannerUnavailableError`, after recording the failure,
        when the planner cannot be run; the caller refuses the job.
        """
        question = {
            "step": step,
            "job": {
                "round_id": job.round_id,
                "site_id": job.site_id,
                "task": job.task,
                "manifest_digest": job.manifest_digest,
                "feature_fields": list(job.feature_fields),
                "manifest": job.manifest.model_dump(mode="json"),
            },
            "model": model,
            "site": site,
        }
        return self._decisions.decide(
            "job_check",
            job.round_id,
            question,
            lambda: _answer(check_job(question)),
            check_summary,
            correlation_id=job.round_id,
            requester_id=job.manifest.study_id,
            record_permit=False,
        )

    def refuse(self, job: FederatedJob, reason: str) -> None:
        """Record why a job ended without a contribution, when neither the planner nor the Guard refused it."""
        self._decisions.refuse(
            "job_check", job.round_id, reason, correlation_id=job.round_id, requester_id=job.manifest.study_id
        )


def _answer(payload: Any) -> JobAnswer:
    parse_check("job check", payload)
    try:
        return JobAnswer.model_validate(payload)
    except ValidationError as error:
        raise PlannerUnavailableError(f"the planner's job check answer has the wrong shape: {error}") from error


__all__ = ["JOB_NOT_CHECKED", "MODEL_NOT_CHECKED", "JobAnswer", "JobChecks"]
