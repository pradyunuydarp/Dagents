"""The secret key behind the Guard's ``add_noise`` strategy.

Noise hides a value only from a reader who cannot compute the noise. So each
draw comes from HMAC-SHA256 under a secret key, and no record, log or response
holds the key. Two properties follow:

- The same request with the same value gets the same noise, so sending it again
  teaches the reader nothing, and an auditor who has the key can reproduce the
  Guard's answer.
- A different value or scale gets unrelated noise, so the difference between
  two answers does not reveal the difference between two values.

It is not a calibrated differential-privacy mechanism. A caller who asks for
the same value under many request ids gets a new draw each time and can average
them. Stopping that needs a privacy budget, which the Guard does not keep.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets

#: The shortest secret accepted, in bytes.
MINIMUM_SECRET_BYTES = 32

_TWO_53 = 1 << 53


class NoiseKey:
    """Draws Gaussian noise that only a holder of the secret can compute.

    ``key_id`` names the key in audit records. It is a one-way hash, so it does
    not help to find a secret made at random.
    """

    def __init__(self, secret: bytes) -> None:
        if len(secret) < MINIMUM_SECRET_BYTES:
            raise ValueError(f"a noise secret needs at least {MINIMUM_SECRET_BYTES} bytes")
        self._secret = bytes(secret)
        self.key_id = hashlib.sha256(b"dagents-noise-key-id:" + self._secret).hexdigest()[:16]

    def __repr__(self) -> str:
        return f"NoiseKey(key_id={self.key_id!r})"

    @classmethod
    def generate(cls) -> NoiseKey:
        """A new random key. It is lost when the process ends."""
        return cls(secrets.token_bytes(MINIMUM_SECRET_BYTES))

    @classmethod
    def from_setting(cls, name: str, value: str | None) -> NoiseKey | None:
        """The key in the setting called ``name``, or ``None`` when it is not set.

        Raises ``ValueError`` naming the setting, never its value.
        """
        if value is None:
            return None
        try:
            return cls(value.encode("utf-8"))
        except ValueError:
            raise ValueError(
                f"{name} must be a random secret of at least {MINIMUM_SECRET_BYTES} characters, "
                "such as the output of `openssl rand -base64 32`"
            ) from None

    def add(self, value: float, scale: float, scope: str) -> float:
        """``value`` plus one draw with mean 0 and standard deviation ``scale``.

        ``scope`` says which value this is: the request, the field, the record
        and the coordinate.
        """
        value, scale = float(value), float(scale)
        digest = hmac.new(self._secret, f"{scope}|{scale!r}|{value!r}".encode("utf-8"), hashlib.sha256).digest()
        # Box-Muller on two 53-bit fractions; the first is never zero.
        first = ((int.from_bytes(digest[:8], "big") % _TWO_53) + 1) / _TWO_53
        second = (int.from_bytes(digest[8:16], "big") % _TWO_53) / _TWO_53
        return value + scale * math.sqrt(-2.0 * math.log(first)) * math.cos(2.0 * math.pi * second)


__all__ = ["MINIMUM_SECRET_BYTES", "NoiseKey"]
