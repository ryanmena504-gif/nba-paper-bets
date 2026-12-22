"""News reader: turns tonight's injury report into a small point nudge per game.

NBA AI's included models (Linear, XGBoost, MLP) work from team averages and
don't know who is sitting out tonight. The Vegas line does. This step sends
the NBA's official injury report (already in the database) to a free model on
OpenRouter and asks how many points the absences move each game, capped at
+/- NEWS_ADJ_CAP.

Models are tried in the order of config.NEWS_MODELS; a busy (429) model gets
one retry after a short wait before the next model is tried.

A 404 from a free model usually means OpenRouter's privacy settings block the
only providers that serve it for free (free providers may keep prompts).

With no OPENROUTER_API_KEY set, every nudge is 0 and the run still completes.
The key is read from the environment only and is never logged or saved.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import config

SYSTEM_PROMPT = """You are an NBA analyst helping score a paper-only betting model.
For each game you get: the two teams, tip time, the model's predicted margin
(home minus away, built from season team averages that ignore tonight's
absences), and the newest NBA official injury report rows for both teams.

Estimate how many points tonight's absences shift the expected home margin
compared with each team's normal healthy rotation. Positive helps the home
team, negative helps the away team. A role player out is usually worth 0 to 1
point; a star out can be worth 3 to 6. Stay between -4 and 4. If nothing
notable is missing, or you don't recognize the players, use 0.

Reply with JSON only, no other text, exactly this shape:
{"games": [{"game_id": "...", "home_adj_points": 0.0, "confidence": "low|medium|high",
"key_news": ["short fact"], "reason": "one sentence"}]}"""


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


def _parse_json(text: str) -> dict:
    """Models sometimes wrap JSON in prose or code fences; take the outer object."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def _call(api_key: str, model: str, games_payload: list[dict]) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Games tonight (JSON):\n" + json.dumps(games_payload)},
        ],
        "temperature": 0.2,
        "max_tokens": config.NEWS_MAX_TOKENS,
    }
    req = urllib.request.Request(
        config.OPENROUTER_URL,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "NBA paper test",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read())
    if "error" in data:  # OpenRouter can return 200 with an error body
        raise RuntimeError(str(data["error"].get("code", "error")))
    parsed = _parse_json(data["choices"][0]["message"].get("content") or "")
    parsed["_usage"] = data.get("usage", {})
    return parsed


def _reason(e) -> str:
    """OpenRouter's short reason for a refusal (no secrets in it), for the log."""
    try:
        body = json.loads(e.read() or b"{}")
        msg = str((body.get("error") or {}).get("message", ""))
        return msg.replace("\n", " ")[:160]
    except Exception:
        return ""


def read_news(games) -> dict[str, dict]:
    """Return {game_id: {"adj": float, "confidence":..., "key_news": [...], "reason": ...}}."""
    result = {g.game_id: {"adj": 0.0, "confidence": "none", "key_news": [], "reason": "no news read"} for g in games}
    if not games:
        return result
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    log = {"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "games": [g.game_id for g in games]}
    if not api_key:
        log["status"] = "skipped: no OPENROUTER_API_KEY secret yet"
        _append_log(log)
        for v in result.values():
            v["reason"] = "OpenRouter key not added yet"
        return result

    payload = _game_payload(games)
    parsed, errors, bad_key = None, [], False
    for model in config.NEWS_MODELS:
        for attempt in range(1 + config.NEWS_RETRIES_ON_BUSY):
            try:
                parsed = _call(api_key, model, payload)
                log["model"] = model
                break
            except urllib.error.HTTPError as e:
                errors.append(f"{model}: HTTP {e.code} {_reason(e)}".strip())
                bad_key = e.code == 401
                if e.code == 429 and attempt < config.NEWS_RETRIES_ON_BUSY:
                    time.sleep(config.NEWS_BUSY_WAIT_SECONDS)  # free models are often busy for a moment
                    continue
                break
            except Exception as e:  # timeout, bad JSON, error body
                errors.append(f"{model}: {type(e).__name__}")
                break
        if parsed is not None or bad_key:
            break  # done, or bad key (the next model won't work either)
    if errors:
        log["errors"] = errors
    if parsed is None:
        log["status"] = "failed"
        _append_log(log)
        for v in result.values():
            v["reason"] = "news read failed (" + "; ".join(errors) + ")"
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
