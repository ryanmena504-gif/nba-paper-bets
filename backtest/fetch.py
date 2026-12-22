"""Pull regular-season games with team box-score totals from ESPN's public
scoreboard, one request per day, cached in backtest/data/games.csv."""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from paper.espn import nba_code, parse_odds

DATA = Path(__file__).resolve().parent / "data"
GAMES_CSV = DATA / "games.csv"
DAYS_DONE = DATA / "days_done.txt"
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={}"
FIELDS = ["espn_id", "season", "game_date", "tip_utc", "home", "away", "neutral", "attendance",
          "home_score", "away_score", "home_stats", "away_stats", "espn_spread"]

# Regular-season date ranges (season labeled by its starting year)
SEASONS = {
    2019: [("2019-10-22", "2020-03-11"), ("2020-07-30", "2020-08-14")],  # bubble restart Jul 30
    2020: [("2020-12-22", "2021-05-16")],
    2021: [("2021-10-19", "2022-04-10")],
    2022: [("2022-10-18", "2023-04-09")],
    2023: [("2023-10-24", "2024-04-14")],
    2024: [("2024-10-22", "2025-04-13")],
    2025: [("2025-10-21", "2026-04-12")],
}
CURRENT_SEASON = 2026
CURRENT_START = "2026-10-20"


def seasons(include_current_until: str | None = None) -> dict:
    """Past seasons, plus the current season up to a given day (yesterday, Eastern) for the daily job."""
    out = dict(SEASONS)
    if include_current_until and include_current_until >= CURRENT_START:
        out[CURRENT_SEASON] = [(CURRENT_START, include_current_until)]
    return out


def _f(v):
    try:
        return float(str(v).replace("%", ""))
    except (TypeError, ValueError):
        return None


def parse_day(data: dict, day: str, season: int) -> list[dict]:
    rows = []
    for ev in data.get("events", []):
        if str((ev.get("season") or {}).get("type", "2")) != "2":
            continue
        comp = (ev.get("competitions") or [{}])[0]
        state = ((ev.get("status") or comp.get("status") or {}).get("type") or {}).get("state")
        if state != "post":
            continue
        sides = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        if "home" not in sides or "away" not in sides:
            continue
        def stats(c):
            return {s.get("name"): _f(s.get("displayValue")) for s in c.get("statistics", []) if s.get("name")}
        h, a = sides["home"], sides["away"]
        habbr = h.get("team", {}).get("abbreviation", "")
        rows.append({
            "espn_id": str(ev.get("id")), "season": season, "game_date": day,
            "tip_utc": ev.get("date", ""), "home": nba_code(habbr),
            "away": nba_code(a.get("team", {}).get("abbreviation", "")),
            "neutral": int(bool(comp.get("neutralSite"))),
            "attendance": comp.get("attendance", ""),
            "home_score": _f(h.get("score")), "away_score": _f(a.get("score")),
            "home_stats": json.dumps(stats(h)), "away_stats": json.dumps(stats(a)),
            "espn_spread": parse_odds(comp, habbr).get("spread"),
        })
    return rows


def fetch_all(pause: float = 0.15, opener=urllib.request.urlopen, limit_days: int | None = None,
              current_until: str | None = None) -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    done = set(DAYS_DONE.read_text().split()) if DAYS_DONE.exists() else set()
    existing = []
    if GAMES_CSV.exists():
        with open(GAMES_CSV, newline="") as f:
            existing = list(csv.DictReader(f))
    seen = {r["espn_id"] for r in existing}
    new_rows, fetched, errors = [], 0, 0
    for season, ranges in seasons(current_until).items():
        for start, end in ranges:
            d, stop = date.fromisoformat(start), date.fromisoformat(end)
            while d <= stop:
                ds = d.isoformat()
                if ds not in done:
                    if limit_days is not None and fetched >= limit_days:
                        break
                    try:
                        req = urllib.request.Request(URL.format(d.strftime("%Y%m%d")), headers={"User-Agent": "Mozilla/5.0"})
                        with opener(req, timeout=30) as r:
                            rows = parse_day(json.loads(r.read()), ds, season)
                        for row in rows:
                            if row["espn_id"] not in seen:
                                seen.add(row["espn_id"])
                                new_rows.append(row)
                        done.add(ds)
                        fetched += 1
                    except Exception:
                        errors += 1
                    time.sleep(pause)
                d += timedelta(days=1)
    with open(GAMES_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(existing + new_rows, key=lambda r: (r["game_date"], r["espn_id"])):
            w.writerow({k: r.get(k, "") for k in FIELDS})
    DAYS_DONE.write_text("\n".join(sorted(done)) + "\n")
    print(f"ESPN history: {fetched} days fetched, {errors} errors, {len(existing) + len(new_rows)} games stored")
    return errors


if __name__ == "__main__":
    fetch_all()
