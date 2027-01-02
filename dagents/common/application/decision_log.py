"""Record the planner's coordination decisions in the tamper-evident audit log.

The Ethical Guard records what it decides at the four boundaries. The planner
answers other questions as well: which sites join a round, whether their
results may be combined, whether a candidate passes its release gates, how a
model version's status changes, and what happens to a round that a restart left
unfinished. It also checks each policy, job and round step before it goes
ahead. :class:`DecisionLog` writes one :class:`AuditRecord` for each decision,
in the same digest chain and with the same planner identity.

Rules:

- **Recorded before it is acted on.** :meth:`DecisionLog.decide` returns the
  answer only after its record is stored. When the log cannot be written, the
  error is raised and the caller does nothing with the answer.
- **A planner failure is recorded too**, as a denial, and then raised.
- **Every refusal is recorded.** A check that permits a step can skip its
  record (``record_permit=False``), but only when the step's own decision is
  recorded next: a dispatch is followed by its round plan, for example.
  :meth:`DecisionLog.refuse` records a refusal the planner did not make, such
  as an update whose values the model kind refuses.
- **The log can be compared with what was stored.** A record holds the SHA-256
  of what the planner was given (``input_sha256``) and of its answer
  (``outcome_sha256``). :func:`content_digest` of a stored round's ``plan``,
  ``readiness`` or ``decision`` gives the same value unless one was edited.

A record says what the planner decided. When a later write fails, for example
because another request changed the model meanwhile, the record stays and a
retry adds another.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from dagents.common.application.ethical_guard import AuditSink
from dagents.common.domain.base import DagentsModel
from dagents.common.domain.governance import AuditRecord, CoordinationKind, PlanDecision
from dagents.common.infrastructure.dagents_runner import PlannerIdentity, PlannerUnavailableError, planner_identity

logger = logging.getLogger(__name__)

_Outcome = TypeVar("_Outcome", bound=BaseModel)

#: The ``requester_id`` of a coordination record: the coordinator asks these questions itself.
COORDINATOR = "coordinator"

#: The ``requester_id`` of an approval whose token has no name. The space keeps
#: it apart from every name a token can be granted under.
UNNAMED_APPROVER = "unnamed approver"

#: The reason recorded when the planner could not be run or its answer could not be read.
DECISION_PLANNER_FAILED = "The planner could not be reached or its answer could not be read, so nothing was decided."


def content_digest(value: Any) -> str:
    """The SHA-256, in hex, of a model or JSON value, as JSON with sorted keys."""
    material = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class CheckAnswer(DagentsModel):
    """The planner's answer to a check: a policy, a job or a round step.

    ``refusal`` is the kind of refusal, such as ``digest_differs``, or
    ``None`` when the step is allowed. ``reason`` says it in words.
    """

    allowed: bool
    refusal: str | None = None
    reason: str


def parse_check(what: str, payload: Any) -> CheckAnswer:
    """Read a check's answer, or raise :class:`PlannerUnavailableError` when it cannot be used."""
    try:
        answer = CheckAnswer.model_validate(payload)
    except ValidationError as error:
        raise PlannerUnavailableError(f"the planner's {what} answer has the wrong shape: {error}") from error
    if answer.allowed != (answer.refusal is None):
        raise PlannerUnavailableError(f"the planner's {what} answer contradicts itself")
    return answer


def check_summary(answer: CheckAnswer) -> tuple[PlanDecision, list[str]]:
    """A check's answer in the audit log's terms: the refusal and its sentence."""
    if answer.allowed:
        return "permit", []
    return "deny", [f"{answer.refusal}: {answer.reason}"]


class DecisionLog:
    """Asks the planner a coordination question and records the answer.

    Params:
    - `audit`: the chain to write to. A GMA passes the sink its Guard uses, so
      all of the coordinator's decisions are in one chain.
    - `identify`: names the planner. Tests replace it.
    """

    def __init__(self, audit: AuditSink, identify: Callable[[], PlannerIdentity] = planner_identity) -> None:
        self._audit = audit
        self._identify = identify

    @property
    def audit(self) -> AuditSink:
        """The chain the decisions are written to."""
        return self._audit

    def decide(
        self,
        kind: CoordinationKind,
        subject: str,
        inputs: Any,
        ask: Callable[[], _Outcome],
        summarize: Callable[[_Outcome], tuple[PlanDecision, list[str]]],
        *,
        correlation_id: str | None = None,
        requester_id: str = COORDINATOR,
        record_permit: bool = True,
        record_failure: bool = True,
    ) -> _Outcome:
        """Ask, record, and return the planner's answer.

        Params:
        - `kind`: which question it is; the record's ``boundary``.
        - `subject`: the round id or model version it is about; the record's
          ``request_id``.
        - `inputs`: what the planner is given, as a JSON value.
        - `ask`: runs the planner and parses its answer.
        - `summarize`: the answer as ``permit``, ``narrow`` or ``deny``, with
          the planner's reasons. It restates the answer and decides nothing.
        - `correlation_id`: the round the decision belongs to.
        - `requester_id`: who asked. The coordinator itself, unless a person
          asked for an approval, or a site sent a result or an update.
        - `record_permit`: when ``False``, a plain ``permit`` is not recorded.
          Only for a check whose step writes its own record next.
        - `record_failure`: when ``False``, a planner failure is only raised.
          For a caller that records its own denial, as the Guard does.

        Raises whatever ``ask`` raises, after recording the failure, and
        whatever the audit sink raises when it cannot store the record.
        """
        # Before the planner runs, so the record of a failure still names it.
        identity = self._planner()
        given = content_digest(inputs)
        try:
            outcome = ask()
        except Exception as error:
            # The error can name server paths, so only the plain sentence is recorded.
            logger.error("the planner failed on %s for %s: %s", kind, subject, error)
            if not record_failure:
                raise
            try:
                self._append(
                    kind, subject, "deny", [DECISION_PLANNER_FAILED], given, None, correlation_id, identity, requester_id
                )
            except Exception as failure:  # noqa: BLE001 - the planner's error is the one the caller needs
                logger.error("could not record the planner failure on %s for %s: %s", kind, subject, failure)
            raise
        decision, reasons = summarize(outcome)
        if decision == "permit" and not record_permit:
            return outcome
        self._append(
            kind, subject, decision, reasons, given, content_digest(outcome), correlation_id, identity, requester_id
        )
        return outcome

    def refuse(
        self,
        kind: CoordinationKind,
        subject: str,
        reason: str,
        *,
        correlation_id: str | None = None,
        requester_id: str = COORDINATOR,
    ) -> None:
        """Record a refusal the runtime made itself, before it is raised.

        The planner did not decide it, so the record names no planner and has
        no digests of a question or an answer. Raises whatever the audit sink
        raises when it cannot store the record.
        """
        self._append(kind, subject, "deny", [reason], None, None, correlation_id, None, requester_id)

    def _planner(self) -> PlannerIdentity | None:
        try:
            return self._identify()
        except Exception as error:  # noqa: BLE001 - naming the planner must not block a decision
            logger.error("could not read which planner decides: %s", error)
            return None

    def _append(
        self,
        kind: CoordinationKind,
        subject: str,
        decision: PlanDecision,
        reasons: list[str],
        given: str | None,
        outcome: str | None,
        correlation_id: str | None,
        identity: PlannerIdentity | None,
        requester_id: str,
    ) -> None:
        self._audit.append(
            AuditRecord(
                audit_id=uuid.uuid4().hex,
                recorded_at=int(time.time()),
                boundary=kind,
                request_id=subject,
                requester_id=requester_id,
                decision=decision,
                permitted=decision != "deny",
                violations=reasons,
                correlation_id=correlation_id,
                planner_version=identity.version if identity else None,
                planner_sha256=identity.sha256 if identity else None,
                input_sha256=given,
                outcome_sha256=outcome,
            )
        )


__all__ = [
    "COORDINATOR",
    "DECISION_PLANNER_FAILED",
    "UNNAMED_APPROVER",
    "CheckAnswer",
    "DecisionLog",
    "check_summary",
    "content_digest",
    "parse_check",
]
