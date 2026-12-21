"""End-to-end test on a tiny fake NBA AI database. Run: python -m pytest -q"""
import csv
import json
import sqlite3
from pathlib import Path

import pytest

from paper import config, ledger, run


def make_db(path: Path, final: bool):
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE Games (game_id TEXT PRIMARY KEY, date_time_utc TEXT, home_team TEXT, away_team TEXT,
        status INTEGER, status_text TEXT, season TEXT, season_type TEXT);
    CREATE TABLE Predictions (game_id TEXT, predictor TEXT, prediction_datetime TEXT, prediction_set TEXT);
    CREATE TABLE Betting (game_id TEXT PRIMARY KEY, espn_opening_spread REAL, espn_current_spread REAL,
        espn_current_spread_home_odds INTEGER, espn_current_spread_away_odds INTEGER,
        espn_current_ml_home INTEGER, espn_current_ml_away INTEGER,
        espn_closing_spread REAL, espn_closing_ml_home INTEGER, espn_closing_ml_away INTEGER,
        covers_closing_spread REAL);
    CREATE TABLE InjuryReports (team TEXT, player_name TEXT, status TEXT, report_timestamp TEXT,
        source TEXT, game_date TEXT);
    CREATE TABLE GameStates (game_id TEXT, home_score INTEGER, away_score INTEGER, is_final_state INTEGER);
    """)
    games = [
        # id, tip (7pm CT = 01:00Z next day), home, away, model spread, line, ml home, ml away
        ("g1", "2026-12-23T01:00:00Z", "NOP", "DAL", 6.0, -1.5, -125, 105),   # home edge +4.5
        ("g2", "2026-12-23T01:30:00Z", "BOS", "MIA", 1.0, -6.5, -260, 210),   # away edge -5.5
        ("g3", "2026-12-23T02:00:00Z", "LAL", "PHX", 2.0, -1.0, -115, -105),  # edge 1.0 no pick
    ]
    for gid, tip, h, a, ms, line, mlh, mla in games:
        c.execute("INSERT INTO Games VALUES (?,?,?,?,1,'',?,?)", (gid, tip, h, a, "2026-2027", "Regular Season"))
        c.execute("INSERT INTO Predictions VALUES (?,?,?,?)", (gid, "Ensemble", "x", json.dumps({"pred_spread": ms, "pred_home_win_pct": 0.6})))
        c.execute("INSERT INTO Betting (game_id, espn_opening_spread, espn_current_spread, espn_current_spread_home_odds, espn_current_spread_away_odds, espn_current_ml_home, espn_current_ml_away) VALUES (?,?,?,?,?,?,?)",
                  (gid, line + 0.5, line, -110, -110, mlh, mla))
    c.execute("INSERT INTO InjuryReports VALUES ('NOP','Zion Williamson','Out','2026-12-22T17:30:00Z','NBA_Official','2026-12-22')")
    if final:
        # g1: NOP wins by 5 -> covers -1.5. g2: BOS wins by 3 -> MIA +6.5 covers. g3 no pick.
        for gid, hs, as_, close in (("g1", 110, 105, -2.5), ("g2", 100, 97, -7.0), ("g3", 99, 101, -1.0)):
            c.execute("INSERT INTO GameStates VALUES (?,?,?,1)", (gid, hs, as_))
            c.execute("UPDATE Betting SET espn_closing_spread=? WHERE game_id=?", (close, gid))
    c.commit()
    c.close()


@pytest.fixture
def tmp_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LEDGER", tmp_path)
    for name in ("PICKS_CSV", "BONUS_CSV", "NEWS_LOG", "SCORECARD_MD", "STATE_JSON"):
        monkeypatch.setattr(config, name, tmp_path / getattr(config, name).name)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


def rows(p):
    with open(p) as f:
        return list(csv.DictReader(f))


def test_full_day(tmp_path, tmp_ledger):
    db = tmp_path / "nba.sqlite"
    make_db(db, final=False)
    # Evening run, 5:30pm CT
    run.main(["--db", str(db), "--now", "2026-12-22T23:30:00Z"])
    picks = {r["game_id"]: r for r in rows(config.PICKS_CSV)}
    assert picks["g1"]["side"] == "HOME" and float(picks["g1"]["edge"]) == 4.5
    assert picks["g2"]["side"] == "AWAY"
    assert picks["g3"]["side"] == ""
    assert picks["g1"]["game_date"] == "2026-12-22"   # Eastern date, not UTC
    bonus = rows(config.BONUS_CSV)
    assert sum(t["status"] == "placed" for t in bonus if t["kind"] == "qualifying") == 2
    placed = [t for t in bonus if t["kind"] == "bonus" and t["status"] == "placed"]
    assert placed and all(int(t["odds"]) >= 150 for t in placed)
    news = [json.loads(l) for l in open(config.NEWS_LOG)]
    assert news[-1]["status"].startswith("skipped")

    # Running again must not duplicate picks
    run.main(["--db", str(db), "--now", "2026-12-22T23:45:00Z"])
    assert len(rows(config.PICKS_CSV)) == 3

    # Next morning, games are final
    db.unlink()
    make_db(db, final=True)
    run.main(["--db", str(db), "--now", "2026-12-23T16:00:00Z"])
    picks = {r["game_id"]: r for r in rows(config.PICKS_CSV)}
    assert picks["g1"]["result"] == "WIN" and float(picks["g1"]["profit"]) == pytest.approx(9.09, abs=0.01)
    assert float(picks["g1"]["clv_points"]) == 1.0      # took -1.5, closed -2.5
    assert picks["g2"]["result"] == "WIN"
    assert float(picks["g2"]["clv_points"]) == -0.5     # took MIA +6.5, closed +7
    graded = [t for t in rows(config.BONUS_CSV) if t["status"] == "graded"]
    assert graded
    sc = config.SCORECARD_MD.read_text()
    assert "2-0-0" in sc and "Too early" in sc


def test_grade_math():
    assert ledger.grade_spread("HOME", -3.0, 103, 100, 10, -110) == ("PUSH", 0.0)
    assert ledger.grade_spread("AWAY", -3.0, 102, 100, 10, -110)[0] == "WIN"
    assert ledger.grade_spread("HOME", -3.0, 102, 100, 10, -110) == ("LOSS", -10)
    assert ledger.american_to_decimal(150) == 2.5


class _Resp:
    def __init__(self, payload):
        self.payload = payload
    def read(self):
        return json.dumps(self.payload).encode()
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def test_news_reader_falls_back(tmp_ledger, monkeypatch):
    import io
    import urllib.error
    from paper import news_reader
    from paper.nbaai_db import Game
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calls = []

    def fake_urlopen(req, timeout=0):
        body = json.loads(req.data)
        calls.append(body["model"])
        assert req.full_url == config.OPENROUTER_URL
        if body["model"] == config.NEWS_MODELS[0]:  # first model rate-limited
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
        content = {"games": [{"game_id": "g1", "home_adj_points": -9, "confidence": "high",
                              "key_news": ["Star out"], "reason": "Star ruled out"}]}
        # wrapped in a code fence, as some models do
        return _Resp({"choices": [{"message": {"content": "```json\n" + json.dumps(content) + "\n```"}}],
                      "usage": {"total_tokens": 900}})

    monkeypatch.setattr(news_reader.urllib.request, "urlopen", fake_urlopen)
    g = Game("g1", "2026-12-23T01:00:00Z", "NOP", "DAL", 1, model_spread=3.0)
    out = news_reader.read_news([g])
    assert out["g1"]["adj"] == -4.0          # capped
    assert calls == config.NEWS_MODELS
    log = [json.loads(l) for l in open(config.NEWS_LOG)][-1]
    assert log["status"] == "ok" and log["model"] == config.NEWS_MODELS[1]
    assert "test-key" not in open(config.NEWS_LOG).read()


def test_news_reader_bad_key_stops(tmp_ledger, monkeypatch):
    import io
    import urllib.error
    from paper import news_reader
    from paper.nbaai_db import Game
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(news_reader.urllib.request, "urlopen", fake_urlopen)
    out = news_reader.read_news([Game("g1", "2026-12-23T01:00:00Z", "NOP", "DAL", 1, model_spread=3.0)])
    assert out["g1"]["adj"] == 0.0 and len(calls) == 1
    assert [json.loads(l) for l in open(config.NEWS_LOG)][-1]["status"] == "failed"
