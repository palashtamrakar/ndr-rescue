# NDR rescue

Chats with customers after a failed delivery, agrees a fix, and writes it to the courier system. **In progress:** the shared base works, and the four parts are being built. The design is in [docs/system-design.md](docs/system-design.md).

## Run it on a Mac

Needs Python 3.14 and Postgres 17 (`brew install postgresql@17`).

```bash
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D /opt/homebrew/var/postgresql@17 -w start
/opt/homebrew/opt/postgresql@17/bin/createdb ndr_dev
python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env    # then fill it in
.venv/bin/uvicorn core.app:create_app --factory --app-dir src --port 8010 --no-access-log
```

Tests make their own database: `.venv/bin/python -m pytest`. Invented chats for local work: `PYTHONPATH=src .venv/bin/python -m fakes.seed`.
