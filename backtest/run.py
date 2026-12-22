"""Backtest entry point (stats only, no news, no betting lines as inputs).

    python -m backtest.run --db nbaai/data/NBA_AI.sqlite --budget-min 45

Each run pulls more ESPN data within the time budget. Once all games and box
scores are in, it builds features, picks a model on 2024-25 and tests it once
on 2025-26 against closing lines, writing backtest/report.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import features, fetch, model, players

REPORT = Path(__file__).resolve().parent / "report.md"
RESULTS = Path(__file__).resolve().parent / "results.json"


def fmt_ats(a):
    return (f"| {a['threshold']}+ pts | {a['bets']} | {a['w']}-{a['l']}-{a['p']} | {100*a['win_pct']:.1f}% "
            f"({100*a['ci_low']:.0f}-{100*a['ci_high']:.0f}%) | {100*a['roi']:+.1f}% |")


def report(res) -> str:
    t = res["test"]
    lines = ["# Backtest: stats only, trained on 2019-20 to 2024-25, tested on 2025-26", "",
             f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Inputs are numbers only: player box scores "
             "(who suited up and their per-minute production), team margin ratings, rest, back-to-backs, travel, "
             "and, as an A/B, crowd size and neutral site. No news and no betting lines go in; closing lines are "
             "used only to grade.", "",
             f"Games: {res['counts']}. Test games with a closing line: {res['test_games_with_close']} of {res['test_games']}.", "",
             f"**Model picked on 2024-25 (never saw 2025-26):** {res['picked']}", "",
             "## 2025-26 test against closing lines (bet when model and line disagree by N points, -110)", "",
             "| Disagreement | Bets | W-L-P | Win % (95% range) | ROI |", "|---|---|---|---|---|"]
    lines += [fmt_ats(a) for a in t["ats"]]
    lines += ["", f"Break-even is 52.4%. Average miss on the final margin: model {t['mae_model']:.2f} points, "
              f"closing line {t['mae_close']:.2f} points.", ""]
    if "test_ab" in res:
        ab = res["test_ab"]
        lines += ["## Crowd size A/B", "",
                  f"- Validation (2024-25) average miss: {res['val_ab']}",
                  f"- 2025-26 average miss: {t['name']} {t['mae_model']:.2f}; {ab['name']} {ab['mae_model']:.2f}",
                  f"- 2025-26 at 3+ points: {t['name']} {fmt_ats(t['ats'][2])}; {ab['name']} {fmt_ats(ab['ats'][2])}", ""]
    b = res["test_baseline"]
    lines += ["## Baseline: team ratings only", "",
              f"Average miss {b['mae_model']:.2f}; at 3+ points {fmt_ats(b['ats'][2])}", ""]
    if t.get("top_features"):
        lines += ["## What the model leaned on most", ""] + [f"- {c}: {v}" for c, v in t["top_features"]] + [""]
    lines += ["## All models tried on 2024-25 (lower is better)", "", "| Model | Average miss |", "|---|---|"]
    lines += [f"| {v['name']} | {v['val_mae']:.3f} |" for v in res["validation"]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="")
    ap.add_argument("--budget-min", type=float, default=45)
    args = ap.parse_args(argv)
    start = time.time()

    fetch.fetch_all()
    with open(fetch.GAMES_CSV, newline="") as f:
        ids = [r["espn_id"] for r in csv.DictReader(f)]
    left = args.budget_min * 60 - (time.time() - start)
    _, _, remaining = players.fetch_summaries(ids, budget_seconds=max(0, left))
    if remaining > 0:
        print(f"Data pull not finished ({remaining} games left). Run again to continue.")
        return 0

    games, box = features.load(fetch.GAMES_CSV, players.PLAYERS_CSV)
    feats = features.build(games, box)
    print(f"Built features for {len(feats)} games")
    res = model.run(feats, args.db)
    if "error" in res:
        print("Backtest error:", res["error"], res["counts"])
        return 1
    RESULTS.write_text(json.dumps({k: v for k, v in res.items()}, indent=2, default=str))
    REPORT.write_text(report(res))
    print(REPORT.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
