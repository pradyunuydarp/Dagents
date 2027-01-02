"""Signed audit records: what an edit, a rewrite or a changed key does to each kind of chain."""

from __future__ import annotations

import base64
import json
import logging
import unittest
from typing import Any

from dagents.common.application.audit_signing import AuditKeys, warn_if_keys_missing
from dagents.common.application.ethical_guard import InMemoryAuditLog, audit_digest, seal
from dagents.common.application.governance_service import GovernanceService
from dagents.common.domain.governance import AuditRecord

KEY, OTHER = b"1" * 32, b"2" * 32


def text(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def public(raw: bytes) -> bytes:
    return base64.b64decode(AuditKeys(raw).public_key)


def record(request_id: str, **fields: Any) -> AuditRecord:
    payload: dict[str, Any] = {
        "audit_id": f"id-{request_id}", "recorded_at": 1, "boundary": "before_read", "request_id": request_id,
        "requester_id": "r", "decision": "permit", "permitted": True,
    }
    return AuditRecord(**{**payload, **fields})


class SignedChainContract:
    """What a signed chain does in every sink. A subclass opens sinks on one store and rewrites its records."""

    def open(self, keys: AuditKeys | None) -> Any:
        raise NotImplementedError

    def rewrite(self, records: list[AuditRecord]) -> None:
        """Replace everything in the store, as someone with write access could."""
        raise NotImplementedError

    def stored(self) -> list[AuditRecord]:
        return list(reversed(self.open(None).list_recent(100)))

    def fill(self, keys: AuditKeys | None, *names: str) -> Any:
        sink = self.open(keys)
        for name in names:
            sink.append(record(name))
        return sink

    def rechained(self, records: list[AuditRecord], keys: AuditKeys | None = None) -> list[AuditRecord]:
        """The records with every digest computed again, which needs no secret."""
        sealed: list[AuditRecord] = []
        for item in records:
            if keys is None:
                item = item.model_copy(update={"previous_digest": sealed[-1].digest if sealed else ""})
                item = item.model_copy(update={"digest": audit_digest(item)})
            else:
                item = seal(item, sealed[-1].digest if sealed else "", keys)
            sealed.append(item)
        return sealed

    def test_signed_records_verify_and_are_counted(self) -> None:
        sink = self.fill(AuditKeys(KEY), "a", "b", "c")
        self.assertTrue(sink.verify_chain())
        self.assertTrue(self.open(AuditKeys(None, [public(KEY)])).verify_chain(full=True), "the public key is enough")
        self.assertEqual((3, 3), (sink.count(), sink.signed_count()))
        self.assertTrue(all(item.signature and item.signing_key_id for item in self.stored()))

    def test_an_edit_with_every_digest_computed_again_passes_unsigned_and_fails_signed(self) -> None:
        for keys, intact in ((None, True), (AuditKeys(KEY), False)):
            with self.subTest(signed=keys is not None):
                self.rewrite([])
                self.fill(keys, "a", "b", "c")
                records = self.stored()
                records[1] = records[1].model_copy(update={"decision": "deny", "permitted": False})
                self.rewrite(self.rechained(records))
                self.assertIs(intact, self.open(keys).verify_chain(full=True))

    def test_a_dropped_signature_a_foreign_key_or_an_unknown_key_breaks_the_chain(self) -> None:
        keys = AuditKeys(KEY)
        self.fill(keys, "a", "b", "c")
        good = self.stored()
        unsigned = [*good[:1], good[1].model_copy(update={"signature": None, "signing_key_id": None}), good[2]]
        for name, records, reader in (
            ("signature dropped", self.rechained(unsigned), keys),
            ("signed again with another key", self.rechained(good, AuditKeys(OTHER)), keys),
            ("read without the key", good, None),
        ):
            with self.subTest(name):
                self.rewrite(records)
                self.assertFalse(self.open(reader).verify_chain(full=True))

    def test_a_chain_may_start_before_its_agent_had_a_key(self) -> None:
        self.fill(None, "a", "b")
        sink = self.fill(AuditKeys(KEY), "c")
        self.assertTrue(sink.verify_chain(full=True))
        self.assertEqual((3, 1), (sink.count(), sink.signed_count()))
        self.fill(None, "d")
        self.assertFalse(self.open(AuditKeys(KEY)).verify_chain(full=True), "no unsigned record may follow a signed one")

    def test_the_short_check_also_refuses_an_unsigned_record_after_a_signed_one(self) -> None:
        sink = self.fill(AuditKeys(KEY), "a")
        self.assertTrue(sink.verify_chain())
        self.fill(None, "b")
        self.assertFalse(sink.verify_chain())

    def test_a_replaced_key_still_verifies_what_it_signed(self) -> None:
        self.fill(AuditKeys(KEY), "a")
        sink = self.fill(AuditKeys(OTHER, [public(KEY)]), "b")
        self.assertTrue(sink.verify_chain(full=True))
        self.assertFalse(self.open(AuditKeys(OTHER)).verify_chain(full=True))


class InMemorySignedChainTests(SignedChainContract, unittest.TestCase):
    def setUp(self) -> None:
        self.records: list[AuditRecord] = []

    def open(self, keys: AuditKeys | None) -> InMemoryAuditLog:
        sink = InMemoryAuditLog(keys)
        sink._records = self.records  # noqa: SLF001 - one store behind several sinks
        return sink

    def rewrite(self, records: list[AuditRecord]) -> None:
        self.records[:] = records


class AuditKeysTests(unittest.TestCase):
    def test_keys_come_from_base64_settings_and_errors_name_only_the_setting(self) -> None:
        self.assertIsNone(AuditKeys.from_settings("LMA", None))
        keys = AuditKeys.from_settings("LMA", text(KEY), [AuditKeys(OTHER).public_key])
        self.assertTrue(keys.verifies(AuditKeys(OTHER).key_id, "ab", AuditKeys(OTHER).sign("ab")))
        for signing, verify, name in (("hunter2", (), "LMA_AUDIT_SIGNING_KEY"), (None, ("hunter2",), "LMA_AUDIT_VERIFY_KEYS")):
            with self.subTest(name), self.assertRaises(ValueError) as raised:
                AuditKeys.from_settings("LMA", signing, verify)
            self.assertIn(name, str(raised.exception))
            self.assertNotIn("hunter2", str(raised.exception))

    def test_the_private_key_is_in_no_repr_record_or_summary(self) -> None:
        keys = AuditKeys(KEY)
        service = GovernanceService(audit=InMemoryAuditLog(keys))
        service.decisions.audit.append(record("a"))
        summary = service.audit_summary()
        self.assertEqual((True, 1, 1), (summary.chain_intact, summary.record_count, summary.signed_count))
        self.assertEqual((keys.key_id, keys.public_key), (summary.signing_key_id, summary.public_key))
        shown = repr(keys) + summary.model_dump_json() + json.dumps([r.model_dump() for r in service.recent_audit()])
        self.assertNotIn(text(KEY), shown)

    def test_an_unsigned_record_keeps_the_digest_it_had_before_the_new_fields(self) -> None:
        plain = seal(record("a"), "")
        self.assertIsNone(plain.signature)
        material = plain.model_dump(mode="json")
        for name in ("noise_key_id", "signing_key_id", "signature"):
            del material[name]
        self.assertEqual(plain.digest, audit_digest(AuditRecord.model_validate(material)))

    def test_missing_keys_are_warned_about(self) -> None:
        log = logging.getLogger("test.keys")
        with self.assertLogs(log, "WARNING") as logs:
            warn_if_keys_missing(log, "GMA", "the GMA", noise=None, signing=None)
        self.assertEqual(2, len(logs.records))
        with self.assertNoLogs(log, "WARNING"):
            warn_if_keys_missing(log, "GMA", "the GMA", noise="set", signing="set")

    def test_the_agents_read_the_settings_and_refuse_a_chain_they_cannot_sign(self) -> None:
        from dagents.gma.app_factory import GmaDeps, create_app
        from dagents.gma.config import Settings as GmaSettings
        from dagents.lma.config import Settings as LmaSettings
        from dagents.lma.di import LmaDeps, build_runtime

        environ = {"AUDIT_SIGNING_KEY": text(KEY), "NOISE_SECRET": text(OTHER), "AUDIT_VERIFY_KEYS": AuditKeys(OTHER).public_key}
        gma = GmaSettings.from_env({f"GMA_{name}": value for name, value in environ.items()})
        lma = LmaSettings.from_env({f"LMA_{name}": value for name, value in environ.items()})
        for settings in (gma, lma):
            self.assertNotIn(text(KEY), repr(settings))
            self.assertNotIn(text(OTHER), repr(settings))
        for governance in (create_app(gma).state.gma.governance, build_runtime(lma).governance):
            self.assertEqual(AuditKeys(KEY).key_id, governance.audit_summary().signing_key_id)
        with self.assertRaisesRegex(ValueError, "GMA_AUDIT_SIGNING_KEY"):
            create_app(gma, GmaDeps(audit=InMemoryAuditLog()))
        with self.assertRaisesRegex(ValueError, "LMA_AUDIT_SIGNING_KEY"):
            build_runtime(lma, LmaDeps(audit=InMemoryAuditLog()))


if __name__ == "__main__":
    unittest.main()
