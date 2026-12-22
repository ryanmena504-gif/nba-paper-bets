"""Paper ledger: makes picks, places pretend bonus bets, grades results.

Everything here is pretend money written to CSV files. Nothing contacts a
sportsbook.
"""
from __future__ import annotations

import csv
import json
import math
from datetime import date, datetime, timedelta, timezone

from . import config
from .nbaai_db import eastern_date

PICK_FIELDS = [
    "game_id", "made_at_utc", "game_date", "tip_utc", "away", "home", "predictor",
    "model_margin", "news_adj", "news_conf", "news_reason", "adj_margin",
    "open_line", "line_at_pick", "odds_home", "odds_away",
    "base_side", "base_edge", "side", "edge", "stake", "odds",
    "closing_line", "home_score", "away_score",
    "result", "profit", "base_result", "base_profit", "clv_points", "graded_at_utc",
]
BONUS_FIELDS = [
    "token_id", "kind", "book", "amount", "issued_date", "expires_date", "status",
    "game_id", "game_date", "side", "bet_on", "odds", "model_win_prob", "placed_at_utc",
    "result", "payout",
]


# ---------- small helpers ----------

def american_to_decimal(odds) -> float:
    odds = float(odds)
    return 1 + odds / 100 if odds > 0 else 1 + 100 / abs(odds)


def norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def home_win_prob(margin: float) -> float:
    return norm_cdf(margin / config.MARGIN_SD)


def _f(v):
    return None if v in (None, "") else float(v)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_csv(path, fields) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return [{k: r.get(k, "") for k in fields} for r in csv.DictReader(f)]


def write_csv(path, fields, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def load_state() -> dict:
    if config.STATE_JSON.exists():
        return json.loads(config.STATE_JSON.read_text())
    return {}


def save_state(state: dict) -> None:
    config.STATE_JSON.write_text(json.dumps(state, indent=2) + "\n")


# ---------- picks ----------

def decide(margin: float, line: float):
    """Return (side, edge). edge > 0 favors home against the Vegas home line."""
    edge = margin + line
    if edge >= config.EDGE_THRESHOLD:
        return "HOME", round(edge, 2)
    if edge <= -config.EDGE_THRESHOLD:
        return "AWAY", round(edge, 2)
    return "", round(edge, 2)


def make_picks(games, news: dict, picks: list[dict], made_at: datetime) -> list[dict]:
    """Add one ledger row per new game that has a prediction and a line."""
    have = {p["game_id"] for p in picks}
    new_rows = []
    for g in games:
        if g.game_id in have or g.model_spread is None or g.current_spread is None:
            continue
        n = news.get(g.game_id, {"adj": 0.0, "confidence": "none", "reason": ""})
        adj_margin = g.model_spread + n["adj"]
        base_side, base_edge = decide(g.model_spread, g.current_spread)
        side, edge = decide(adj_margin, g.current_spread)
        odds = ""
        if side == "HOME":
            odds = g.current_home_odds or config.DEFAULT_ODDS
        elif side == "AWAY":
            odds = g.current_away_odds or config.DEFAULT_ODDS
        new_rows.append({
            **{k: "" for k in PICK_FIELDS},
            "game_id": g.game_id, "made_at_utc": iso(made_at), "game_date": eastern_date(g.tip_utc),
            "tip_utc": g.tip_utc, "away": g.away, "home": g.home, "predictor": g.predictor,
            "model_margin": round(g.model_spread, 2), "news_adj": n["adj"],
            "news_conf": n.get("confidence", ""), "news_reason": n.get("reason", ""),
            "adj_margin": round(adj_margin, 2),
            "open_line": "" if g.open_spread is None else g.open_spread,
            "line_at_pick": g.current_spread,
            "odds_home": g.current_home_odds or "", "odds_away": g.current_away_odds or "",
            "base_side": base_side, "base_edge": base_edge, "side": side, "edge": edge,
            "stake": config.FLAT_STAKE if side else "", "odds": odds,
        })
    return new_rows


def grade_spread(side: str, line: float, hs: int, as_: int, stake: float, odds) -> tuple[str, float]:
    if not side:
        return "", 0.0
    home_cover = (hs - as_) + line
    value = home_cover if side == "HOME" else -home_cover
    if value == 0:
        return "PUSH", 0.0
    if value > 0:
        return "WIN", round(stake * (american_to_decimal(odds or config.DEFAULT_ODDS) - 1), 2)
    return "LOSS", -stake


def clv_points(side: str, line_at_pick: float, closing: float):
    if not side or closing is None:
        return ""
    return round(line_at_pick - closing if side == "HOME" else closing - line_at_pick, 2)


def grade_picks(conn, picks: list[dict], final_fn) -> int:
    graded = 0
    for p in picks:
        if p["graded_at_utc"]:
            continue
        fin = final_fn(conn, p["game_id"])
        if fin is None or fin.home_score is None:
            continue
        line = float(p["line_at_pick"])
        hs, as_ = int(fin.home_score), int(fin.away_score)
        p["home_score"], p["away_score"] = hs, as_
        p["closing_line"] = "" if fin.closing_spread is None else fin.closing_spread
        p["result"], p["profit"] = grade_spread(p["side"], line, hs, as_, config.FLAT_STAKE, p["odds"])
        base_odds = (p["odds_home"] if p["base_side"] == "HOME" else p["odds_away"]) or config.DEFAULT_ODDS
        p["base_result"], p["base_profit"] = grade_spread(p["base_side"], line, hs, as_, config.FLAT_STAKE, base_odds)
        p["clv_points"] = clv_points(p["side"], line, fin.closing_spread)
        p["graded_at_utc"] = iso(now_utc())
        graded += 1
    return graded


def refresh_closing(picks: list[dict], final_fn) -> int:
    """If a truer closing line arrives after grading, update closing line and CLV."""
    changed = 0
    for p in picks:
        if not p["graded_at_utc"]:
            continue
        fin = final_fn(None, p["game_id"])
        if fin is None or fin.closing_spread is None:
            continue
        if p["closing_line"] in ("", None) or float(p["closing_line"]) != float(fin.closing_spread):
            p["closing_line"] = fin.closing_spread
            p["clv_points"] = clv_points(p["side"], float(p["line_at_pick"]), fin.closing_spread)
            changed += 1
    return changed


# ---------- pretend bonus bets ----------

def ensure_bonus_tokens(bonus: list[dict], start: date) -> list[dict]:
    if bonus:
        return bonus
    rows = []
    for book in ("DraftKings", "FanDuel"):
        rows.append({**{k: "" for k in BONUS_FIELDS}, "token_id": f"{book}-qual", "kind": "qualifying", "book": book,
                     "amount": config.QUALIFYING_STAKE, "issued_date": start.isoformat(),
                     "expires_date": "", "status": "unused"})
    for i, (book, offset, amount) in enumerate(config.BONUS_TOKENS):
        issued = start + timedelta(days=offset)
        rows.append({**{k: "" for k in BONUS_FIELDS}, "token_id": f"{book}-{i:02d}", "kind": "bonus", "book": book, "amount": amount,
                     "issued_date": issued.isoformat(),
                     "expires_date": (issued + timedelta(days=config.BONUS_EXPIRY_DAYS)).isoformat(),
                     "status": "unused"})
    return rows


def place_bonus_bets(bonus: list[dict], games, news: dict, picks_today: list[dict], today: date, made_at: datetime) -> int:
    """Qualifying bets ride on the day's strongest spread pick; bonus tokens go
    on underdog moneylines the model likes. Returns number placed."""
    placed = 0
    # Expire tokens that ran out unused
    for t in bonus:
        if t["status"] == "unused" and t["expires_date"] and date.fromisoformat(t["expires_date"]) < today:
            t["status"], t["result"], t["payout"] = "expired", "EXPIRED", 0
    # Qualifying $5 bets on the best spread pick
    best = max((p for p in picks_today if p["side"]), key=lambda p: abs(float(p["edge"])), default=None)
    for t in bonus:
        if t["kind"] == "qualifying" and t["status"] == "unused" and best:
            side_team = best["home"] if best["side"] == "HOME" else best["away"]
            t.update({"status": "placed", "game_id": best["game_id"], "game_date": best["game_date"],
                      "side": best["side"],
                      "bet_on": f"{side_team} spread {best['line_at_pick'] if best['side']=='HOME' else -float(best['line_at_pick'])}",
                      "odds": best["odds"], "placed_at_utc": iso(made_at)})
            placed += 1
    # Candidate underdog moneylines
    cands = []
    for g in games:
        if g.ml_home is None or g.ml_away is None or g.model_spread is None:
            continue
        margin = g.model_spread + news.get(g.game_id, {}).get("adj", 0.0)
        ph = home_win_prob(margin)
        for side, team, ml, p in (("HOME", g.home, g.ml_home, ph), ("AWAY", g.away, g.ml_away, 1 - ph)):
            if ml >= config.BONUS_MIN_ML:
                cands.append({"g": g, "side": side, "team": team, "ml": ml, "p": p,
                              "value": p * (american_to_decimal(ml) - 1)})
    cands.sort(key=lambda c: c["value"], reverse=True)
    per_game: dict[str, int] = {}
    tokens = sorted((t for t in bonus if t["kind"] == "bonus" and t["status"] == "unused"
                     and date.fromisoformat(t["issued_date"]) <= today), key=lambda t: t["expires_date"])
    for t in tokens:
        expiring = date.fromisoformat(t["expires_date"]) <= today + timedelta(days=1)
        for c in cands:
            gid = c["g"].game_id
            if per_game.get(gid, 0) >= 2:
                continue
            if c["value"] < 0.70 and not expiring:
                continue
            t.update({"status": "placed", "game_id": gid, "game_date": eastern_date(c["g"].tip_utc),
                      "side": c["side"], "bet_on": f"{c['team']} moneyline", "odds": c["ml"],
                      "model_win_prob": round(c["p"], 3), "placed_at_utc": iso(made_at)})
            per_game[gid] = per_game.get(gid, 0) + 1
            placed += 1
            break
    return placed


def grade_bonus(conn, bonus: list[dict], picks: list[dict], final_fn) -> int:
    graded = 0
    by_game = {p["game_id"]: p for p in picks}
    for t in bonus:
        if t["status"] != "placed":
            continue
        fin = final_fn(conn, t["game_id"])
        if fin is None or fin.home_score is None:
            continue
        hs, as_ = int(fin.home_score), int(fin.away_score)
        amount = float(t["amount"])
        if t["kind"] == "qualifying":
            p = by_game.get(t["game_id"])
            res, profit = grade_spread(t["side"], float(p["line_at_pick"]), hs, as_, amount, t["odds"]) if p else ("", 0)
            t["result"], t["payout"] = res, profit
        else:
            won = (hs > as_) if t["side"] == "HOME" else (as_ > hs)
            # Bonus bets: stake is not returned, only the profit is paid
            t["result"] = "WIN" if won else "LOSS"
            t["payout"] = round(amount * (american_to_decimal(t["odds"]) - 1), 2) if won else 0.0
        t["status"] = "graded"
        graded += 1
    return graded
