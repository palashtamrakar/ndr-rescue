"""Small facts about this installation that must survive a restart. One row for each name."""

from datetime import datetime

from psycopg import Connection


def save(conn: Connection, name: str, value: str, now: datetime) -> None:
    conn.execute(
        """INSERT INTO note (name, value, at) VALUES (%s, %s, %s)
           ON CONFLICT (name) DO UPDATE SET value = excluded.value, at = excluded.at""",
        (name, value, now),
    )


def first(conn: Connection, name: str, value: str, now: datetime) -> dict:
    """Saves it only if there is none yet. Returns the row that counts."""
    conn.execute(
        "INSERT INTO note (name, value, at) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (name, value, now)
    )
    return read(conn, name)


def read(conn: Connection, name: str) -> dict | None:
    return conn.execute("SELECT * FROM note WHERE name = %s", (name,)).fetchone()
