"""The step that takes a site's update: the planner decides, the chain records, the store keeps."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from dagents.common.application.federation import (
    FederatedRoundController,
    InMemoryRoundRepository,
    InProcessFederationEngine,
)
from dagents.common.domain.errors import NotSelected, RoundConflict
from dagents.common.domain.federation import ModelVersionRegistration, RoundRecord, UpdateUpload
from dagents.common.infrastructure.dagents_runner import PlannerUnavailableError
from dagents.gma.application.model_registry import ModelRegistry
from dagents.gma.application.update_intake import UpdateIntake
from dagents.gma.infrastructure.postgres_models import InMemoryModelStore
from dagents.gma.infrastructure.update_store import InMemoryUpdateStore
from dagents.tests.test_governance import dagentsc_available
from dagents.tests.test_model_registry import toy_kinds
from dagents.tests.test_round_store import UPDATE, training_record

DIGEST = "fnv1a:0123456789abcdef"
SITE = "hospital-a"


@unittest.skipUnless(dagentsc_available(), "dagentsc binary is not available")
class UpdateIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rounds = InMemoryRoundRepository()
        self.controller = FederatedRoundController(engine=InProcessFederationEngine(), rounds=self.rounds)
        self.models = ModelRegistry(InMemoryModelStore(), toy_kinds())
        self.updates = InMemoryUpdateStore()
        self.intake = UpdateIntake(self.controller, self.models, self.updates)
        for version, kind, params in (
            ("linear", "toy_linear", {"bias": 0.0, "w.x1": 0.0, "w.x2": 0.0}),
            ("rule", "toy_threshold", {"threshold": 0.0}),
        ):
            self.models.register(version, ModelVersionRegistration(kind=kind, params=params))

    def round(self, version: str = "linear", **fields) -> RoundRecord:
        record = training_record(**fields)
        record = record.model_copy(
            update={"manifest": record.manifest.model_copy(update={"model_version": version})}
        )
        return self.rounds.create(record)

    def put(self, site: str = SITE, update: dict | None = None, digest: str = DIGEST):
        return self.intake.store("round-0042", site, UpdateUpload(job_digest=digest, update=dict(update or UPDATE)))

    def chain(self) -> list[tuple[str, str, str]]:
        return [(item.boundary, item.decision, item.requester_id) for item in self.controller.decisions.audit.list_recent(50)]

    def assert_refused(self, call, error: type[Exception] = RoundConflict, words: str = "") -> None:
        before = len(self.chain())
        with self.assertRaises(error) as raised:
            call()
        self.assertIn(words, str(raised.exception))
        chain = self.chain()
        self.assertEqual(before + 1, len(chain), "one record for one refusal")
        self.assertEqual(("round_step", "deny"), chain[0][:2])

    def test_an_update_is_stored_after_its_permit_is_recorded(self) -> None:
        self.round()
        receipt = self.put()
        self.assertEqual(receipt.digest, self.updates.get("round-0042", SITE).digest)
        self.assertEqual([("round_step", "permit", SITE)], self.chain())

    def test_the_record_never_holds_the_update(self) -> None:
        self.round()
        self.put(update={"bias": 0.123456789, "w.x1": 0.0, "w.x2": 0.0})
        [record] = self.controller.decisions.audit.list_recent(1)
        self.assertNotIn("0.123456789", record.model_dump_json())

    def test_a_site_the_plan_did_not_select_is_refused(self) -> None:
        self.round()
        self.assert_refused(lambda: self.put("intruder"), NotSelected)
        self.assertEqual([], self.updates.pending_rounds())

    def test_a_round_that_is_not_a_training_round_takes_no_update(self) -> None:
        self.round(phase="evaluation")
        self.assert_refused(self.put, words="training round")

    def test_a_round_that_is_aggregated_closed_or_discarded_takes_no_update(self) -> None:
        for fields in ({"status": "aggregated"}, {"status": "closed"}, {"status": "collecting", "abandoned_reason": "stopped"}):
            with self.subTest(fields):
                self.setUp()
                self.round(**fields)
                self.assert_refused(self.put)
                self.assertEqual([], self.updates.pending_rounds())

    def test_a_job_digest_that_is_not_the_plans_is_refused(self) -> None:
        self.round()
        self.assert_refused(lambda: self.put(digest="fnv1a:ffffffffffffffff"), words="digest")

    def test_a_second_update_is_refused_and_the_first_is_kept(self) -> None:
        self.round()
        first = self.put()
        self.assert_refused(lambda: self.put(update={"bias": 9.0, "w.x1": 9.0, "w.x2": 9.0}), words="already")
        self.assertEqual(first.digest, self.updates.get("round-0042", SITE).digest)

    def test_an_update_the_model_kind_refuses_is_recorded_as_refused(self) -> None:
        self.round()
        self.assert_refused(lambda: self.put(update={"bias": 0.1, "secret": 1.0}), words="unknown names")
        self.assertIsNone(self.updates.get("round-0042", SITE))

    def test_a_model_that_cannot_be_trained_or_is_not_registered_takes_no_update(self) -> None:
        for version, words in (("rule", "toy_threshold"), ("missing", "not registered")):
            with self.subTest(version):
                self.setUp()
                self.round(version)
                self.assert_refused(self.put, words=words)

    def test_an_update_that_loses_a_race_to_a_discard_is_recorded_as_refused(self) -> None:
        self.round()
        self.updates.discard("round-0042")
        with self.assertRaises(RoundConflict):
            self.put()
        self.assertEqual("deny", self.chain()[0][1])

    def test_without_the_planner_nothing_is_stored(self) -> None:
        self.round()
        with patch.dict(os.environ, {"DAGENTSC_BIN": "/nonexistent/dagentsc"}), self.assertRaises(PlannerUnavailableError):
            self.put()
        self.assertIsNone(self.updates.get("round-0042", SITE))
        self.assertEqual("deny", self.chain()[0][1])


if __name__ == "__main__":
    unittest.main()
