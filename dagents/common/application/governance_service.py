"""Governance application service shared by the LMA and the GMA.

Both agents need the same three things: somewhere to keep data classifications,
a Guard that enforces decisions against them, and an audit log that can be read
back. Only the boundary differs — an LMA guards reads, training, and egress; a
GMA guards release — and the boundary travels on the request.

Keeping this shared rather than duplicating it per agent is deliberate. Two
copies of an enforcement path drift, and the copy that drifts is the one nobody
is looking at.
"""

from __future__ import annotations

from collections import OrderedDict
import threading
from typing import Any

from dagents.common.application.decision_log import DecisionLog, check_summary, content_digest, parse_check
from dagents.common.application.noise import NoiseKey
from dagents.common.application.ethical_guard import (
    AuditSink,
    DagentscRestrictionPlanner,
    EthicalGuard,
    InMemoryAuditLog,
    RestrictionPlanner,
)
from dagents.common.domain.errors import ClassificationConflict
from dagents.common.domain.governance import (
    AuditRecord,
    DataClassification,
    GuardDecision,
    RestrictionPlan,
    RestrictionRequest,
)
from dagents.common.domain.site import AuditSummary
from dagents.common.extensions import ExtensionError, ExtensionRegistry, default_registry
from dagents.common.infrastructure.dagents_runner import PlannerUnavailableError, policy_use

#: The ``requester_id`` of a refused classification registration: the operator whose token the route accepted.
OPERATOR = "operator"

#: How many permitted policies the service remembers, so that the planner compares each pair once.
POLICIES_REMEMBERED = 256


class GovernanceService:
    """Registers classifications, plans restrictions, and enforces them.

    Classifications registered here are additional to whatever extensions have
    contributed. An operator can add one at runtime; an extension ships them
    with the application. An extension's classification always wins: a runtime
    registration cannot replace it.

    Params:
    - `guard`, `planner`, `audit`: the Guard, or the planner and audit sink to
      build one from.
    - `registry`: where extension classifications are looked up. Defaults to
      ``default_registry``.
    - `strict_classifications`: when true, the default, a request's
      classification must be the one registered under its id. The planner
      compares the two (``dagentsc governance policy``) before :meth:`plan`
      and :meth:`enforce` go on, so a caller cannot send its own, weaker
      policy. ``False`` lets a request bring its own classification; it is
      for local experiments with generated data.
    """

    def __init__(
        self,
        guard: EthicalGuard | None = None,
        planner: RestrictionPlanner | None = None,
        audit: AuditSink | None = None,
        registry: ExtensionRegistry | None = None,
        strict_classifications: bool = True,
        noise: NoiseKey | None = None,
    ) -> None:
        if guard is not None:
            # Read the sink off the guard rather than keeping a separate one.
            # Holding our own would leave recent_audit() and
            # audit_chain_intact() reporting on an empty log that nothing ever
            # writes to, which is worse than having no audit view at all.
            self._guard = guard
            self._audit = guard.audit
        else:
            self._audit = audit or InMemoryAuditLog()
            self._guard = EthicalGuard(planner or DagentscRestrictionPlanner(), self._audit, noise)
        self._registry = registry or default_registry
        self._classifications: dict[str, DataClassification] = {}
        self._strict = strict_classifications
        self._decisions = DecisionLog(self._audit)
        self._permitted: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._permitted_lock = threading.Lock()

    @property
    def decisions(self) -> DecisionLog:
        """Records the agent's other decisions in the chain its Guard writes."""
        return self._decisions

    @property
    def strict_classifications(self) -> bool:
        """Whether requests must carry the registered classification for their id."""
        return self._strict

    def _extension_classification(self, classification_id: str) -> DataClassification | None:
        try:
            return self._registry.classification(classification_id)
        except ExtensionError:
            return None

    def register_classification(self, classification: DataClassification) -> DataClassification:
        """Add or replace one runtime data classification.

        Raises :class:`ClassificationConflict` when an extension contributes a
        different classification with the same id. Registering exactly the
        extension's classification changes nothing and returns it, so an
        application that registers its own extension's policy keeps working.
        The planner compares the two, and a refusal is recorded.
        """
        contributed = self._extension_classification(classification.classification_id)
        if contributed is not None:
            offered, existing = classification.model_dump(mode="json"), contributed.model_dump(mode="json")
            answer = self._decisions.decide(
                "policy_check",
                classification.classification_id,
                {"use": "register", "classification": offered, "contributed": existing},
                lambda: parse_check("policy", policy_use("register", offered, contributed=existing)),
                check_summary,
                requester_id=OPERATOR,
                record_permit=False,
            )
            if not answer.allowed:
                raise ClassificationConflict(answer.reason)
            return contributed
        self._classifications[classification.classification_id] = classification
        return classification

    def get_classification(self, classification_id: str) -> DataClassification:
        """Resolve a classification from extensions, then runtime registrations.

        The extension's classification comes first, so one registered after a
        runtime classification with the same id still applies. Raises
        ``ExtensionError`` when neither has the id.
        """
        contributed = self._extension_classification(classification_id)
        if contributed is not None:
            return contributed
        if classification_id in self._classifications:
            return self._classifications[classification_id]
        return self._registry.classification(classification_id)

    def list_classifications(self) -> list[DataClassification]:
        """Every classification this agent can enforce against."""
        merged = dict(self._classifications)
        merged.update({c.classification_id: c for c in self._registry.list_classifications()})
        return [merged[key] for key in sorted(merged)]

    def _policy_question(self, request: RestrictionRequest) -> dict[str, Any] | None:
        """What to ask the planner about the request's policy, or ``None`` when there is nothing to ask.

        There is nothing to ask when the check is off, or when the planner
        already permitted this policy against the one registered now.
        """
        if not self._strict:
            return None
        try:
            registered = self.get_classification(request.classification.classification_id).model_dump(mode="json")
        except ExtensionError:
            registered = None
        question = {
            "use": "request",
            "classification": request.classification.model_dump(mode="json"),
            "registered": registered,
        }
        with self._permitted_lock:
            return None if self._policy_key(question) in self._permitted else question

    @staticmethod
    def _policy_key(question: dict[str, Any]) -> tuple[str, str]:
        return content_digest(question["registered"]), content_digest(question["classification"])

    def _remember(self, question: dict[str, Any]) -> None:
        with self._permitted_lock:
            self._permitted[self._policy_key(question)] = None
            while len(self._permitted) > POLICIES_REMEMBERED:
                self._permitted.popitem(last=False)

    def plan(self, request: RestrictionRequest) -> RestrictionPlan:
        """Decide what protection a request needs, without enforcing it.

        Useful for showing an operator what would happen before it happens. The
        decision is not recorded, because nothing was enforced. Raises
        :class:`ClassificationConflict` in strict mode (see the class).
        """
        question = self._policy_question(request)
        if question is not None:
            answer = parse_check(
                "policy", policy_use("request", question["classification"], registered=question["registered"])
            )
            if not answer.allowed:
                raise ClassificationConflict(answer.reason)
        return self._guard.planner.plan(request)

    def enforce(
        self,
        request: RestrictionRequest,
        payload: list[dict[str, Any]] | None = None,
        *,
        correlation_id: str | None = None,
    ) -> GuardDecision:
        """Plan, apply, and record one governed request.

        Raises :class:`ClassificationConflict` when the request's policy is
        not the registered one (see the class). That refusal is recorded as a
        ``policy_check`` before it is raised, and the Guard is not asked. When
        the planner cannot compare the policies, the request is denied.
        """
        question = self._policy_question(request)
        if question is not None:
            try:
                answer = self._decisions.decide(
                    "policy_check",
                    request.request_id,
                    question,
                    lambda: parse_check(
                        "policy", policy_use("request", question["classification"], registered=question["registered"])
                    ),
                    check_summary,
                    correlation_id=correlation_id,
                    requester_id=request.requester.requester_id,
                    record_permit=False,
                    record_failure=False,
                )
            except PlannerUnavailableError:
                return self._guard.deny_unplanned(request, correlation_id=correlation_id)
            if not answer.allowed:
                raise ClassificationConflict(answer.reason)
            self._remember(question)
        return self._guard.enforce(request, payload, correlation_id=correlation_id)

    def recent_audit(self, limit: int = 50) -> list[AuditRecord]:
        """Recent guard decisions, newest first."""
        return self._audit.list_recent(limit=limit)

    def audit_chain_intact(self) -> bool:
        """Whether the audit log's digest chain verifies."""
        return self._audit.verify_chain()

    def audit_record_count(self) -> int:
        """How many decisions the audit log holds."""
        return self._audit.count()

    def audit_summary(self) -> AuditSummary:
        """The state of the audit chain, without its records."""
        keys = getattr(self._audit, "keys", None)
        return AuditSummary(
            chain_intact=self.audit_chain_intact(),
            record_count=self.audit_record_count(),
            signed_count=self._audit.signed_count(),
            signing_key_id=keys.key_id if keys else None,
            public_key=keys.public_key if keys else None,
        )

    @property
    def guard(self) -> EthicalGuard:
        """The underlying guard, for services that enforce inline."""
        return self._guard
