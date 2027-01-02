"""Ed25519 signatures on audit records.

The digests of an audit chain show an edit to one record, but anyone who can
write to the store can compute them all again. A signature needs the agent's
private key, which is not in the store, so a changed record cannot be signed
again without it.

What signatures do not show: that the newest records were removed, or that the
whole chain was replaced by an unsigned one. Keep the last ``record_count`` and
``digest`` somewhere the agent cannot write to see the first, and compare
``signed_count`` with ``record_count`` to see the second.

A key is 32 random bytes in base64, such as the output of
``openssl rand -base64 32``. Needs the ``cryptography`` package, which is
imported only when a key is configured.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from typing import Any, Iterable

#: Signed in front of the digest, so a signature is valid for nothing else.
_PURPOSE = b"dagents-audit-record-v1:"


class AuditKeys:
    """The key an agent signs its audit records with, and the public keys it accepts.

    Params:
    - ``signing_key``: the private key, as 32 raw bytes. ``None`` builds a
      verifier that signs nothing.
    - ``verify_keys``: public keys, as 32 raw bytes each, of earlier signing
      keys. Records signed before a key was replaced verify with them.
    """

    def __init__(self, signing_key: bytes | None, verify_keys: Iterable[bytes] = ()) -> None:
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
        except ModuleNotFoundError:
            raise RuntimeError("signing audit records needs the cryptography package: pip install 'dagents[signing]'") from None
        self._private: Any = None
        self._public: dict[str, Any] = {}
        self.key_id: str | None = None
        self.public_key: str | None = None
        for raw in verify_keys:
            self._public[key_id_of(raw)] = Ed25519PublicKey.from_public_bytes(raw)
        if signing_key is not None:
            self._private = Ed25519PrivateKey.from_private_bytes(signing_key)
            raw = self._private.public_key().public_bytes_raw()
            self.key_id, self.public_key = key_id_of(raw), base64.b64encode(raw).decode("ascii")
            self._public[self.key_id] = self._private.public_key()

    def __repr__(self) -> str:
        return f"AuditKeys(key_id={self.key_id!r})"

    @classmethod
    def from_settings(cls, prefix: str, signing_key: str | None, verify_keys: Iterable[str] = ()) -> AuditKeys | None:
        """The keys in ``<prefix>_AUDIT_SIGNING_KEY`` and ``<prefix>_AUDIT_VERIFY_KEYS``, or ``None`` when neither is set.

        Raises ``ValueError`` naming the setting, never its value.
        """
        public = [_decoded(f"{prefix}_AUDIT_VERIFY_KEYS", value) for value in verify_keys]
        if signing_key is None and not public:
            return None
        private = _decoded(f"{prefix}_AUDIT_SIGNING_KEY", signing_key) if signing_key is not None else None
        try:
            return cls(private, public)
        except RuntimeError as error:
            raise ValueError(f"{prefix}_AUDIT_SIGNING_KEY: {error}") from None

    def sign(self, digest: str) -> str | None:
        """The signature over a record's digest, in base64, or ``None`` without a signing key."""
        if self._private is None:
            return None
        return base64.b64encode(self._private.sign(_PURPOSE + digest.encode("ascii"))).decode("ascii")

    def verifies(self, key_id: str | None, digest: str, signature: str | None) -> bool:
        """Whether ``signature`` is a known key's signature over ``digest``."""
        from cryptography.exceptions import InvalidSignature

        key = self._public.get(key_id or "")
        if key is None or signature is None:
            return False
        try:
            key.verify(base64.b64decode(signature, validate=True), _PURPOSE + digest.encode("utf-8"))
        except (InvalidSignature, ValueError):
            return False
        return True


def key_id_of(public_key: bytes) -> str:
    """The name of a public key in audit records: the first 16 hex characters of its SHA-256."""
    return hashlib.sha256(public_key).hexdigest()[:16]


def warn_if_keys_missing(
    log: logging.Logger, prefix: str, agent_name: str, *, noise: str | None, signing: str | None
) -> None:
    """Warn that an audit chain which outlives the process lacks a key that should outlive it too."""
    if signing is None:
        log.warning("%s has no %s_AUDIT_SIGNING_KEY: its audit records are not signed", agent_name, prefix)
    if noise is None:
        log.warning(
            "%s has no %s_NOISE_SECRET: the Guard's noise cannot be reproduced after a restart", agent_name, prefix
        )


def _decoded(name: str, value: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != 32:
        raise ValueError(f"{name} must hold 32 bytes in base64")
    return raw


__all__ = ["AuditKeys", "key_id_of", "warn_if_keys_missing"]
