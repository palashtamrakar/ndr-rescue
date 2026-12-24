import pytest

from core import conversations
from core.jobs import Runner


class Chat:
    """One chat with short names for what the tests do."""

    def __init__(self, ctx, cid):
        self.ctx, self.cid = ctx, cid
        self.runner = Runner(ctx.db, ctx.clock, ctx.job_handlers())

    def start(self):
        return self.ctx.chat.start(self.cid)

    def say(self, *texts, **kw):
        for text in texts:
            result = self.ctx.chat.handle_customer_message(self.cid, text, **kw)
        return result

    def text(self, *texts):
        return "\n--\n".join(m.text for m in self.say(*texts).messages)

    @property
    def row(self):
        with self.ctx.db.tx() as conn:
            return conversations.get(conn, self.cid)

    def rows(self, sql, *args):
        with self.ctx.db.tx() as conn:
            return conn.execute(sql, args or (self.cid,)).fetchall()

    def sent(self, sender="bot"):
        sql = "SELECT * FROM message WHERE conversation_id = %s AND sender = %s ORDER BY seq"
        return self.rows(sql, self.cid, sender)

    def events(self):
        return [r["kind"] for r in self.rows("SELECT kind FROM event WHERE conversation_id = %s ORDER BY id")]

    def writes(self, op=None):
        return [
            (w[1], w[2]) for w in self.ctx.courier.writes if w[0] == self.row["awb"] and op in (None, w[1])
        ]

    def take(self, who="human:Fatima"):
        with self.ctx.db.tx() as conn:
            epoch = conversations.get(conn, self.cid)["owner_epoch"]
            return conversations.change_owner(conn, self.cid, who, epoch, self.ctx.clock.now())

    def hand_back(self):
        assert self.take("bot")
        self.ctx.chat.resume(self.cid)

    def wait(self, **kw):
        """Time passes and the due jobs run."""
        self.ctx.clock.advance(**kw)
        return self.runner.run_due()


@pytest.fixture
def ctx(make_ctx):
    return make_ctx(real=("chat",))


@pytest.fixture
def chat(ctx, make_chat):
    """chat(reason_code=...) starts an invented chat with the real chat part, and the opener sent."""

    def make(start=True, use=None, **kw):
        c = Chat(use or ctx, make_chat(use or ctx, **kw))
        if start:
            assert c.start().messages
        return c

    return make
