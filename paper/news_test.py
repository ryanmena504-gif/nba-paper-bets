"""One-off check that the news reader gets an answer. Sends tonight's (or the
most recent) games with their injury report; writes nothing to the ledger."""
import os
import tempfile
from pathlib import Path

from . import config, espn, nbaai_db, news_reader
from .nbaai_db import Game


def main() -> int:
    games = sorted(espn.load().values(), key=lambda r: r["tip_utc"])[-4:]
    conn = nbaai_db.connect(os.environ["DB"]) if os.environ.get("DB") and os.path.exists(os.environ["DB"]) else None
    sample = []
    for r in games:
        g = Game(f"espn-{r['espn_id']}", r["tip_utc"], r["home"], r["away"], 1, model_spread=0.0)
        nbaai_db.enrich(conn, g, r["espn_id"])
        g.model_spread = 0.0
        sample.append(g)
    config.LEDGER = Path(tempfile.mkdtemp())
    config.NEWS_LOG = config.LEDGER / "news_log.jsonl"
    out = news_reader.read_news(sample)
    print(open(config.NEWS_LOG).read())
    for gid, v in out.items():
        print(gid, v["adj"], v["confidence"], v["reason"][:150])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
