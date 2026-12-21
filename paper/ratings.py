"""Team ratings from this season's ESPN scores.

Fits margin = home_edge + rating[home] - rating[away] by weighted ridge
regression, weighting recent games more. The same idea as NBA AI's Linear
model, but built only from final scores, which GitHub's servers can reach.
"""
from __future__ import annotations

from datetime import date

import numpy as np

from . import config


def fit(results: list[dict], as_of: date):
    """results: dicts with game_date, home, away, home_score, away_score (final games).
    Returns (home_edge, {team: rating}, n_games)."""
    games = [r for r in results if r.get("home_score") not in (None, "") and r.get("away_score") not in (None, "")
             and date.fromisoformat(r["game_date"]) < as_of and str(r.get("season_type", "2")) in ("2", "3", "")]
    teams = sorted({r["home"] for r in games} | {r["away"] for r in games})
    if len(games) < config.RATINGS_MIN_GAMES or len(teams) < 2:
        return None, {}, len(games)
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    X = np.zeros((len(games), n + 1))
    y = np.zeros(len(games))
    w = np.zeros(len(games))
    for k, r in enumerate(games):
        X[k, 0] = 1.0
        X[k, 1 + idx[r["home"]]] = 1.0
        X[k, 1 + idx[r["away"]]] = -1.0
        y[k] = float(r["home_score"]) - float(r["away_score"])
        age = (as_of - date.fromisoformat(r["game_date"])).days
        w[k] = 0.5 ** (age / config.RATINGS_HALF_LIFE_DAYS)
    sw = np.sqrt(w)
    Xw, yw = X * sw[:, None], y * sw
    # Ridge on team ratings only (not on home edge)
    reg = np.sqrt(config.RATINGS_RIDGE) * np.eye(n + 1)[1:]
    A = np.vstack([Xw, reg])
    b = np.concatenate([yw, np.zeros(n)])
    coef, *_ = np.linalg.lstsq(A, b, rcond=None)
    ratings = {t: float(coef[1 + i]) for t, i in idx.items()}
    return float(coef[0]), ratings, len(games)


def predict(home_edge, ratings: dict, home: str, away: str):
    if home_edge is None or home not in ratings or away not in ratings:
        return None
    return home_edge + ratings[home] - ratings[away]
