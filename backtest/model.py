"""Train on 2019-20 .. 2023-24, pick the model on 2024-25, retrain on all six
seasons, then test once on 2025-26 against real closing lines."""
from __future__ import annotations

import math
import sqlite3
from zoneinfo import ZoneInfo
from datetime import datetime

import numpy as np

from .features import feature_columns

TRAIN_PICK = [2019, 2020, 2021, 2022, 2023]
VALIDATE = 2024
TRAIN_FINAL = [2019, 2020, 2021, 2022, 2023, 2024]
TEST = 2025
MIN_GAMES = 5            # skip games where a team has played fewer than this many this season
BREAKEVEN = 0.5238


def _matrix(rows, cols):
    return np.array([[float(r[c]) for c in cols] for r in rows]), np.array([float(r["margin"]) for r in rows])


def candidates():
    from sklearn.linear_model import LinearRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from xgboost import XGBRegressor
    out = [("Team ratings only", ["rating_pred"], lambda: LinearRegression())]
    for crowd in (False, True):
        cols = feature_columns(crowd)
        tag = "with crowd" if crowd else "no crowd"
        for alpha in (1.0, 10.0, 100.0):
            out.append((f"Linear, alpha {alpha:g}, {tag}", cols,
                        lambda a=alpha: make_pipeline(StandardScaler(), Ridge(alpha=a))))
        for depth, n, lr in ((3, 400, 0.03), (4, 400, 0.03), (3, 800, 0.02), (5, 300, 0.03)):
            out.append((f"XGBoost d{depth} n{n} lr{lr}, {tag}", cols,
                        lambda d=depth, n=n, lr=lr: XGBRegressor(max_depth=d, n_estimators=n, learning_rate=lr,
                                                                 subsample=0.8, colsample_bytree=0.8,
                                                                 min_child_weight=10, reg_lambda=5.0,
                                                                 random_state=7, n_jobs=2)))
    return out


def closing_lines(db_path: str) -> dict:
    """{(eastern_date, home_tricode): closing home spread} for 2025-26 from NBA AI's database."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = conn.execute("""
        SELECT g.date_time_utc, g.home_team, COALESCE(b.espn_closing_spread, b.covers_closing_spread)
        FROM Games g JOIN Betting b ON b.game_id = g.game_id
        WHERE g.season = '2025-2026' AND g.season_type = 'Regular Season'
    """).fetchall()
    out = {}
    et = ZoneInfo("America/New_York")
    for tip, home, close in rows:
        if close is None or not tip:
            continue
        d = datetime.fromisoformat(tip.replace("Z", "+00:00")).astimezone(et).date().isoformat()
        out[(d, home)] = float(close)
    return out


def ats(preds, actual, close, threshold):
    w = l = p = 0
    for m, a, c in zip(preds, actual, close):
        edge = m + c
        if abs(edge) < threshold:
            continue
        cover = a + c
        side = 1 if edge > 0 else -1
        if cover == 0:
            p += 1
        elif cover * side > 0:
            w += 1
        else:
            l += 1
    n = w + l
    pct = w / n if n else 0.0
    half = 1.96 * math.sqrt(pct * (1 - pct) / n) if n else 0.0
    roi = (w * (100 / 110) - l) / (w + l + p) if (w + l + p) else 0.0
    return {"threshold": threshold, "bets": w + l + p, "w": w, "l": l, "p": p, "win_pct": pct,
            "ci_low": max(0.0, pct - half), "ci_high": min(1.0, pct + half), "roi": roi}


def run(feats, db_path):
    usable = [f for f in feats if f["min_gp"] >= MIN_GAMES]
    by = lambda seasons: [f for f in usable if f["season"] in seasons]
    tr, va, final_tr, te = by(TRAIN_PICK), by([VALIDATE]), by(TRAIN_FINAL), by([TEST])
    results = {"counts": {"train_pick": len(tr), "validate": len(va), "train_final": len(final_tr), "test": len(te)}}
    if not tr or not va or not te:
        results["error"] = "not enough games in one of the splits"
        return results

    val = []
    for name, cols, make in candidates():
        Xtr, ytr = _matrix(tr, cols)
        Xva, yva = _matrix(va, cols)
        m = make().fit(Xtr, ytr)
        mae = float(np.mean(np.abs(m.predict(Xva) - yva)))
        val.append({"name": name, "cols": cols, "make": make, "val_mae": mae})
    val.sort(key=lambda v: v["val_mae"])
    best = val[0]
    results["validation"] = [{"name": v["name"], "val_mae": round(v["val_mae"], 3)} for v in val]
    results["picked"] = best["name"]

    closes = closing_lines(db_path) if db_path else {}
    te_c = [f for f in te if (f["game_date"], f["home"]) in closes]
    close = np.array([closes[(f["game_date"], f["home"])] for f in te_c])
    actual = np.array([f["margin"] for f in te_c])
    results["test_games"] = len(te)
    results["test_games_with_close"] = len(te_c)

    def evaluate(name, cols, make):
        X, y = _matrix(final_tr, cols)
        model = make().fit(X, y)
        Xt, _ = _matrix(te_c, cols)
        pred = model.predict(Xt)
        r = {"name": name,
             "mae_model": float(np.mean(np.abs(pred - actual))),
             "mae_close": float(np.mean(np.abs(-close - actual))),
             "ats": [ats(pred, actual, close, t) for t in (1, 2, 3, 4, 5)]}
        if hasattr(model, "feature_importances_"):
            imp = sorted(zip(cols, model.feature_importances_), key=lambda x: -x[1])[:10]
            r["top_features"] = [(c, round(float(v), 3)) for c, v in imp]
        return r

    results["test"] = evaluate(best["name"], best["cols"], best["make"])
    # A/B: the picked model family with and without crowd numbers
    twin_name = best["name"].replace("no crowd", "with crowd") if "no crowd" in best["name"] else best["name"].replace("with crowd", "no crowd")
    twin = next((v for v in val if v["name"] == twin_name), None)
    if twin and twin_name != best["name"]:
        results["test_ab"] = evaluate(twin["name"], twin["cols"], twin["make"])
        results["val_ab"] = {best["name"]: round(best["val_mae"], 3), twin["name"]: round(twin["val_mae"], 3)}
    base = next(v for v in val if v["name"] == "Team ratings only")
    results["test_baseline"] = evaluate(base["name"], base["cols"], base["make"])
    return results
