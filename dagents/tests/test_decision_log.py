"""The planner's coordination decisions in the tamper-evident audit log.

The Ethical Guard records what it decides at the four boundaries. These tests
cover the planner's other decisions: who joins a round, whether results may be
combined, the release gates, a model version's status and what happens to an
unfinished round. Each one joins the same digest chain, names the planner, and
is written before anything acts on it.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from typing import get_args
from unittest.mock import patch

from fastapi.testclient import TestClient

from dagents.common.application.decision_log import (
    DECISION_PLANNER_FAILED,
    DecisionLog,
    content_digest,
)
from dagents.common.application.ethical_guard import InMemoryAuditLog, audit_digest
from dagents.common.application.federation import FederatedRoundController, InProcessFederationEngine
from dagents.common.domain.federation import GateComparison, ReleaseGate, RoundRecord
from dagents.common.domain.governance import AuditBoundary, AuditRecord, CoordinationKind, GuardBoundary
from dagents.common.infrastructure.dagents_runner import PlannerUnavailableError, planner_identity
from dagents.gma.application.model_registry import ModelLifecycleRefused, ModelRegistry
from dagents.tests.fixtures.gma_fixtures import (
    ADMIN_TOKEN,
    APPROVER_TOKEN,
    INITIAL_VERSION,
    GmaStudy,
    build_study,
    register_models,
    toy_registry,
)
from dagents.tests.test_federation import build_manifest, build_registration, build_worker
from dagents.tests.test_gma_release import ReleaseToyExtension, round_flow, run_pilot
from dagents.tests.test_governance import dagentsc_available


class FailingSink(InMemoryAuditLog):
    """A log whose storage is down."""

    def append(self, record: AuditRecord) -> AuditRecord:
        raise RuntimeError("the audit store is down")


def kinds(log: DecisionLog) -> list[str]:
    """The recorded decisions, oldest first."""
    return [record.boundary for record in reversed(log.audit.list_recent(500))]


class RecordShapeTests(unittest.TestCase):
    def test_the_audit_boundaries_are_the_guards_and_the_coordination_kinds(self) -> None:
        self.assertEqual(
            {*get_args(GuardBoundary), *get_args(CoordinationKind)},
            {value for part in get_args(AuditBoundary) for value in (get_args(part) or (part,))},
        )

    def test_a_guard_record_hashes_as_it_did_before_the_new_fields(self) -> None:
        """A chain stored before the coordination fields existed still verifies."""
        record = AuditRecord(
            audit_id="a", recorded_at=1, boundary="before_read", request_id="r", requester_id="x",
            decision="permit", permitted=True, granularity="row", filtering_score=0.0,
        )
        self.assertEqual(PINNED_DIGEST, audit_digest(record))

    def test_a_new_field_is_hashed_when_it_has_a_value(self) -> None:
        record = AuditRecord(
            audit_id="a", recorded_at=1, boundary="round_plan", request_id="r", requester_id="coordinator",
            decision="permit", permitted=True, input_sha256="1", outcome_sha256="2",
        )
        for name in ("input_sha256", "outcome_sha256"):
            self.assertNotEqual(audit_digest(record), audit_digest(record.model_copy(update={name: "3"})), name)


@unittest.skipUnless(dagentsc_available(), "dagentsc binary is not available")
class RoundDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = self.make()

    def make(self, sink: InMemoryAuditLog | None = None) -> FederatedRoundController:
        workers = [build_worker(site) for site in ("hospital-a", "hospital-b", "hospital-c")]
        controller = FederatedRoundController(
            engine=InProcessFederationEngine(workers),
            decisions=DecisionLog(sink if sink is not None else InMemoryAuditLog()),
        )
        for site in ("hospital-a", "hospital-b", "hospital-c"):
            controller.register_site(build_registration(site))
        return controller

    def newest(self) -> AuditRecord:
        return self.controller.decisions.audit.list_recent(1)[0]

    def test_a_round_leaves_a_record_of_each_decision(self) -> None:
        manifest = build_manifest()
        self.controller.dispatch_round(manifest)
        candidate = self.controller.aggregate(manifest.round_id)
        self.controller.evaluate_release(manifest.round_id, gates(0.5), candidate)
        self.assertEqual(["round_plan", "aggregation_readiness", "release_gates"], kinds(self.controller.decisions))
        for record in self.controller.decisions.audit.list_recent():
            self.assertEqual((manifest.round_id, "coordinator"), (record.correlation_id, record.requester_id))
            self.assertEqual(tuple(planner_identity()), (record.planner_version, record.planner_sha256))
            self.assertTrue(record.permitted)
        self.assertTrue(self.controller.decisions.audit.verify_chain(full=True))

    def test_the_log_shows_an_edit_to_a_stored_round(self) -> None:
        manifest = build_manifest()
        record = self.controller.dispatch_round(manifest)
        logged = self.newest()
        self.assertEqual(content_digest(record.plan), logged.outcome_sha256)
        edited = record.plan.model_copy(update={"selected_sites": record.plan.selected_sites[:-1]})
        self.assertNotEqual(content_digest(edited), logged.outcome_sha256)

    def test_an_excluded_site_is_recorded_with_its_reason(self) -> None:
        self.controller.register_site(build_registration("hospital-c", feature_contract_version="other"))
        manifest = build_manifest(minimum_participants=2)
        self.controller.dispatch_round(manifest)
        record = self.newest()
        self.assertEqual(("narrow", True), (record.decision, record.permitted))
        self.assertTrue(any(line.startswith("hospital-c: ") for line in record.violations), record.violations)

    def test_a_round_without_quorum_is_recorded_as_denied(self) -> None:
        self.controller.dispatch_round(build_manifest(minimum_participants=9))
        record = self.newest()
        self.assertEqual(("round_plan", "deny", False), (record.boundary, record.decision, record.permitted))
        self.assertIn("quorum_not_met", record.violations)

    def test_failed_gates_are_recorded_as_denied(self) -> None:
        manifest = build_manifest()
        self.controller.dispatch_round(manifest)
        candidate = self.controller.aggregate(manifest.round_id)
        self.controller.evaluate_release(manifest.round_id, gates(0.999), candidate)
        record = self.newest()
        self.assertEqual(("release_gates", "deny"), (record.boundary, record.decision))
        self.assertTrue(record.violations)

    def test_a_preview_leaves_no_record(self) -> None:
        manifest = build_manifest()
        self.controller.plan_round(manifest)
        self.assertEqual([], kinds(self.controller.decisions))
        self.controller.dispatch_round(manifest)
        self.controller.evaluate_readiness(manifest.round_id, save=False)
        self.assertEqual(["round_plan"], kinds(self.controller.decisions))

    def test_a_round_does_not_start_when_its_plan_cannot_be_recorded(self) -> None:
        self.controller = self.make(FailingSink())
        with self.assertRaisesRegex(RuntimeError, "audit store"):
            self.controller.dispatch_round(build_manifest())
        self.assertEqual([], self.controller.list_rounds())

    def test_recovery_is_recorded(self) -> None:
        manifest = build_manifest()
        plan = self.controller.plan_round(manifest)
        self.controller._rounds.create(  # noqa: SLF001 - a round a crash left behind
            RoundRecord(manifest=manifest, plan=plan, created_at=1, updated_at=1, status="dispatched")
        )
        self.controller.recover(updates_kept=True, now=10.0)
        record = self.newest()
        self.assertEqual(("round_recovery", "deny"), (record.boundary, record.decision))
        self.assertEqual(["dispatch_interrupted"], record.violations)

    def test_a_controller_built_without_a_log_still_records(self) -> None:
        controller = FederatedRoundController(engine=InProcessFederationEngine())
        controller.dispatch_round(build_manifest())
        self.assertEqual(["round_plan"], kinds(controller.decisions))


class PlannerFailureTests(unittest.TestCase):
    """These need no planner: they check what is recorded when it cannot answer."""

    def test_a_planner_failure_is_recorded_and_the_round_does_not_start(self) -> None:
        controller = FederatedRoundController(engine=InProcessFederationEngine())
        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, {"DAGENTSC_BIN": os.path.join(folder, "missing")}
        ):
            with self.assertRaises(PlannerUnavailableError):
                controller.dispatch_round(build_manifest())
            [record] = controller.decisions.audit.list_recent()
        self.assertEqual(("round_step", "deny", False), (record.boundary, record.decision, record.permitted))
        self.assertEqual([DECISION_PLANNER_FAILED], record.violations)
        self.assertIsNone(record.outcome_sha256)
        self.assertNotIn(folder, record.model_dump_json())
        self.assertEqual([], controller.list_rounds())

    def test_the_planner_error_survives_a_log_that_is_down_too(self) -> None:
        log = DecisionLog(FailingSink())

        def ask() -> None:
            raise PlannerUnavailableError("no planner")

        with self.assertLogs("dagents.common.application.decision_log", "ERROR"), self.assertRaises(PlannerUnavailableError):
            log.decide("round_plan", "round-1", {}, ask, lambda _: ("permit", []))


@unittest.skipUnless(dagentsc_available(), "dagentsc binary is not available")
class CoordinatorChainTests(unittest.TestCase):
    """A GMA keeps the Guard's decisions and the planner's others in one chain."""

    def study(self) -> GmaStudy:
        study = build_study(registry=toy_registry(ReleaseToyExtension()))
        self.addCleanup(study.close)
        return study

    def test_a_study_and_its_approval_are_in_one_chain(self) -> None:
        study = self.study()
        gma = study.gma()
        digests = register_models(gma)
        gma.refresh_sites()
        pilot = run_pilot(gma, digests, "chain")
        gma.evaluate_release(pilot.last_training_id, round_flow(pilot))
        study.gma(APPROVER_TOKEN).approve(pilot.candidate_version)
        client = TestClient(study.gma_app, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})
        body = client.get("/api/v1/governance/audit", params={"limit": 500}).json()
        self.assertTrue(body["chain_intact"])
        records = list(reversed(body["records"]))
        self.assertEqual(
            {"round_plan", "round_step", "aggregation_readiness", "release_gates", "model_lifecycle", "before_release"},
            {record["boundary"] for record in records},
        )
        self.assertTrue(all(record["planner_sha256"] for record in records))
        self.assertEqual(4, sum(record["boundary"] == "round_plan" for record in records))
        last = records[-1]
        self.assertEqual(("model_lifecycle", pilot.candidate_version, "permit"),
                         (last["boundary"], last["request_id"], last["decision"]))

    def test_a_refused_approval_is_recorded_with_its_reason(self) -> None:
        study = self.study()
        register_models(study.gma())
        registry: ModelRegistry = study.state.models
        with self.assertRaises(ModelLifecycleRefused):
            registry.approve(INITIAL_VERSION, approved_by="reviewer-0")
        record = registry.decisions.audit.list_recent(1)[0]
        self.assertEqual(("model_lifecycle", "deny", False), (record.boundary, record.decision, record.permitted))
        self.assertEqual("no_decision", record.violations[0])


def gates(floor: float) -> list[ReleaseGate]:
    return [ReleaseGate(gate_id="auc-floor", metric="auc", comparison=GateComparison(kind="at_least", value=floor))]


PINNED_DIGEST = "12a4b1a4a69f500267ac304f6741aa425a144f0b0427850b36bcb2a28cd2c2c4"

if __name__ == "__main__":
    unittest.main()
