"""End-to-end test on a tiny fake NBA AI database. Run: python -m pytest -q"""
import csv
import json
import sqlite3
from pathlib import Path

import pytest

from paper import config, espn, ledger, ratings, run


@pytest.fixture
def tmp_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ESPN_PAUSE", 0)
    monkeypatch.setattr(config, "NEWS_BUSY_WAIT_SECONDS", 0)
    monkeypatch.setattr(config, "LEDGER", tmp_path)
    for name in ("PICKS_CSV", "BONUS_CSV", "NEWS_LOG", "SCORECARD_MD", "STATE_JSON", "ESPN_CSV"):
        monkeypatch.setattr(config, name, tmp_path / getattr(config, name).name)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


def rows(p):
    with open(p) as f:
        return list(csv.DictReader(f))


def espn_event(eid, tip, home, away, state, hs=None, as_=None, spread=None, open_spread=None, mlh=None, mla=None):
    """An event shaped like ESPN's scoreboard JSON."""
    comp = {"competitors": [
        {"homeAway": "home", "team": {"abbreviation": home}, "score": str(hs) if hs is not None else "0"},
        {"homeAway": "away", "team": {"abbreviation": away}, "score": str(as_) if as_ is not None else "0"}]}
    if spread is not None:
        comp["odds"] = [{"provider": {"name": "DraftKings"},
                         "pointSpread": {"home": {"open": {"line": str(open_spread), "odds": "-110"},
                                                  "close": {"line": str(spread), "odds": "-110"}},
                                         "away": {"open": {"line": str(-open_spread), "odds": "-110"},
                                                  "close": {"line": str(-spread), "odds": "-110"}}},
                         "moneyline": {"home": {"close": {"odds": str(mlh)}}, "away": {"close": {"odds": "+" + str(mla) if mla > 0 else str(mla)}}}}]
    return {"id": eid, "date": tip, "season": {"type": 2}, "status": {"type": {"state": state}}, "competitions": [comp]}


def make_fake_espn(final_tonight: bool):
    """Season history where NO is strong and MIA is weak, plus tonight's games."""
    import random
    from datetime import date, timedelta
    rnd = random.Random(1)
    strength = {"NO": 6, "DAL": 0, "BOS": 3, "MIA": -5, "LAL": 1, "PHX": 0}
    teams = list(strength)
    def fetch(d):
        if d < date(2026, 12, 22):
            evs = []
            for k in range(3):
                h, a = rnd.sample(teams, 2)
                margin = 2 + strength[h] - strength[a] + rnd.gauss(0, 10)
                hs = 110 + round(margin / 2); as_ = 110 - round(margin / 2)
                if hs == as_: hs += 1
                evs.append(espn_event(f"{d:%m%d}{k}", f"{d}T00:30Z", h, a, "post", hs, as_, -2.0, -2.0, -130, 110))
            return espn.parse_scoreboard({"events": evs}, d.isoformat())
        if d == date(2026, 12, 22):
            st = "post" if final_tonight else "pre"
            evs = [espn_event("9001", "2026-12-23T01:00Z", "NO", "DAL", st, 110 if final_tonight else None, 105 if final_tonight else None, -1.5, -1.0, -125, 105),
                   espn_event("9002", "2026-12-23T01:30Z", "BOS", "MIA", st, 100 if final_tonight else None, 97 if final_tonight else None, -15.5, -15.0, -900, 600),
                   espn_event("9003", "2026-12-23T02:00Z", "LAL", "PHX", st, 99 if final_tonight else None, 101 if final_tonight else None, -3.0, -2.5, -150, 130)]
            return espn.parse_scoreboard({"events": evs}, d.isoformat())
        return []
    return fetch


def test_parse_scoreboard_shapes():
    nested = espn_event("1", "2026-12-23T01:00Z", "GS", "NY", "pre", spread=-4.5, open_spread=-3.5, mlh=-180, mla=150)
    flat = {"id": "2", "date": "2026-12-23T02:00Z", "status": {"type": {"state": "pre"}}, "competitions": [{
        "competitors": [{"homeAway": "away", "team": {"abbreviation": "SA"}},
                        {"homeAway": "home", "team": {"abbreviation": "UTAH"}}],
        "odds": [{"details": "SA -2.5", "homeTeamOdds": {"moneyLine": 120}, "awayTeamOdds": {"moneyLine": -140}}]}]}
    r = espn.parse_scoreboard({"events": [nested, flat]}, "2026-12-22")
    assert r[0]["home"] == "GSW" and r[0]["away"] == "NYK"
    assert r[0]["spread"] == -4.5 and r[0]["open_spread"] == -3.5 and r[0]["ml_away"] == 150
    assert r[0]["tip_utc"] == "2026-12-23T01:00:00Z"
    assert r[1]["home"] == "UTA" and r[1]["away"] == "SAS" and r[1]["spread"] == 2.5 and r[1]["ml_home"] == 120


def test_closing_from_summary():
    nested = {"pickcenter": [{"provider": {"name": "Draft Kings"}, "pointSpread": {"home": {"close": {"line": "-6.5"}}}}]}
    flat = {"pickcenter": [{"provider": {"name": "ESPN BET"}, "spread": 3.0}]}
    assert espn.closing_from_summary(nested) == -6.5
    assert espn.closing_from_summary(flat) == 3.0
    assert espn.closing_from_summary({}) is None


def test_ratings_recover_strength(tmp_ledger, monkeypatch):
    from datetime import date
    monkeypatch.setattr(config, "SEASON_START", "2026-11-01")
    games, _, _ = espn.refresh(date(2026, 12, 22), fetch=make_fake_espn(False), closing=lambda eid: None)
    he, r, n = ratings.fit(list(games.values()), date(2026, 12, 22))
    assert n >= 60 and r["NOP"] > r["BOS"] > r["MIA"]


def test_full_day(tmp_path, tmp_ledger, monkeypatch):
    monkeypatch.setattr(config, "SEASON_START", "2026-11-01")
    monkeypatch.setattr(run, "load_live", lambda: None)   # fake games: test the ratings fallback
    # Evening run, 5:30pm CT, no NBA AI database
    run.main(["--now", "2026-12-22T23:30:00Z"], fetch=make_fake_espn(False), closing=lambda eid: None)
    picks = {r["game_id"]: r for r in rows(config.PICKS_CSV)}
    assert set(picks) == {"espn-9001", "espn-9002", "espn-9003"}
    assert picks["espn-9001"]["predictor"] == "ESPN team ratings"
    assert picks["espn-9001"]["side"] == "HOME"      # strong NO only -1.5
    assert picks["espn-9002"]["side"] == "AWAY"      # BOS -15.5 is too many
    assert picks["espn-9001"]["game_date"] == "2026-12-22"
    news = [json.loads(l) for l in open(config.NEWS_LOG)]
    assert news[-1]["status"].startswith("skipped")
    bonus = rows(config.BONUS_CSV)
    assert sum(t["status"] == "placed" for t in bonus if t["kind"] == "qualifying") == 2

    run.main(["--now", "2026-12-22T23:45:00Z"], fetch=make_fake_espn(False), closing=lambda eid: None)
    assert len(rows(config.PICKS_CSV)) == 3          # no duplicates

    # Next morning, games are final
    run.main(["--now", "2026-12-23T16:00:00Z"], fetch=make_fake_espn(True), closing=lambda eid: -2.5 if eid == "9001" else None)
    picks = {r["game_id"]: r for r in rows(config.PICKS_CSV)}
    assert picks["espn-9001"]["result"] == "WIN" and float(picks["espn-9001"]["profit"]) == pytest.approx(9.09, abs=0.01)
    assert picks["espn-9001"]["closing_line"] == "-2.5"     # from the game summary
    assert float(picks["espn-9001"]["clv_points"]) == 1.0   # took -1.5, closed -2.5
    assert picks["espn-9002"]["result"] == "WIN"     # MIA +15.5, lost by 3
    assert [t for t in rows(config.BONUS_CSV) if t["status"] == "graded"]
    assert "Too early" in config.SCORECARD_MD.read_text()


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
    assert calls == [config.NEWS_MODELS[0], config.NEWS_MODELS[0], config.NEWS_MODELS[1]]  # one retry when busy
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


def test_news_reader_no_double_count(tmp_ledger, monkeypatch):
    from paper import news_reader
    from paper.nbaai_db import Game
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    sent = {}

    def fake_urlopen(req, timeout=0):
        body = json.loads(req.data)
        sent["games"] = json.loads(body["messages"][1]["content"].split("\n", 1)[1])
        content = {"games": [{"game_id": "g1", "home_adj_points": -4, "confidence": "high"},
                             {"game_id": "g2", "home_adj_points": -4, "confidence": "high"}]}
        return _Resp({"choices": [{"message": {"content": json.dumps(content)}}]})

    monkeypatch.setattr(news_reader.urllib.request, "urlopen", fake_urlopen)
    inj = [{"team": "NOP", "player": "Williamson, Zion", "status": "Out"},
           {"team": "DAL", "player": "Irving, Kyrie", "status": "Questionable"}]
    g1 = Game("g1", "2026-12-23T01:00:00Z", "NOP", "DAL", 1, model_spread=3.0,
              predictor=config.PLAYER_STATS_PREDICTOR, injuries=list(inj))
    g2 = Game("g2", "2026-12-23T01:00:00Z", "BOS", "MIA", 1, model_spread=3.0,
              predictor="ESPN team ratings", injuries=[])
    out = news_reader.read_news([g1, g2])
    assert out["g1"]["adj"] == -2.0 and out["g2"]["adj"] == -4.0   # smaller cap when the model knows absences
    p1 = next(x for x in sent["games"] if x["game_id"] == "g1")
    assert p1["model_knows_absences"] is True
    assert [r["already_in_model"] for r in p1["injury_report"]] == [True, False]
    assert next(x for x in sent["games"] if x["game_id"] == "g2")["model_knows_absences"] is False
