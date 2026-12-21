"""Read-only queries against the NBA AI SQLite database.

NBA AI (github.com/NBA-Betting/NBA_AI, MIT license) collects games, DraftKings
lines via ESPN, the NBA's official injury report and its own predictions. This
module only reads from that database.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import dataclass, field
from typing import Optional

PREFERRED_PREDICTORS = ("Ensemble", "Tree", "Linear", "MLP", "Baseline")


@dataclass
class Game:
    game_id: str
    tip_utc: str
    home: str
    away: str
    status: int
    model_spread: Optional[float] = None      # home minus away, positive = home better
    model_win_pct: Optional[float] = None
    predictor: Optional[str] = None
    open_spread: Optional[float] = None       # Vegas home line, negative = home favored
    current_spread: Optional[float] = None
    current_home_odds: Optional[int] = None
    current_away_odds: Optional[int] = None
    ml_home: Optional[int] = None
    ml_away: Optional[int] = None
    injuries: list = field(default_factory=list)


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def upcoming_games(conn, now_utc: str, until_utc: str) -> list[Game]:
    """Games that tip after now and before `until`, with prediction and line."""
    rows = conn.execute(
        """
        SELECT game_id, date_time_utc, home_team, away_team, status
        FROM Games
        WHERE date_time_utc > ? AND date_time_utc <= ?
          AND season_type IN ('Regular Season', 'Post Season')
          AND COALESCE(status_text, '') != 'PPD'
        ORDER BY date_time_utc
        """,
        (now_utc, until_utc),
    ).fetchall()
    games = [Game(r["game_id"], r["date_time_utc"], r["home_team"], r["away_team"], r["status"]) for r in rows]
    for g in games:
        _attach_prediction(conn, g)
        _attach_lines(conn, g)
        _attach_injuries(conn, g)
    return games


def _attach_prediction(conn, g: Game) -> None:
    preds = {
        r["predictor"]: r["prediction_set"]
        for r in conn.execute(
            "SELECT predictor, prediction_set FROM Predictions WHERE game_id = ?",
            (g.game_id,),
        )
    }
    for name in PREFERRED_PREDICTORS:
        if name in preds:
            p = json.loads(preds[name])
            spread = p.get("pred_spread")
            if spread is None and p.get("pred_home_score") is not None:
                spread = p["pred_home_score"] - p["pred_away_score"]
            if spread is None:
                continue
            g.model_spread = float(spread)
            g.model_win_pct = p.get("pred_home_win_pct")
            g.predictor = name
            return


def _attach_lines(conn, g: Game) -> None:
    if not _table_exists(conn, "Betting"):
        return
    r = conn.execute(
        """
        SELECT espn_opening_spread, espn_current_spread,
               espn_current_spread_home_odds, espn_current_spread_away_odds,
               espn_current_ml_home, espn_current_ml_away
        FROM Betting WHERE game_id = ?
        """,
        (g.game_id,),
    ).fetchone()
    if r:
        g.open_spread = r["espn_opening_spread"]
        g.current_spread = r["espn_current_spread"]
        g.current_home_odds = r["espn_current_spread_home_odds"]
        g.current_away_odds = r["espn_current_spread_away_odds"]
        g.ml_home = r["espn_current_ml_home"]
        g.ml_away = r["espn_current_ml_away"]


def eastern_date(tip_utc: str) -> str:
    """NBA game dates are Eastern dates; a 7pm CT tip is already tomorrow in UTC."""
    dt = datetime.fromisoformat(tip_utc.replace("Z", "+00:00"))
    return dt.astimezone(ZoneInfo("America/New_York")).date().isoformat()


def _attach_injuries(conn, g: Game) -> None:
    if not _table_exists(conn, "InjuryReports"):
        return
    game_date = eastern_date(g.tip_utc)
    rows = conn.execute(
        """
        SELECT team, player_name, status, report_timestamp
        FROM InjuryReports
        WHERE source = 'NBA_Official' AND team IN (?, ?)
          AND game_date = ?
        ORDER BY report_timestamp DESC
        """,
        (g.home, g.away, game_date),
    ).fetchall()
    seen = set()
    for r in rows:  # newest status per player only
        key = (r["team"], r["player_name"])
        if key in seen:
            continue
        seen.add(key)
        g.injuries.append({"team": r["team"], "player": r["player_name"], "status": r["status"]})


@dataclass
class Final:
    home_score: Optional[int]
    away_score: Optional[int]
    closing_spread: Optional[float]
    closing_ml_home: Optional[int]
    closing_ml_away: Optional[int]


def final_result(conn, game_id: str) -> Optional[Final]:
    """Final score and closing line, or None if the game isn't final yet."""
    gs = conn.execute(
        "SELECT home_score, away_score FROM GameStates WHERE game_id = ? AND is_final_state = 1 LIMIT 1",
        (game_id,),
    ).fetchone()
    if not gs:
        return None
    b = None
    if _table_exists(conn, "Betting"):
        b = conn.execute(
            """
            SELECT COALESCE(espn_closing_spread, covers_closing_spread) AS cs,
                   espn_closing_ml_home, espn_closing_ml_away
            FROM Betting WHERE game_id = ?
            """,
            (game_id,),
        ).fetchone()
    return Final(
        gs["home_score"], gs["away_score"],
        b["cs"] if b else None,
        b["espn_closing_ml_home"] if b else None,
        b["espn_closing_ml_away"] if b else None,
    )


def enrich(conn, g: Game, espn_id: str) -> None:
    """Fill what NBA AI's database knows about an ESPN game: its prediction
    (if NBA AI made one), the opening line, and tonight's injury report."""
    if conn is None:
        return
    if _table_exists(conn, "Betting"):
        r = conn.execute(
            "SELECT game_id, espn_opening_spread FROM Betting WHERE espn_event_id = ?", (str(espn_id),)
        ).fetchone()
        if r:
            if g.open_spread is None and r["espn_opening_spread"] is not None:
                g.open_spread = r["espn_opening_spread"]
            if _table_exists(conn, "Predictions"):
                nba = Game(r["game_id"], g.tip_utc, g.home, g.away, g.status)
                _attach_prediction(conn, nba)
                if nba.model_spread is not None:
                    g.model_spread, g.model_win_pct, g.predictor = nba.model_spread, nba.model_win_pct, "NBA AI " + nba.predictor
    _attach_injuries(conn, g)
