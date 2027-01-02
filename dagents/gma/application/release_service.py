"""Release evaluation at the GMA: the release Guard, the gates and the lifecycle rule.

``POST /api/v1/federation/rounds/{round_id}:evaluate-release``
(:class:`~dagents.common.domain.federation.ReleaseEvaluationRequest`) runs
these steps in this order:

1. The condition pack must be registered (404), and so must the rounds the
   request names for its metrics (404).
2. The planner checks the request against the rounds (``dagentsc federation
   round step``): ``candidate_version`` is the candidate the round produced,
   the pack is the round's condition, ``metrics_from_round`` measured this
   candidate, and the round holds no decision yet and is not ``closed`` (409
   otherwise). A refusal is recorded, and no Guard runs.
3. The candidate's metrics are the stored aggregate of ``metrics_from_round``.
   The baseline metrics are the stored aggregate of ``baseline_from_round``. A
   round that was not aggregated gives no metrics, so every gate is
   ``not_evaluated`` and a blocking gate rejects the candidate. No metric
   comes from the request.
4. The ``before_release`` Guard runs with the pack's classification and
   purposes, the requester and purpose from the request, the candidate's
   contributed examples as the cohort, and the model kind's
   ``parameter_change`` from ``change_from_version`` (default: the version the
   training round started from) as the payload. Its decision joins the
   coordinator audit chain.
5. The planner evaluates the pack's gates.
6. When the model registry holds the candidate, the planner's lifecycle rule
   (``release_evaluated``) keeps it a candidate or rejects it, and the decision
   is stored with the version, with who asked for it (``requester_id``), its
   ``metrics_source`` and the ``baseline_version``: the version the baseline
   round measured, or, without a baseline round, the version released now. The
   event carries the decision the version already holds. A version that is no
   longer a candidate is refused (409, ``not_candidate``): neither the
   registry nor the round stores anything, and only the audit records stay.
7. The decision is saved on the round, which becomes ``closed``.

**A retry after step 6.** If the round's write in step 7 fails, the version
holds the decision and the round does not. A retry runs the Guard again with
the same request id, so its answer is the same and the audit chain gains one
record. The planner compares the decision it computes again with the stored
one. The same decision for the same round changes nothing in the registry,
and step 7 saves it on the round. A decision that differs in any recorded
field is refused (409, ``decision_differs``), for example when another version
was released between the two requests and so the baseline changed. The round
then stays undecided, and a new training round gives a new candidate to
decide on.

``metrics_source`` is ``rounds`` only when the GMA's engine collects every
result from the sites itself (the HTTP engine), so no caller can post the
results the metrics come from. With the in-process simulator, a GMA's results
are posted by callers, so it is ``request``, and the lifecycle rule refuses to
approve the candidate (``metrics_not_from_rounds``).
"""

from __future__ import annotations

from dagents.common.application.federation import FederatedRoundController
from dagents.common.application.governance_service import GovernanceService
from dagents.common.domain.errors import DagentsError, ModelVerificationError
from dagents.common.domain.federation import (
    MetricsSource,
    ModelReleaseDecision,
    ModelVersion,
    ReleaseEvaluation,
    ReleaseEvaluationRequest,
    ReleaseGuardCheck,
    RoundRecord,
)
from dagents.common.domain.governance import RestrictionRequest
from dagents.common.extensions import ExtensionError, ExtensionRegistry
from dagents.common.extensions.registry import ConditionPack
from dagents.gma.application.model_registry import ModelRegistry
from dagents.gma.domain.errors import UnknownConditionPack, UnknownRound


class ReleaseService:
    """Decide on a round's candidate.

    Params:
    - `rounds`: the round controller; it evaluates the gates and saves the decision.
    - `models`: the model registry; it holds the candidate and applies the lifecycle rule.
    - `governance`: the GMA's Guard, at the release boundary.
    - `extensions`: where condition packs are looked up.
    """

    def __init__(
        self,
        rounds: FederatedRoundController,
        models: ModelRegistry,
        governance: GovernanceService,
        extensions: ExtensionRegistry,
    ) -> None:
        self._rounds = rounds
        self._models = models
        self._governance = governance
        self._extensions = extensions

    def evaluate(self, round_id: str, request: ReleaseEvaluationRequest) -> ReleaseEvaluation:
        """Evaluate the release of the candidate ``round_id`` produced.

        Raises ``KeyError`` for an unknown round, and the errors listed in the
        module docstring.
        """
        record = self._rounds.get_round(round_id)
        if record is None:
            raise KeyError(f"unknown round: {round_id}")
        produced = record.candidate
        pack = self._pack(request.condition_id)
        metrics_round = self._metrics_round(request.metrics_from_round)
        baseline_round = self._metrics_round(request.baseline_from_round)
        requester_id = request.release_requester.requester_id
        self._rounds.check_release(
            round_id,
            {
                "candidate_version": request.candidate_version,
                "produced_candidate": produced.candidate_version if produced is not None else None,
                "condition_id": pack.condition_id,
                "round_condition_id": record.manifest.condition_id,
                "metrics_round": metrics_round.manifest.round_id if metrics_round is not None else None,
                "measured_version": metrics_round.manifest.model_version if metrics_round is not None else None,
            },
            requester_id=requester_id,
        )
        assert produced is not None  # the planner refuses a round without this candidate
        metrics = _aggregate_metrics(metrics_round)
        baseline = _aggregate_metrics(baseline_round)
        if baseline_round is not None:
            baseline_version: str | None = baseline_round.manifest.model_version
        else:
            released = self._models.released(with_params=False)
            baseline_version = released.version if released is not None else None

        source: MetricsSource = "rounds" if self._rounds.engine_collects_results else "request"
        model = self._models.get(request.candidate_version)
        try:
            change = self._parameter_change(model, request.change_from_version or record.manifest.model_version)
        except DagentsError as error:
            if error.http_status >= 500:
                raise
            self._rounds.refuse_step(round_id, error, requester_id=requester_id)
        guard = self._release_guard(record, request, pack, produced.contributed_examples, change)

        # The decision is saved on the round only after the model registry
        # accepted it, so a lifecycle refusal (409) leaves the round as it was.
        decision = self._rounds.decide_release(
            round_id,
            pack.release_gates,
            produced.model_copy(update={"metrics": metrics}),
            baseline_metrics=baseline,
            rollback_version=request.rollback_version,
        )
        status = None
        if model is not None:
            # The stored decision lets a retry after a failed round write go
            # through: the same decision for this round changes nothing.
            updated = self._models.record_release_decision(
                request.candidate_version,
                ModelReleaseDecision(
                    action=decision.action,
                    guard_permitted=guard.permitted,
                    gate_results=decision.gate_results,
                    round_id=round_id,
                    baseline_version=baseline_version,
                    metrics_source=source,
                    requester_id=requester_id,
                ),
                stored=model.release_decision,
            )
            status = updated.status
        self._rounds.save_release_decision(round_id, decision)
        return ReleaseEvaluation(
            decision=decision,
            guard=guard,
            candidate_status=status,
            metrics_source=source,
            baseline_version=baseline_version,
        )

    def _pack(self, condition_id: str) -> ConditionPack:
        try:
            return self._extensions.condition_pack(condition_id)
        except ExtensionError as error:
            raise UnknownConditionPack(f"no extension contributes the condition pack {condition_id}") from error

    def _metrics_round(self, round_id: str | None) -> RoundRecord | None:
        if round_id is None:
            return None
        record = self._rounds.get_round(round_id)
        if record is None:
            raise UnknownRound(f"unknown round: {round_id}")
        return record

    def _parameter_change(self, model: ModelVersion | None, reference_version: str) -> float:
        """How far the candidate moved from the reference version, as its model kind measures it.

        ``0.0`` when the registry does not hold the candidate, or when its kind
        cannot be trained. Raises :class:`ModelVerificationError` when the
        reference is not registered, does not verify or is another kind.
        """
        if model is None:
            return 0.0
        candidate = self._models.load(model.version)
        reference = self._models.load(reference_version)
        if reference.kind != candidate.kind:
            raise ModelVerificationError(
                f"the change from {reference_version} cannot be measured: it is a {reference.kind} model and "
                f"{candidate.version} is a {candidate.kind} model"
            )
        kind = self._models.kind(candidate.kind)
        if not getattr(kind, "trainable", False):
            return 0.0
        return float(kind.parameter_change(candidate.params, reference.params))

    def _release_guard(
        self,
        record: RoundRecord,
        request: ReleaseEvaluationRequest,
        pack: ConditionPack,
        cohort: int,
        change: float,
    ) -> ReleaseGuardCheck:
        round_id = record.manifest.round_id
        decision = self._governance.enforce(
            RestrictionRequest(
                request_id=f"{round_id}:release:{request.candidate_version}",
                boundary="before_release",
                requester=request.release_requester,
                classification=self._governance.get_classification(pack.classification_id),
                requested_fields=["model_update"],
                granularity="model_update",
                cohort_size=cohort,
                declared_purpose=request.declared_purpose,
                approved_purposes=list(pack.approved_purposes),
            ),
            [{"model_update": change}],
            correlation_id=round_id,
        )
        return ReleaseGuardCheck(
            request_id=decision.request_id,
            boundary=decision.boundary,
            permitted=decision.permitted,
            plan=decision.plan,
            payload=decision.payload,
            withheld_fields=list(decision.withheld_fields),
            transformed_fields=list(decision.transformed_fields),
            audit_id=decision.audit_id,
            message=decision.message,
        )


def _aggregate_metrics(record: RoundRecord | None) -> dict[str, float]:
    """The metrics a round's stored aggregate holds; none for a round that was not aggregated."""
    if record is None or record.candidate is None:
        return {}
    return dict(record.candidate.metrics)


__all__ = ["ReleaseService"]
