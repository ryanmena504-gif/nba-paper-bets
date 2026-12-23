"""The player-stats model for the daily paper picks.

    python -m backtest.live --update --budget-min 12    # pull new ESPN games and box scores

paper.run calls predict(): it replays every cached game, fits the same model
the backtest picked (scaled ridge regression, alpha 1, numbers only), and
predicts tonight's home margin. Who suits up = players on the team's recent
roster (played in the last 21 days) minus anyone the NBA's official injury
report lists as Out or Doubtful. Crowd size isn't known before a game, so the
no-crowd feature set is used (the backtest A/B showed crowd made no difference).
"""
from __future__ import annotations

import argparse
import csv
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

from . import features, fetch, players

ALPHA = 1.0
MIN_GAMES = 5
OUT_STATUSES = {"out", "doubtful"}   # keep in step with paper.config.MODEL_REMOVES_STATUSES
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
PREDICTOR = "Player-stats model"


def norm_name(name: str) -> str:
    """'Jackson Jr., Jaren' and 'Jaren Jackson Jr.' both become 'jaren jackson'."""
    s = (name or "").strip()
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first} {last}"
    s = re.sub(r"(?<=[a-z])(Jr|Sr|III|II|IV)\b", r" \1", s)   # 'LivelyII' -> 'Lively II'
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", " ", s.replace("'", "").replace(".", ""))
    return " ".join(w for w in s.split() if w not in SUFFIXES)


class LiveModel:
    def __init__(self, builder, model, cols, names, n_train):
        self.builder, self.model, self.cols, self.names, self.n_train = builder, model, cols, names, n_train

    def predict(self, g: dict, injuries: list) -> tuple[float | None, dict]:
        """g: {espn_id, game_date (Eastern), home, away}. injuries: [{team, player, status}]."""
        b = self.builder
        day = date.fromisoformat(g["game_date"])
        out = {(i.get("team"), norm_name(i.get("player", ""))) for i in injuries
               if str(i.get("status", "")).strip().lower() in OUT_STATUSES}
        suited, info = {}, {"out_matched": 0, "out_listed": len(out)}
        matched = set()
        for side, team in (("h", g["home"]), ("a", g["away"])):
            ids = b.recent_roster(team, day)
            keep = set()
            for pid in ids:
                key = (team, norm_name(self.names.get(pid, "")))
                if key in out:
                    info["out_matched"] += 1
                    matched.add(key)
                else:
                    keep.add(pid)
            suited[side] = keep
            info[f"roster_{side}"] = len(ids)
        # Listed players not on a recent roster (often G League or long-term injured): shown so a name mismatch is easy to spot
        info["not_on_recent_roster"] = sorted(f"{t}:{n}" for t, n in out - matched if t in (g["home"], g["away"]))
        if not suited["h"] or not suited["a"]:
            return None, info
        game = {"espn_id": g["espn_id"], "season": fetch.CURRENT_SEASON, "game_date": g["game_date"],
                "home": g["home"], "away": g["away"], "neutral": 0, "attendance": "", "tip_utc": g.get("tip_utc", "")}
        feat = b.pregame(game, suited)
        if feat["min_gp"] < MIN_GAMES:
            return None, info
        x = np.array([[float(feat[c]) for c in self.cols]])
        info["missing_min_h"], info["missing_min_a"] = round(feat["missing_min_h"]), round(feat["missing_min_a"])
        return float(self.model.predict(x)[0]), info


def load_model() -> LiveModel | None:
    """Replay cached history and fit. Returns None if the data isn't there."""
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if not fetch.GAMES_CSV.exists() or not players.PLAYERS_CSV.exists():
        return None
    games, box = features.load(fetch.GAMES_CSV, players.PLAYERS_CSV)
    if not any(int(g["season"]) == fetch.CURRENT_SEASON for g in games):
        return None
    b = features.Builder()
    feats = features.build(games, box, b)
    usable = [f for f in feats if f["min_gp"] >= MIN_GAMES]
    if len(usable) < 1000:
        return None
    cols = features.feature_columns(False)
    X = np.array([[float(f[c]) for c in cols] for f in usable])
    y = np.array([float(f["margin"]) for f in usable])
    model = make_pipeline(StandardScaler(), Ridge(alpha=ALPHA)).fit(X, y)
    return LiveModel(b, model, cols, players.load_names(), len(usable))


def update(budget_min: float, now: datetime | None = None) -> int:
    """Pull new current-season days and box scores within a time budget."""
    now = now or datetime.now(timezone.utc)
    yesterday = (now.astimezone(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    start = time.time()
    errors = fetch.fetch_all(current_until=yesterday)
    with open(fetch.GAMES_CSV, newline="") as f:
        rows = list(csv.DictReader(f))
    # Newest games first, so the current season is in even if the budget runs out
    ids = [r["espn_id"] for r in sorted(rows, key=lambda r: r["game_date"], reverse=True)]
    left = budget_min * 60 - (time.time() - start)
    _, err2, remaining = players.fetch_summaries(ids, budget_seconds=max(0.0, left))
    return errors + err2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--budget-min", type=float, default=12)
    args = ap.parse_args(argv)
    if args.update:
        update(args.budget_min)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
