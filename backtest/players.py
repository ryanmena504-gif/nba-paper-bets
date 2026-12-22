"""Player box scores from ESPN game summaries (one request per game),
cached in backtest/data/players.csv. Resumable within a time budget."""
from __future__ import annotations

import csv
import json
import time
import urllib.request
from pathlib import Path

from paper.espn import nba_code

DATA = Path(__file__).resolve().parent / "data"
PLAYERS_CSV = DATA / "players.csv"
GAMES_DONE = DATA / "summaries_done.txt"
NAMES_CSV = DATA / "names.csv"           # athlete_id, team, name (for matching the injury report)
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={}"
FIELDS = ["espn_id", "team", "athlete_id", "starter", "dnp", "min", "fgm", "fga", "tpm", "tpa",
          "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "blk", "tov", "pf", "pm", "pts"]
LABELS = {"MIN": "min", "OREB": "oreb", "DREB": "dreb", "REB": "reb", "AST": "ast", "STL": "stl",
          "BLK": "blk", "TO": "tov", "PF": "pf", "+/-": "pm", "PTS": "pts"}
PAIRS = {"FG": ("fgm", "fga"), "3PT": ("tpm", "tpa"), "FT": ("ftm", "fta")}


def _num(v):
    try:
        return float(str(v).replace("+", ""))
    except (TypeError, ValueError):
        return None


def parse_names(data: dict) -> list[tuple[str, str, str]]:
    out = []
    for team_block in (data.get("boxscore") or {}).get("players", []):
        team = nba_code((team_block.get("team") or {}).get("abbreviation", ""))
        for stat_block in team_block.get("statistics", []):
            for ath in stat_block.get("athletes", []):
                a = ath.get("athlete") or {}
                if a.get("id") and a.get("displayName"):
                    out.append((str(a["id"]), team, str(a["displayName"])))
    return out


def load_names() -> dict:
    """{athlete_id: name}, newest row wins."""
    names = {}
    if NAMES_CSV.exists():
        with open(NAMES_CSV, newline="") as f:
            for r in csv.DictReader(f):
                names[r["athlete_id"]] = r["name"]
    return names


def parse_summary(data: dict, espn_id: str) -> list[dict]:
    rows = []
    for team_block in (data.get("boxscore") or {}).get("players", []):
        team = nba_code((team_block.get("team") or {}).get("abbreviation", ""))
        for stat_block in team_block.get("statistics", []):
            labels = [str(x).upper() for x in (stat_block.get("labels") or stat_block.get("names") or [])]
            for ath in stat_block.get("athletes", []):
                a = ath.get("athlete") or {}
                row = {k: "" for k in FIELDS}
                row.update({"espn_id": espn_id, "team": team, "athlete_id": str(a.get("id", "")),
                            "starter": int(bool(ath.get("starter"))),
                            "dnp": int(bool(ath.get("didNotPlay")) or not ath.get("stats"))})
                for lab, val in zip(labels, ath.get("stats") or []):
                    if lab in LABELS:
                        row[LABELS[lab]] = _num(val)
                    elif lab in PAIRS and "-" in str(val):
                        m, t = str(val).split("-", 1)
                        row[PAIRS[lab][0]], row[PAIRS[lab][1]] = _num(m), _num(t)
                if row["athlete_id"]:
                    rows.append(row)
    return rows


def fetch_summaries(espn_ids: list[str], budget_seconds: float, pause: float = 0.1,
                    opener=urllib.request.urlopen) -> tuple[int, int, int]:
    """Fetch summaries for ids not done yet, until the time budget runs out.
    Returns (fetched, errors, remaining)."""
    DATA.mkdir(parents=True, exist_ok=True)
    done = set(GAMES_DONE.read_text().split()) if GAMES_DONE.exists() else set()
    todo = [i for i in espn_ids if i not in done]
    new_file = not PLAYERS_CSV.exists()
    new_names = not NAMES_CSV.exists()
    start, fetched, errors = time.time(), 0, 0
    with open(PLAYERS_CSV, "a", newline="") as f, open(GAMES_DONE, "a") as done_f, \
            open(NAMES_CSV, "a", newline="") as nf:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        nw = csv.writer(nf)
        if new_file:
            w.writeheader()
        if new_names:
            nw.writerow(["athlete_id", "team", "name"])
        for eid in todo:
            if time.time() - start > budget_seconds:
                break
            try:
                req = urllib.request.Request(URL.format(eid), headers={"User-Agent": "Mozilla/5.0"})
                with opener(req, timeout=30) as r:
                    data = json.loads(r.read())
                rows = parse_summary(data, eid)
                for row in rows:
                    w.writerow(row)
                for name_row in parse_names(data):
                    nw.writerow(name_row)
                done_f.write(eid + "\n")
                fetched += 1
            except Exception:
                errors += 1
            time.sleep(pause)
    remaining = len(todo) - fetched
    print(f"ESPN box scores: {fetched} games fetched, {errors} errors, {remaining} still to fetch")
    return fetched, errors, remaining
