"""Encrypts courier keys, hashes phone numbers and signs logins, all from APP_SECRET."""

import base64
import hashlib
import hmac
import secrets as _random

from cryptography.fernet import Fernet
from psycopg import Connection


class Secrets:
    def __init__(self, app_secret: str):
        self._key = app_secret.encode()
        self._box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"box:" + self._key).digest()))

    def encrypt(self, text: str) -> bytes:
        return self._box.encrypt(text.encode())

    def decrypt(self, data: bytes) -> str:
        return self._box.decrypt(bytes(data)).decode()

    def digest(self, purpose: str, text: str) -> str:
        """A keyed hash. Use a different `purpose` for each use."""
        return hmac.new(self._key, f"{purpose}:{text}".encode(), hashlib.sha256).hexdigest()

    def same(self, a: str, b: str) -> bool:
        return hmac.compare_digest(a.encode(), b.encode())

    def phone_hash(self, phone: str) -> str | None:
        digits = "".join(c for c in phone if c.isdigit())[-10:]
        return self.digest("phone", digits) if len(digits) == 10 else None


def new_token() -> str:
    return _random.token_urlsafe(18)


def ensure_tenant(conn: Connection, box: Secrets, tms_key: str, mode: str, poll: bool = False) -> str:
    """Saves a TMS key encrypted and returns its reference. The same key always gives the same reference."""
    ref = box.digest("tenant", tms_key)[:16]
    conn.execute(
        """INSERT INTO tenant (ref, key_encrypted, mode, poll) VALUES (%s, %s, %s, %s)
           ON CONFLICT (ref) DO UPDATE SET poll = tenant.poll OR excluded.poll""",
        (ref, box.encrypt(tms_key), mode, poll),
    )
    return ref


def tenant_key(conn: Connection, box: Secrets, ref: str) -> str:
    return box.decrypt(
        conn.execute("SELECT key_encrypted FROM tenant WHERE ref = %s", (ref,)).fetchone()["key_encrypted"]
    )
