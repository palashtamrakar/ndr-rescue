"""Who may use the desk. Any address at our own domain may enter with the shared password. An admin blocks one or allows
it again. An admin is a person on this list who also logged in with the manager password.

An email address is only typed here. Nobody checks that it belongs to the person."""

from fastapi import HTTPException
from psycopg import Connection

from console.auth import Session, clean_email, name_of
from core import calls, conversations, events
from core.context import Context


def first_admin(ctx: Context) -> str | None:
    """The address from the settings. It is always an admin and can never be blocked, so nobody is locked out."""
    return ctx.settings.admin_email or None


def seen(ctx: Context, email: str) -> None:
    """A login. The address is on the list from now on."""
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        conn.execute(
            """INSERT INTO desk_person (email, last_login_at) VALUES (%s, %s)
               ON CONFLICT (email) DO UPDATE SET last_login_at = excluded.last_login_at""",
            (email, now),
        )


def blocked(conn: Connection, email: str) -> bool:
    row = conn.execute("SELECT blocked FROM desk_person WHERE email = %s", (email,)).fetchone()
    return bool(row and row["blocked"])


def is_admin(ctx: Context, conn: Connection, session: Session) -> bool:
    if not session.manager:
        return False
    if session.email == first_admin(ctx):
        return True
    return conn.execute("SELECT 1 FROM desk_person WHERE email = %s AND admin", (session.email,)).fetchone() is not None


def must_be_admin(ctx: Context, conn: Connection, session: Session) -> None:
    if not is_admin(ctx, conn, session):
        raise HTTPException(403, "Only an admin can do this, logged in with the manager password.")


def listed(ctx: Context, session: Session) -> dict:
    with ctx.db.tx() as conn:
        must_be_admin(ctx, conn, session)
        rows = conn.execute("SELECT * FROM desk_person ORDER BY blocked DESC, email").fetchall()
        first = first_admin(ctx)
        if first and first not in {r["email"] for r in rows}:
            rows = [{"email": first, "admin": True, "blocked": False, "last_login_at": None, "changed_by": None,
                     "changed_at": None}, *rows]  # fmt: skip
    return {
        "people": [
            {
                "email": r["email"],
                "name": name_of(r["email"]),
                "admin": r["admin"] or r["email"] == first,
                "blocked": r["blocked"],
                "fixed": r["email"] in (first, session.email),  # nobody can change these two here
                "last_login_at": r["last_login_at"] and r["last_login_at"].isoformat(),
                "changed_by": r["changed_by"] and r["changed_by"].removeprefix("human:"),
                "changed_at": r["changed_at"] and r["changed_at"].isoformat(),
            }
            for r in rows
        ]
    }


def change(ctx: Context, session: Session, email: str, blocked: bool | None, admin: bool | None) -> dict:
    """Blocks or allows an address, or makes it an admin or not. Also for somebody who never logged in. Whoever is
    blocked loses an open page at once, and their chats are free for the others."""
    who, now = clean_email(email), ctx.clock.now()
    if who is None:
        raise HTTPException(422, "Type an address that ends in @dellivery.com.")
    with ctx.db.tx() as conn:
        must_be_admin(ctx, conn, session)
        if who == session.email:
            raise HTTPException(409, "You cannot change your own address. Ask another admin.")
        if who == first_admin(ctx):
            raise HTTPException(409, "This is the first admin, from the settings. It can only be changed there.")
        conn.execute("INSERT INTO desk_person (email) VALUES (%s) ON CONFLICT (email) DO NOTHING", (who,))
        was = conn.execute("SELECT * FROM desk_person WHERE email = %s FOR UPDATE", (who,)).fetchone()
        blocked = was["blocked"] if blocked is None else blocked
        admin = (was["admin"] if admin is None else admin) and not blocked  # allowed again, it starts as an operator
        conn.execute(
            "UPDATE desk_person SET blocked = %s, admin = %s, changed_by = %s, changed_at = %s WHERE email = %s",
            (blocked, admin, session.actor, now, who),
        )
        for kind, old, new in (("person_blocked", was["blocked"], blocked), ("person_admin", was["admin"], admin)):
            if old != new:
                events.record(conn, kind, now, actor=session.actor, who=name_of(who), on=new)
    if blocked and not was["blocked"]:
        _free_chats(ctx, f"human:{name_of(who)}")
    return {"ok": True}


def _free_chats(ctx: Context, owner: str) -> None:
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        theirs = conn.execute("SELECT id FROM conversation WHERE owner = %s ORDER BY id", (owner,)).fetchall()
    for row in theirs:
        with ctx.db.tx() as conn:
            call = calls.current(conn, row["id"])
            if call and call["answered_by"] == owner:
                calls.end(conn, row["id"], "handover", now)
            conversations.free(conn, row["id"], now, owner)
