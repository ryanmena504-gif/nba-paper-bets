"""Pre-game numbers for every game, built only from games played before it.

Core: player box scores. Each player carries a running per-minute production
(Game Score and plus-minus per 36 minutes) and an expected-minutes figure.
A team's strength for a game is the minutes-weighted quality of the players
who suited up, plus the production of regular rotation players who sat.

Also: team margin ratings, rest days, back-to-backs, travel distance, and
(as an A/B option) crowd size and neutral site.

Note: "who suited up" comes from that game's box score. Live, the same
information comes from the injury report and starting lineups before tip-off.
"""
from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from datetime import date

import numpy as np

COORDS = {
    "ATL": (33.757, -84.396), "BOS": (42.366, -71.062), "BKN": (40.683, -73.975), "CHA": (35.225, -80.839),
    "CHI": (41.881, -87.674), "CLE": (41.496, -81.688), "DAL": (32.790, -96.810), "DEN": (39.749, -105.008),
    "DET": (42.341, -83.055), "GSW": (37.768, -122.388), "HOU": (29.751, -95.362), "IND": (39.764, -86.155),
    "LAC": (33.945, -118.341), "LAL": (34.043, -118.267), "MEM": (35.138, -90.051), "MIA": (25.781, -80.188),
    "MIL": (43.045, -87.917), "MIN": (44.979, -93.276), "NOP": (29.949, -90.082), "NYK": (40.751, -73.993),
    "OKC": (35.463, -97.515), "ORL": (28.539, -81.384), "PHI": (39.901, -75.172), "PHX": (33.446, -112.071),
    "POR": (45.532, -122.667), "SAC": (38.580, -121.500), "SAS": (29.427, -98.438), "TOR": (43.643, -79.379),
    "UTA": (40.768, -111.901), "WAS": (38.898, -77.021),
}
BUBBLE = (28.370, -81.550)
PLAYER_DECAY = 0.5 ** (1 / 20)     # per-minute production: half-life of 20 games played
MINUTES_DECAY = 0.5 ** (1 / 8)     # expected minutes: half-life of 8 games played
SHRINK_MINUTES = 150.0             # pull thin samples toward league average
ROTATION_MINUTES = 15.0
RATING_HALF_LIFE_DAYS = 60.0
RATING_RIDGE = 5.0

DIFF_KEYS = ["q_gs", "q_pm", "top_gs", "missing_gs", "missing_min", "avail_min", "new_players",
             "rating", "rest", "b2b", "games_7d", "travel_km"]
RAW_KEYS = ["q_gs", "missing_gs", "rest", "travel_km"]
CROWD_KEYS = ["neutral", "attendance_k", "attendance_missing"]


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def game_score(r):
    g = lambda k: _f(r.get(k))
    return (g("pts") + 0.4 * g("fgm") - 0.7 * g("fga") - 0.4 * (g("fta") - g("ftm")) + 0.7 * g("oreb")
            + 0.3 * g("dreb") + g("stl") + 0.7 * g("ast") + 0.7 * g("blk") - 0.4 * g("pf") - g("tov"))


class Player:
    __slots__ = ("gs", "pm", "mins", "exp_min", "team", "last_day", "games")

    def __init__(self):
        self.gs = self.pm = self.mins = 0.0
        self.exp_min = None
        self.team, self.last_day, self.games = None, None, 0

    def rates(self, league_gs_per_min):
        gs = (self.gs + league_gs_per_min * SHRINK_MINUTES) / (self.mins + SHRINK_MINUTES)
        pm = self.pm / (self.mins + SHRINK_MINUTES)
        return gs * 36, pm * 36


def fit_ratings(history, as_of: date, teams):
    """Ridge margin ratings from games before as_of. history: list of (day, home, away, margin, home_flag)."""
    idx = {t: i for i, t in enumerate(teams)}
    rows = [h for h in history if h[0] < as_of]
    if len(rows) < 50:
        return 0.0, {t: 0.0 for t in teams}
    n = len(teams)
    X = np.zeros((len(rows), n + 1))
    y = np.zeros(len(rows))
    w = np.zeros(len(rows))
    for k, (d, h, a, m, hf) in enumerate(rows):
        X[k, 0] = hf
        X[k, 1 + idx[h]] = 1
        X[k, 1 + idx[a]] = -1
        y[k] = m
        w[k] = 0.5 ** ((as_of - d).days / RATING_HALF_LIFE_DAYS)
    A = X.T @ (X * w[:, None])
    A[1:, 1:] += RATING_RIDGE * np.eye(n)
    beta = np.linalg.solve(A + 1e-6 * np.eye(n + 1), X.T @ (w * y))
    return float(beta[0]), {t: float(beta[1 + i]) for t, i in idx.items()}


def load(games_csv, players_csv):
    with open(games_csv, newline="") as f:
        games = [g for g in csv.DictReader(f) if g["home"] in COORDS and g["away"] in COORDS]
    box = defaultdict(list)
    with open(players_csv, newline="") as f:
        for r in csv.DictReader(f):
            box[r["espn_id"]].append(r)
    return games, box


class Builder:
    """Replays games in order. pregame() gives a game's numbers from what came
    before it; update() then folds that game's box score into the running state."""

    def __init__(self):
        self.teams = sorted(COORDS)
        self.players: dict[str, Player] = defaultdict(Player)
        self.team_games = defaultdict(list)          # team -> [(day, coords)]
        self.roster = defaultdict(set)               # team -> players whose latest team it is
        self.season_gp = defaultdict(int)            # (team, season) -> games played
        self.history = []                            # for ratings
        self.league = {"gs": 0.0, "mins": 0.0}
        self.ratings_day, self.ratings = None, (0.0, {t: 0.0 for t in self.teams})

    def recent_roster(self, team: str, day: date, within_days: int = 21) -> set[str]:
        return {pid for pid in self.roster[team]
                if self.players[pid].last_day and 0 <= (day - self.players[pid].last_day).days <= within_days}

    def pregame(self, g: dict, suited: dict) -> dict:
        """suited: {"h": set of athlete ids, "a": set of athlete ids} who suit up."""
        day = date.fromisoformat(g["game_date"])
        neutral = int(_f(g.get("neutral")))
        bubble = int(g["season"]) == 2019 and g["game_date"] >= "2020-07-30"
        loc = BUBBLE if bubble else COORDS[g["home"]]
        if self.ratings_day != day:
            self.ratings, self.ratings_day = fit_ratings(self.history, day, self.teams), day
        home_edge, rating = self.ratings
        league_rate = self.league["gs"] / self.league["mins"] if self.league["mins"] > 0 else 0.33
        att = g.get("attendance")
        feat = {"espn_id": g["espn_id"], "season": int(g["season"]), "game_date": g["game_date"],
                "home": g["home"], "away": g["away"],
                "margin": _f(g.get("home_score")) - _f(g.get("away_score")),
                "home_flag": 0 if (neutral or bubble) else 1, "neutral": int(neutral or bubble),
                "attendance_k": _f(att) / 1000 if att not in ("", None) else 0.0,
                "attendance_missing": int(att in ("", None)), "_loc": loc}
        side_vals = {}
        for side, team in (("h", g["home"]), ("a", g["away"])):
            suited_ids = suited[side]
            avail = []
            for pid in suited_ids:
                p = self.players.get(pid)
                if p is not None and p.exp_min is not None:
                    gs36, pm36 = p.rates(league_rate)
                    avail.append((min(p.exp_min, 40.0), gs36, pm36))
            avail.sort(key=lambda x: -x[0])
            rot = avail[:8]
            wsum = sum(m for m, _, _ in rot)
            q_gs = sum(m * gs for m, gs, _ in rot) / wsum if wsum else 0.0
            q_pm = sum(m * pm for m, _, pm in rot) / wsum if wsum else 0.0
            top_gs = max((gs for m, gs, _ in rot if m >= ROTATION_MINUTES), default=0.0)
            # Regular rotation players of this team who don't suit up
            missing_gs = missing_min = 0.0
            for pid in self.roster[team]:
                p = self.players[pid]
                if (pid not in suited_ids and p.exp_min is not None
                        and p.exp_min >= ROTATION_MINUTES and p.last_day and (day - p.last_day).days <= 30):
                    gs36, _ = p.rates(league_rate)
                    missing_gs += p.exp_min * gs36 / 36
                    missing_min += p.exp_min
            past = self.team_games[team]
            rest = min((day - past[-1][0]).days, 5) if past else 5
            travel = km(past[-1][1], loc) if past else 0.0
            games_7d = sum(1 for d, _ in past if 0 < (day - d).days <= 7)
            side_vals[side] = {
                "q_gs": q_gs, "q_pm": q_pm, "top_gs": top_gs, "missing_gs": missing_gs, "missing_min": missing_min,
                "avail_min": sum(m for m, _, _ in avail), "new_players": len(suited_ids) - len(avail),
                "rating": rating.get(team, 0.0), "rest": rest, "b2b": int(rest == 1), "games_7d": games_7d,
                "travel_km": travel / 1000.0, "gp": self.season_gp[(team, int(g["season"]))],
            }
        for k in DIFF_KEYS:
            feat[f"d_{k}"] = side_vals["h"][k] - side_vals["a"][k]
        for k in RAW_KEYS:
            feat[f"h_{k}"], feat[f"a_{k}"] = side_vals["h"][k], side_vals["a"][k]
        feat["rating_pred"] = home_edge * feat["home_flag"] + feat["d_rating"]
        feat["min_gp"] = min(side_vals["h"]["gp"], side_vals["a"]["gp"])
        feat["missing_min_h"], feat["missing_min_a"] = side_vals["h"]["missing_min"], side_vals["a"]["missing_min"]
        return feat

    def update(self, g: dict, rows: list, feat: dict) -> None:
        day = date.fromisoformat(g["game_date"])
        for r in rows:
            if int(_f(r["dnp"])):
                continue
            mins = _f(r["min"])
            if mins <= 0:
                continue
            p = self.players[r["athlete_id"]]
            gs = game_score(r)
            p.gs = p.gs * PLAYER_DECAY + gs
            p.pm = p.pm * PLAYER_DECAY + _f(r["pm"])
            p.mins = p.mins * PLAYER_DECAY + mins
            p.exp_min = mins if p.exp_min is None else p.exp_min * MINUTES_DECAY + mins * (1 - MINUTES_DECAY)
            if p.team != r["team"]:
                if p.team:
                    self.roster[p.team].discard(r["athlete_id"])
                self.roster[r["team"]].add(r["athlete_id"])
            p.team, p.last_day, p.games = r["team"], day, p.games + 1
            self.league["gs"] += gs
            self.league["mins"] += mins
        for team in (g["home"], g["away"]):
            self.team_games[team].append((day, feat["_loc"]))
            self.season_gp[(team, int(g["season"]))] += 1
        self.history.append((day, g["home"], g["away"], feat["margin"], feat["home_flag"]))


def sort_games(games):
    return sorted(games, key=lambda g: (g["tip_utc"] or g["game_date"], g["espn_id"]))


def build(games, box, builder: Builder | None = None):
    """Return a list of feature dicts, one per game that has a box score."""
    b = builder or Builder()
    out = []
    for g in sort_games(games):
        rows = box.get(g["espn_id"])
        if not rows:
            continue
        suited = {side: {r["athlete_id"] for r in rows if r["team"] == team and not int(_f(r["dnp"]))}
                  for side, team in (("h", g["home"]), ("a", g["away"]))}
        feat = b.pregame(g, suited)
        out.append(feat)
        b.update(g, rows, feat)
    return out


def feature_columns(with_crowd: bool) -> list[str]:
    cols = [f"d_{k}" for k in DIFF_KEYS] + [f"h_{k}" for k in RAW_KEYS] + [f"a_{k}" for k in RAW_KEYS]
    cols += ["home_flag", "rating_pred"]
    if with_crowd:
        cols += CROWD_KEYS
    return cols
