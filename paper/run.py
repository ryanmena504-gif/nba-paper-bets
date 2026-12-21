"""Daily entry point: grade finished games, read news, make paper picks.

    python -m paper.run --db path/to/NBA_AI.sqlite

Morning run (before 20:00 UTC): picks games tipping before 23:40 UTC today.
Evening run: picks everything else tipping in the next 14 hours.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, ledger, nbaai_db, news_reader, scorecard


def pick_window(now: datetime) -> datetime:
    if now.hour < 20:
        return now.replace(hour=23, minute=40, second=0, microsecond=0)
    return now + timedelta(hours=14)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--now", help="override current UTC time (testing), e.g. 2026-12-22T23:30:00Z")
    args = ap.parse_args(argv)

    now = (datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else ledger.now_utc())
    today_et = now.astimezone(ZoneInfo("America/New_York")).date()

    state = ledger.load_state()
    if "start_date" not in state:
        state["start_date"] = today_et.isoformat()
    start = date.fromisoformat(state["start_date"])

    picks = ledger.read_csv(config.PICKS_CSV, ledger.PICK_FIELDS)
    bonus = ledger.ensure_bonus_tokens(ledger.read_csv(config.BONUS_CSV, ledger.BONUS_FIELDS), start)

    conn = nbaai_db.connect(args.db)
    n_graded = ledger.grade_picks(conn, picks, nbaai_db.final_result)
    n_bonus_graded = ledger.grade_bonus(conn, bonus, picks, nbaai_db.final_result)

    until = pick_window(now)
    soon = now + timedelta(minutes=15)
    games = nbaai_db.upcoming_games(conn, ledger.iso(soon), ledger.iso(until))
    have = {p["game_id"] for p in picks}
    todo = [g for g in games if g.game_id not in have and g.model_spread is not None and g.current_spread is not None]
    missing = [g.game_id for g in games if g.game_id not in have and (g.model_spread is None or g.current_spread is None)]

    news = news_reader.read_news(todo)
    new_rows = ledger.make_picks(todo, news, picks, now)
    picks.extend(new_rows)
    n_bonus = ledger.place_bonus_bets(bonus, todo, news, new_rows, today_et, now)

    ledger.write_csv(config.PICKS_CSV, ledger.PICK_FIELDS, picks)
    ledger.write_csv(config.BONUS_CSV, ledger.BONUS_FIELDS, bonus)
    state["last_run_utc"] = ledger.iso(now)
    ledger.save_state(state)
    config.SCORECARD_MD.write_text(scorecard.build(picks, bonus, state))

    real_picks = sum(1 for r in new_rows if r["side"])
    print(f"graded {n_graded} picks and {n_bonus_graded} bonus bets; "
          f"{len(new_rows)} games logged ({real_picks} with a pick); "
          f"{n_bonus} pretend bonus bets placed; {len(missing)} games skipped for missing line or prediction")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
