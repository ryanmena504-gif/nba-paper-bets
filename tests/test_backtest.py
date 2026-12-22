"""Backtest pieces on small fake data. Run: python -m pytest -q"""
import csv
import json
import random
import sqlite3
from datetime import date, timedelta

import pytest

from backtest import features, fetch, model, players


def test_parse_day_and_summary():
    ev = {"id": "401", "date": "2024-01-05T00:30Z", "season": {"type": 2}, "status": {"type": {"state": "post"}},
          "competitions": [{"neutralSite": False, "attendance": 18997, "competitors": [
              {"homeAway": "home", "team": {"abbreviation": "NO"}, "score": "112",
               "statistics": [{"name": "rebounds", "displayValue": "44"}, {"name": "fieldGoalPct", "displayValue": "48.2"}]},
              {"homeAway": "away", "team": {"abbreviation": "GS"}, "score": "104", "statistics": []}]}]}
    pre = dict(ev, id="402", status={"type": {"state": "pre"}})
    rows = fetch.parse_day({"events": [ev, pre]}, "2024-01-04", 2023)
    assert len(rows) == 1 and rows[0]["home"] == "NOP" and rows[0]["away"] == "GSW"
    assert rows[0]["attendance"] == 18997 and json.loads(rows[0]["home_stats"])["rebounds"] == 44

    summ = {"boxscore": {"players": [{"team": {"abbreviation": "NO"}, "statistics": [{
        "labels": ["MIN", "FG", "3PT", "FT", "OREB", "DREB", "REB", "AST", "STL", "BLK", "TO", "PF", "+/-", "PTS"],
        "athletes": [
            {"athlete": {"id": "1"}, "starter": True, "stats": ["34", "9-17", "2-5", "4-5", "1", "6", "7", "5", "1", "0", "2", "3", "+8", "24"]},
            {"athlete": {"id": "2"}, "starter": False, "didNotPlay": True, "stats": []}]}]}]}}
    pr = players.parse_summary(summ, "401")
    assert pr[0]["team"] == "NOP" and pr[0]["fgm"] == 9 and pr[0]["fga"] == 17 and pr[0]["pm"] == 8 and pr[0]["pts"] == 24
    assert pr[1]["dnp"] == 1


def make_fake(tmp_path):
    rnd = random.Random(3)
    teams = ["NOP", "BOS", "MIA", "LAL", "DEN", "PHX"]
    skill = {t: [rnd.gauss(0, 3) for _ in range(9)] for t in teams}
    skill["BOS"] = [s + 2 for s in skill["BOS"]]
    games, box, closes = [], [], []
    gid = 0
    for season in range(2019, 2026):
        d = date(season, 10, 25)
        for k in range(60):
            h, a = rnd.sample(teams, 2)
            out_h = {i for i in range(9) if rnd.random() < 0.1}
            out_a = {i for i in range(9) if rnd.random() < 0.1}
            strength = lambda t, out: sum(s for i, s in enumerate(skill[t][:8]) if i not in out) / 2
            margin = round(2 + strength(h, out_h) - strength(a, out_a) + rnd.gauss(0, 9))
            if margin == 0:
                margin = 1
            gid += 1
            eid = str(gid)
            games.append({"espn_id": eid, "season": season, "game_date": d.isoformat(), "tip_utc": f"{d}T23:00Z",
                          "home": h, "away": a, "neutral": 0, "attendance": 18000 if season != 2020 else 0,
                          "home_score": 110 + margin, "away_score": 110, "home_stats": "{}", "away_stats": "{}",
                          "espn_spread": ""})
            for t, out, pm in ((h, out_h, margin), (a, out_a, -margin)):
                for i in range(9):
                    pid = f"{t}{i}"
                    if i in out:
                        box.append({"espn_id": eid, "team": t, "athlete_id": pid, "dnp": 1})
                    else:
                        mins = 30 if i < 5 else 18
                        pts = max(0, round(12 + skill[t][i] * 2 + rnd.gauss(0, 4)))
                        box.append({"espn_id": eid, "team": t, "athlete_id": pid, "dnp": 0, "starter": int(i < 5),
                                    "min": mins, "fgm": pts // 2, "fga": pts // 2 + 6, "tpm": 1, "tpa": 3, "ftm": 2,
                                    "fta": 3, "oreb": 1, "dreb": 4, "reb": 5, "ast": 3, "stl": 1, "blk": 0,
                                    "tov": 2, "pf": 2, "pm": pm / 5, "pts": pts})
            if season == 2025:
                closes.append((f"{d}T23:00:00Z", h, -(margin + rnd.gauss(0, 8))))
            d += timedelta(days=2)
    gcsv, pcsv = tmp_path / "games.csv", tmp_path / "players.csv"
    with open(gcsv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fetch.FIELDS)
        w.writeheader()
        w.writerows(games)
    with open(pcsv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=players.FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in players.FIELDS} for r in box)
    db = tmp_path / "nba.sqlite"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE Games (game_id TEXT, date_time_utc TEXT, home_team TEXT, season TEXT, season_type TEXT)")
    c.execute("CREATE TABLE Betting (game_id TEXT, espn_closing_spread REAL, covers_closing_spread REAL)")
    for i, (tip, h, cl) in enumerate(closes):
        c.execute("INSERT INTO Games VALUES (?,?,?,?,?)", (str(i), tip, h, "2025-2026", "Regular Season"))
        c.execute("INSERT INTO Betting VALUES (?,?,NULL)", (str(i), round(cl * 2) / 2))
    c.commit()
    c.close()
    return gcsv, pcsv, db


def test_features_have_no_lookahead_and_see_absences(tmp_path):
    gcsv, pcsv, _ = make_fake(tmp_path)
    games, box = features.load(gcsv, pcsv)
    feats = features.build(games, box)
    assert len(feats) == len(games)
    assert feats[0]["d_q_gs"] == 0 and feats[0]["d_rating"] == 0   # nothing known before game 1
    later = [f for f in feats if f["season"] >= 2020]
    assert any(f["d_missing_gs"] != 0 for f in later)
    assert all(f["neutral"] == 0 for f in feats)


def test_model_runs_end_to_end(tmp_path, monkeypatch):
    gcsv, pcsv, db = make_fake(tmp_path)
    games, box = features.load(gcsv, pcsv)
    feats = features.build(games, box)
    res = model.run(feats, str(db))
    assert "error" not in res, res
    assert res["test_games_with_close"] > 20
    assert res["picked"] and len(res["test"]["ats"]) == 5
    assert res["test"]["mae_model"] > 0


def test_live_names_and_injury_removal():
    from backtest import live
    assert live.norm_name("Jackson Jr., Jaren") == "jaren jackson" == live.norm_name("Jaren Jackson Jr.")
    assert live.norm_name("Dončić, Luka") == "luka doncic"
    assert live.norm_name("LivelyII, Dereck") == "dereck lively" == live.norm_name("Dereck Lively II")
    assert live.norm_name("O'Neale, Royce") == live.norm_name("Royce O'Neale")

    b = features.Builder()
    day = date(2026, 11, 1)
    games, box = [], {}
    for k in range(12):
        d = (day + timedelta(days=k)).isoformat()
        eid = f"g{k}"
        h, a = ("NOP", "BOS") if k % 2 == 0 else ("BOS", "NOP")
        games.append({"espn_id": eid, "season": 2026, "game_date": d, "tip_utc": f"{d}T23:00Z", "home": h,
                      "away": a, "neutral": 0, "attendance": 18000, "home_score": 110, "away_score": 105})
        rows = []
        for t in (h, a):
            for i in range(8):
                rows.append({"espn_id": eid, "team": t, "athlete_id": f"{t}{i}", "dnp": 0,
                             "min": 36 if i == 0 else 20, "pts": 30 if i == 0 else 8, "fgm": 10, "fga": 20,
                             "ftm": 4, "fta": 5, "oreb": 1, "dreb": 4, "stl": 1, "ast": 4, "blk": 0, "pf": 2,
                             "tov": 2, "pm": 3})
        box[eid] = rows
    features.build(games, box, b)
    names = {"NOP0": "Zion Williamson", "BOS0": "Jayson Tatum"}

    class Echo:  # stands in for the fitted model: returns home q_gs minus away q_gs
        def predict(self, X):
            return X[:, 0]

    m = live.LiveModel(b, Echo(), ["d_q_gs"], names, 100)
    g = {"espn_id": "next", "game_date": (day + timedelta(days=12)).isoformat(), "home": "NOP", "away": "BOS"}
    healthy, info0 = m.predict(g, [])
    hurt, info1 = m.predict(g, [{"team": "NOP", "player": "Williamson, Zion", "status": "Out"},
                                {"team": "BOS", "player": "Tatum, Jayson", "status": "Questionable"}])
    assert info0["out_matched"] == 0 and info1["out_matched"] == 1
    assert hurt < healthy
