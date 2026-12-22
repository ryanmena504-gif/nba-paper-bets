"""ESPN's public NBA scoreboard: schedule, scores and DraftKings lines.

The NBA's own sites (stats.nba.com and cdn.nba.com) refuse GitHub's servers,
so NBA AI can't add new games there. ESPN answers, so this module keeps a
season of results in ledger/espn_games.csv for ratings and grading.
"""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import config

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={}"
SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={}"
FIELDS = ["espn_id", "game_date", "tip_utc", "home", "away", "state", "home_score", "away_score",
          "closing_spread", "spread", "open_spread", "ml_home", "ml_away", "spread_home_odds", "spread_away_odds", "season_type"]

# ESPN abbreviations that differ from the NBA's tricodes
ESPN_TO_NBA = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BKN": "BKN"}


def nba_code(abbr: str) -> str:
    return ESPN_TO_NBA.get(abbr, abbr)


def _num(v):
    if v in (None, ""):
        return None
    if isinstance(v, str):
        v = v.strip().upper()
        if v in ("EVEN", "PK", "PICK"):
            return 100.0 if v == "EVEN" else 0.0
        v = v.replace("+", "")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_odds(comp: dict, home_abbr: str) -> dict:
    """Pull home spread, opening spread, moneylines and spread prices from a
    scoreboard competition. Handles ESPN's nested (open/close) and flat shapes."""
    out = {k: None for k in ("spread", "open_spread", "ml_home", "ml_away", "spread_home_odds", "spread_away_odds")}
    odds_list = comp.get("odds") or []
    if not odds_list:
        return out
    o = next((x for x in odds_list if "draft" in str(x.get("provider", {}).get("name", "")).lower()), odds_list[0])
    ps = o.get("pointSpread") or {}
    ml = o.get("moneyline") or {}
    if ps:
        out["spread"] = _num((ps.get("home", {}).get("close") or {}).get("line"))
        out["open_spread"] = _num((ps.get("home", {}).get("open") or {}).get("line"))
        out["spread_home_odds"] = _num((ps.get("home", {}).get("close") or {}).get("odds"))
        out["spread_away_odds"] = _num((ps.get("away", {}).get("close") or {}).get("odds"))
    if ml:
        out["ml_home"] = _num((ml.get("home", {}).get("close") or {}).get("odds"))
        out["ml_away"] = _num((ml.get("away", {}).get("close") or {}).get("odds"))
    hto, ato = o.get("homeTeamOdds") or {}, o.get("awayTeamOdds") or {}
    if out["spread"] is None and o.get("spread") is not None:
        out["spread"] = _num(o.get("spread"))  # flat 'spread' is already the home line
    if out["spread"] is None and o.get("details"):
        parts = str(o["details"]).split()
        if len(parts) == 2 and _num(parts[1]) is not None:
            val = _num(parts[1])
            out["spread"] = val if parts[0] == home_abbr else -val
        elif str(o["details"]).upper() in ("EVEN", "PK"):
            out["spread"] = 0.0
    out["ml_home"] = out["ml_home"] if out["ml_home"] is not None else _num(hto.get("moneyLine"))
    out["ml_away"] = out["ml_away"] if out["ml_away"] is not None else _num(ato.get("moneyLine"))
    out["spread_home_odds"] = out["spread_home_odds"] if out["spread_home_odds"] is not None else _num(hto.get("spreadOdds"))
    out["spread_away_odds"] = out["spread_away_odds"] if out["spread_away_odds"] is not None else _num(ato.get("spreadOdds"))
    return out


def parse_scoreboard(data: dict, game_date: str) -> list[dict]:
    rows = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        if "home" not in sides or "away" not in sides:
            continue
        h, a = sides["home"], sides["away"]
        habbr = h.get("team", {}).get("abbreviation", "")
        aabbr = a.get("team", {}).get("abbreviation", "")
        state = ((ev.get("status") or comp.get("status") or {}).get("type") or {}).get("state", "")
        row = {
            "espn_id": str(ev.get("id")), "game_date": game_date,
            "tip_utc": ev.get("date") or comp.get("date") or "",
            "home": nba_code(habbr), "away": nba_code(aabbr), "state": state,
            "home_score": h.get("score") if state == "post" else "",
            "away_score": a.get("score") if state == "post" else "",
            "season_type": str((ev.get("season") or {}).get("type", "")),
        }
        row.update({k: ("" if v is None else v) for k, v in parse_odds(comp, habbr).items()})
        if row["tip_utc"] and len(row["tip_utc"]) == 17:  # 2026-12-22T00:30Z
            row["tip_utc"] = row["tip_utc"][:-1] + ":00Z"
        rows.append(row)
    return rows


def closing_from_summary(data: dict):
    """Closing home spread from ESPN's game summary (DraftKings in pickcenter).
    After a game ESPN gives the flat shape: 'spread' is the closing home line."""
    pc = data.get("pickcenter") or []
    if not pc:
        return None
    o = next((p for p in pc if "draft" in str(p.get("provider", {}).get("name", "")).lower()), pc[0])
    close = ((o.get("pointSpread") or {}).get("home") or {}).get("close") or {}
    if close.get("line") is not None:
        return _num(close.get("line"))
    return _num(o.get("spread"))


def fetch_closing(espn_id: str, opener=urllib.request.urlopen):
    req = urllib.request.Request(SUMMARY.format(espn_id), headers={"User-Agent": "Mozilla/5.0"})
    with opener(req, timeout=30) as r:
        return closing_from_summary(json.loads(r.read()))


def fetch_day(d: date, opener=urllib.request.urlopen) -> list[dict]:
    req = urllib.request.Request(SCOREBOARD.format(d.strftime("%Y%m%d")), headers={"User-Agent": "Mozilla/5.0"})
    with opener(req, timeout=30) as r:
        return parse_scoreboard(json.loads(r.read()), d.isoformat())


def load() -> dict[str, dict]:
    if not config.ESPN_CSV.exists():
        return {}
    with open(config.ESPN_CSV, newline="") as f:
        return {r["espn_id"]: r for r in csv.DictReader(f)}


def save(games: dict[str, dict]) -> None:
    config.ESPN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(config.ESPN_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(games.values(), key=lambda r: (r["game_date"], r["espn_id"])):
            w.writerow({k: r.get(k, "") for k in FIELDS})


def refresh(today_et: date, fetch=fetch_day, closing=fetch_closing) -> tuple[dict[str, dict], int, list[str]]:
    """Fetch any season day not fully final yet, plus yesterday, today and tomorrow."""
    games = load()
    final_days = {}
    for r in games.values():
        final_days.setdefault(r["game_date"], True)
        if r["state"] != "post":
            final_days[r["game_date"]] = False
    start = date.fromisoformat(config.SEASON_START)
    days, d = [], start
    while d <= today_et + timedelta(days=1):
        ds = d.isoformat()
        if d >= today_et - timedelta(days=1) or not final_days.get(ds, False):
            days.append(d)
        d += timedelta(days=1)
    fetched, errors = 0, []
    for d in days:
        try:
            for row in fetch(d):
                old = games.get(row["espn_id"], {})
                # Keep the opening line from the first time we saw it
                if old.get("open_spread") not in (None, "") and row.get("open_spread") in (None, ""):
                    row["open_spread"] = old["open_spread"]
                if row["state"] == "post":
                    # The last line seen before tip-off is the closing line
                    for k in ("spread", "ml_home", "ml_away", "spread_home_odds", "spread_away_odds"):
                        if row.get(k) in (None, "") and old.get(k) not in (None, ""):
                            row[k] = old[k]
                if old.get("closing_spread") not in (None, ""):
                    row["closing_spread"] = old["closing_spread"]
                games[row["espn_id"]] = row
            fetched += 1
        except Exception as e:
            errors.append(f"{d}: {type(e).__name__}")
        time.sleep(config.ESPN_PAUSE)
    # True closing lines for recent finals (one summary call per game, once)
    recent = (today_et - timedelta(days=3)).isoformat()
    for r in games.values():
        if r["state"] == "post" and r.get("closing_spread") in (None, "") and r["game_date"] >= recent:
            try:
                c = closing(r["espn_id"])
                if c is not None:
                    r["closing_spread"] = c
            except Exception as e:
                errors.append(f"closing {r['espn_id']}: {type(e).__name__}")
            time.sleep(config.ESPN_PAUSE)
    save(games)
    return games, fetched, errors


def eastern_today(now_utc: datetime) -> date:
    return now_utc.astimezone(ZoneInfo("America/New_York")).date()
