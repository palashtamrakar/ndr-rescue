"""python -m tools.fake_tms --port 8020 [--ndrs file.jsonl] [--key test-tms-key] [--now 2026-12-23T10:00:00+05:30]"""

import argparse
import json
from pathlib import Path

from tools.fake_tms.server import Server


def main() -> None:
    p = argparse.ArgumentParser(description="A fake courier system for local use")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument(
        "--ndrs", type=Path, help="a .jsonl file shaped like the feed. Each new key gets a copy too"
    )
    p.add_argument("--key", default="test-tms-key", help="a key that works from the start")
    p.add_argument("--now", help="start the clock at this time")
    p.add_argument("--lose", type=float, default=0, help="share of answers lost after the call was done")
    p.add_argument(
        "--errors", type=float, default=0, help="share of 500 answers, half of them after the call"
    )
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    server = Server(a.port)
    if a.now:
        server.clock.set(a.now)
    server.tms.tenant(a.key)
    if a.ndrs:
        server.tms.starting_ndrs = [json.loads(ln) for ln in a.ndrs.read_text().splitlines() if ln.strip()]
        server.tms.load(server.tms.starting_ndrs, a.key)
    if a.lose or a.errors:
        server.tms.fail_randomly(
            a.seed, lose_reply=a.lose, error_before=a.errors / 2, error_after=a.errors / 2
        )
    print(f"fake TMS on http://127.0.0.1:{a.port}, {len(server.tms.tenant(a.key).ndrs)} NDRs", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
