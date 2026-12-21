"""DeepSeek news reader: turns tonight's injury and lineup news into a small
point nudge for each game.

NBA AI's included models (Linear, XGBoost, MLP) work from team averages and
don't know who is sitting out tonight. The Vegas line does. This step asks
DeepSeek V4.1 Flash to read the NBA's official injury report (already in the
database) plus the latest lineup news it finds on the web, and say how many
points that news moves each game, capped at +/- NEWS_ADJ_CAP.

With no DEEPSEEK_API_KEY set, every nudge is 0 and the run still completes.
The key is read from the environment only and is never logged or saved.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import config

SYSTEM_PROMPT = """You are an NBA analyst helping score a paper-only betting model.
For each game you get: the two teams, tip time, the model's predicted margin
(home minus away, built from season team averages that ignore tonight's
absences), and the newest NBA official injury report rows.

Use the web search tool to check the latest lineup and injury news for each
game (confirmed outs, returns, rest days, minutes limits) as of right now.

Then estimate how many points tonight's availability news shifts the expected
home margin compared with each team's normal healthy rotation. Positive helps
the home team, negative helps the away team. A role player out is usually
worth 0 to 1 point; a star out can be worth 3 to 6. Stay between -4 and 4.
If the news is unclear or nothing notable changed, use 0.

Reply in JSON only, exactly this shape:
{"games": [{"game_id": "...", "home_adj_points": 0.0, "confidence": "low|medium|high",
"key_news": ["short fact", "..."], "reason": "one sentence"}]}"""


def _game_payload(games) -> list[dict]:
    out = []
    for g in games:
        out.append({
            "game_id": g.game_id,
            "home": g.home,
            "away": g.away,
            "tip_utc": g.tip_utc,
            "model_home_margin": None if g.model_spread is None else round(g.model_spread, 1),
            "injury_report": [i for i in g.injuries if (i.get("status") or "").lower() not in ("available", "")],
        })
    return out


def _call_deepseek(api_key: str, games_payload: list[dict], use_web: bool) -> dict:
    body = {
        "model": config.DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Games tonight (JSON):\n" + json.dumps(games_payload)},
        ],
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": config.DEEPSEEK_MAX_TOKENS,
    }
    if use_web:
        body["tools"] = [{"type": "deepseek_web_search"}]
    req = urllib.request.Request(
        config.DEEPSEEK_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read())
    content = data["choices"][0]["message"].get("content") or "{}"
    parsed = json.loads(content)
    parsed["_usage"] = data.get("usage", {})
    return parsed


def read_news(games) -> dict[str, dict]:
    """Return {game_id: {"adj": float, "confidence":..., "key_news": [...], "reason": ...}}."""
    result = {g.game_id: {"adj": 0.0, "confidence": "none", "key_news": [], "reason": "no news read"} for g in games}
    if not games:
        return result
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    log = {"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "games": [g.game_id for g in games]}
    if not api_key:
        log["status"] = "skipped: no DEEPSEEK_API_KEY secret yet"
        _append_log(log)
        for v in result.values():
            v["reason"] = "DeepSeek key not added yet"
        return result

    payload = _game_payload(games)
    parsed, err = None, None
    for use_web in (True, False):  # fall back to no web search if the tool is refused
        try:
            parsed = _call_deepseek(api_key, payload, use_web)
            log["web_search"] = use_web
            break
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}"
            if e.code in (401, 402):  # bad key or no balance: no point retrying
                break
        except Exception as e:  # network, bad JSON
            err = type(e).__name__
    if parsed is None:
        log["status"] = f"failed: {err}"
        if err == "HTTP 402":
            log["status"] += " (DeepSeek balance is empty)"
        _append_log(log)
        for v in result.values():
            v["reason"] = f"news read failed ({err})"
        return result

    log["status"] = "ok"
    log["usage"] = parsed.pop("_usage", {})
    for item in parsed.get("games", []):
        gid = str(item.get("game_id", ""))
        if gid not in result:
            continue
        try:
            adj = float(item.get("home_adj_points", 0) or 0)
        except (TypeError, ValueError):
            adj = 0.0
        adj = max(-config.NEWS_ADJ_CAP, min(config.NEWS_ADJ_CAP, adj))
        result[gid] = {
            "adj": round(adj, 1),
            "confidence": str(item.get("confidence", "low"))[:10],
            "key_news": [str(x)[:160] for x in (item.get("key_news") or [])][:5],
            "reason": str(item.get("reason", ""))[:240],
        }
    log["result"] = result
    _append_log(log)
    return result


def _append_log(entry: dict) -> None:
    config.LEDGER.mkdir(parents=True, exist_ok=True)
    with open(config.NEWS_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")
