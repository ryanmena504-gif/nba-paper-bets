"""Daily entry point: refresh ESPN results, grade, read news, make paper picks.

    python -m paper.run --db path/to/NBA_AI.sqlite

Games, scores and lines come from ESPN. NBA AI's database adds the NBA's
official injury report and opening lines. The prediction comes from the
player-stats model (backtest/live.py): player box scores since 2019-20, with
tonight's Out and Doubtful players removed. If its data isn't there, NBA AI's
own prediction is used, then team ratings fit to this season's ESPN scores.

Morning run (before 20:00 UTC): picks games tipping before 23:40 UTC today.
Evening run: picks everything else tipping in the next 14 hours.
"""
from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import config, espn, ledger, nbaai_db, news_reader, ratings, scorecard
from .nbaai_db import Final, Game

live_predictor = config.PLAYER_STATS_PREDICTOR


def load_live():
    try:
        from backtest import live
        t = datetime.now()
        m = live.load_model()
        if m is None:
            print("Player-stats model: data not there yet, using fallback predictions")
        else:
            print(f"Player-stats model fit on {m.n_train} games in {(datetime.now() - t).seconds}s")
        return m
    except Exception as e:
        print(f"::warning::Player-stats model failed to load ({str(e)[:200]}); using fallback predictions")
        return None


def pick_window(now: datetime) -> datetime:
    if now.hour < 20:
        return now.replace(hour=23, minute=40, second=0, microsecond=0)
    return now + timedelta(hours=14)


def _f(v):
    return None if v in (None, "") else float(v)


def _i(v):
    return None if v in (None, "") else int(float(v))


def build_games(rows, conn, home_edge, team_ratings, live=None, notes=None) -> list[Game]:
    games = []
    for r in rows:
        g = Game(f"espn-{r['espn_id']}", r["tip_utc"], r["home"], r["away"], 1)
        g.current_spread = _f(r["spread"])
        g.open_spread = _f(r["open_spread"])
        g.current_home_odds, g.current_away_odds = _i(r["spread_home_odds"]), _i(r["spread_away_odds"])
        g.ml_home, g.ml_away = _i(r["ml_home"]), _i(r["ml_away"])
        nbaai_db.enrich(conn, g, r["espn_id"])
        if live is not None:
            try:
                m, info = live.predict({"espn_id": r["espn_id"], "game_date": nbaai_db.eastern_date(r["tip_utc"]),
                                        "home": g.home, "away": g.away, "tip_utc": r["tip_utc"]}, g.injuries)
            except Exception as e:  # never let the model stop the paper run
                m, info = None, {"error": str(e)[:200]}
            if notes is not None:
                notes.append((f"{g.away}@{g.home}", m, info))
            if m is not None:
                g.model_spread, g.predictor = round(m, 1), live_predictor
        if g.model_spread is None:
            m = ratings.predict(home_edge, team_ratings, g.home, g.away)
            if m is not None:
                g.model_spread, g.predictor = m, "ESPN team ratings"
        games.append(g)
    return games


def main(argv=None, fetch=espn.fetch_day, closing=espn.fetch_closing) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="")
    ap.add_argument("--now", help="override current UTC time (testing), e.g. 2026-12-22T23:30:00Z")
    args = ap.parse_args(argv)

    now = (datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else ledger.now_utc())
    today_et = espn.eastern_today(now)

    state = ledger.load_state()
    state.setdefault("start_date", today_et.isoformat())
    start = date.fromisoformat(state["start_date"])

    espn_games, fetched, errors = espn.refresh(today_et, fetch=fetch, closing=closing)
    home_edge, team_ratings, n_rated = ratings.fit(list(espn_games.values()), today_et)

    picks = ledger.read_csv(config.PICKS_CSV, ledger.PICK_FIELDS)
    bonus = ledger.ensure_bonus_tokens(ledger.read_csv(config.BONUS_CSV, ledger.BONUS_FIELDS), start)

    def final_fn(_conn, game_id):
        r = espn_games.get(game_id.removeprefix("espn-"))
        if not r or r["state"] != "post" or r["home_score"] in ("", None):
            return None
        close = _f(r.get("closing_spread")) if r.get("closing_spread") not in (None, "") else _f(r["spread"])
        return Final(int(float(r["home_score"])), int(float(r["away_score"])), close,
                     _i(r["ml_home"]), _i(r["ml_away"]))

    n_graded = ledger.grade_picks(None, picks, final_fn)
    ledger.refresh_closing(picks, final_fn)
    n_bonus_graded = ledger.grade_bonus(None, bonus, picks, final_fn)

    conn = nbaai_db.connect(args.db) if args.db and os.path.exists(args.db) else None
    soon, until = ledger.iso(now + timedelta(minutes=15)), ledger.iso(pick_window(now))
    upcoming = [r for r in espn_games.values() if r["state"] == "pre" and soon < r["tip_utc"] <= until]
    later = [r for r in espn_games.values() if r["state"] == "pre" and until < r["tip_utc"] <= ledger.iso(now + timedelta(hours=30))]
    live = load_live() if (upcoming or later) else None
    notes = []
    games = build_games(upcoming, conn, home_edge, team_ratings, live, notes)
    have = {p["game_id"] for p in picks}
    todo = [g for g in games if g.game_id not in have and g.model_spread is not None and g.current_spread is not None]
    missing = [g for g in games if g.game_id not in have and g not in todo]

    news = news_reader.read_news(todo)
    new_rows = ledger.make_picks(todo, news, picks, now)
    picks.extend(new_rows)
    n_bonus = ledger.place_bonus_bets(bonus, todo, news, new_rows, today_et, now)

    ledger.write_csv(config.PICKS_CSV, ledger.PICK_FIELDS, picks)
    ledger.write_csv(config.BONUS_CSV, ledger.BONUS_FIELDS, bonus)
    state["last_run_utc"] = ledger.iso(now)
    state["ratings"] = {"games_used": n_rated, "home_edge": None if home_edge is None else round(home_edge, 2),
                        "top": sorted(((t, round(v, 1)) for t, v in team_ratings.items()), key=lambda x: -x[1])[:5]}
    ledger.save_state(state)
    config.SCORECARD_MD.write_text(scorecard.build(picks, bonus, state))

    real_picks = sum(1 for r in new_rows if r["side"])
    print(f"ESPN: {fetched} days read, {len(espn_games)} games known, {len(errors)} errors {errors[:3]}; "
          f"ratings from {n_rated} games; NBA AI database {'used' if conn else 'not found'}")
    print(f"graded {n_graded} picks and {n_bonus_graded} bonus bets; {len(upcoming)} games in window; "
          f"{len(new_rows)} logged ({real_picks} with a pick); {n_bonus} pretend bonus bets placed; "
          f"{len(missing)} skipped (no line or no prediction)")
    for g in missing:
        print(f"  skipped {g.away}@{g.home}: line={g.current_spread} model={g.model_spread}")
    for game, m, info in notes:
        print(f"  player-stats {game}: {'none' if m is None else f'{m:+.1f}'} {info}")
    print("predictors used: " + ", ".join(sorted({g.predictor or 'none' for g in games})))
    if live is not None and later:  # preview only, nothing logged
        preview = []
        build_games(later, conn, home_edge, team_ratings, live, preview)
        for game, m, info in preview:
            print(f"  preview (not logged) {game}: {'none' if m is None else f'{m:+.1f}'} {info}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
