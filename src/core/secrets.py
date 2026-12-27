"""Encrypts courier keys and signs logins with APP_SECRET. Hashes phone numbers and courier keys with ID_SECRET: these
hashes are how the app remembers who said STOP, so that secret never changes. Without it, APP_SECRET does both."""

import base64
import hashlib
import hmac
import secrets as _random
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken
from psycopg import Connection

from core import notes


class Secrets:
    def __init__(self, app_secret: str, id_secret: str | None = None):
        self._key = app_secret.encode()
        self._id_key = (id_secret or app_secret).encode()
        self._box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"box:" + self._key).digest()))

    def encrypt(self, text: str) -> bytes:
        return self._box.encrypt(text.encode())

    def decrypt(self, data: bytes) -> str:
        return self._box.decrypt(bytes(data)).decode()

    def digest(self, purpose: str, text: str) -> str:
        """A keyed hash. Use a different `purpose` for each use."""
        return _hash(self._key, purpose, text)

    def same(self, a: str, b: str) -> bool:
        return hmac.compare_digest(a.encode(), b.encode())

    # ---- Saved for good, so made with ID_SECRET
    def phone_hash(self, phone: str) -> str | None:
        digits = "".join(c for c in phone if c.isdigit())[-10:]
        return _hash(self._id_key, "phone", digits) if len(digits) == 10 else None

    def tenant_ref(self, tms_key: str) -> str:
        return _hash(self._id_key, "tenant", tms_key)[:16]

    def id_mark(self) -> str:
        """Shows whether ID_SECRET is still the same, without giving it away."""
        return _hash(self._id_key, "mark", "")[:16]


def _hash(key: bytes, purpose: str, text: str) -> str:
    return hmac.new(key, f"{purpose}:{text}".encode(), hashlib.sha256).hexdigest()


def check_id_secret(conn: Connection, box: Secrets, our_key: str, now: datetime) -> None:
    """At start. With another ID_SECRET the app would not recognise the people who said STOP, so it does not run."""
    saved = notes.read(conn, "id_secret")
    if saved["value"] != box.id_mark() if saved else not _made_these(conn, box, our_key):
        raise RuntimeError(
            "This database was made with another ID_SECRET (or APP_SECRET, if ID_SECRET was not set). The app would "
            "forget who said STOP, so it does not start. Set ID_SECRET to the old value. See docs/runbook.md"
        )
    notes.first(conn, "id_secret", box.id_mark(), now)


def _made_these(conn: Connection, box: Secrets, our_key: str) -> bool:
    """For a database from before the mark was saved: does any saved key have the reference we would give it?"""
    saved = {r["ref"]: r["key_encrypted"] for r in conn.execute("SELECT ref, key_encrypted FROM tenant")}

    def ours(ref: str, key: bytes) -> bool:
        try:
            return box.tenant_ref(box.decrypt(key)) == ref
        except InvalidToken:  # saved with an older APP_SECRET
            return False

    return not saved or box.tenant_ref(our_key) in saved or any(ours(*row) for row in saved.items())


def new_token() -> str:
    return _random.token_urlsafe(18)


def ensure_tenant(conn: Connection, box: Secrets, tms_key: str, mode: str, poll: bool = False) -> str:
    """Saves a TMS key encrypted and returns its reference. The same key always gives the same reference. A key that
    a tester used first can become our own (`live`), but never the other way round."""
    ref = box.tenant_ref(tms_key)
    conn.execute(
        """INSERT INTO tenant (ref, key_encrypted, mode, poll) VALUES (%s, %s, %s, %s)
           ON CONFLICT (ref) DO UPDATE SET key_encrypted = excluded.key_encrypted,
             mode = CASE WHEN excluded.mode = 'live' THEN 'live' ELSE tenant.mode END,
             poll = tenant.poll OR excluded.poll""",
        (ref, box.encrypt(tms_key), mode, poll),
    )
    return ref


def forget_keys(conn: Connection, ref: str | None = None, before: datetime | None = None) -> None:
    """Deletes testers' keys that no chat uses: this one, or all that were saved `before` then."""
    conn.execute(
        """DELETE FROM tenant WHERE mode = 'eval' AND (ref = %s OR created_at < %s)
           AND NOT EXISTS (SELECT 1 FROM ndr_event WHERE tenant_ref = tenant.ref)""",
        (ref, before),
    )


def tenant_key(conn: Connection, box: Secrets, ref: str) -> str:
    return box.decrypt(
        conn.execute("SELECT key_encrypted FROM tenant WHERE ref = %s", (ref,)).fetchone()["key_encrypted"]
    )
