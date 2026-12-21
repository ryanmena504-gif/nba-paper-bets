"""Builds ledger/scorecard.md from the ledgers."""
from __future__ import annotations

from datetime import datetime, timezone

from . import config

BREAKEVEN = 52.38  # win rate needed at -110


def _arm(picks, side_key, result_key, profit_key):
    bets = [p for p in picks if p[side_key] and p[result_key]]
    w = sum(p[result_key] == "WIN" for p in bets)
    l = sum(p[result_key] == "LOSS" for p in bets)
    pu = sum(p[result_key] == "PUSH" for p in bets)
    profit = sum(float(p[profit_key] or 0) for p in bets)
    risked = config.FLAT_STAKE * len(bets)
    return {
        "n": len(bets), "w": w, "l": l, "p": pu,
        "win_pct": 100 * w / (w + l) if (w + l) else 0.0,
        "profit": profit, "roi": 100 * profit / risked if risked else 0.0,
    }


def build(picks: list[dict], bonus: list[dict], state: dict) -> str:
    news = _arm(picks, "side", "result", "profit")
    base = _arm(picks, "base_side", "base_result", "base_profit")
    clvs = [float(p["clv_points"]) for p in picks if p["clv_points"] not in ("", None)]
    avg_clv = sum(clvs) / len(clvs) if clvs else 0.0
    beat_close = 100 * sum(c > 0 for c in clvs) / len(clvs) if clvs else 0.0

    graded_games = [p for p in picks if p["home_score"] not in ("", None)]
    def mae(key):
        errs = []
        for p in graded_games:
            actual = int(p["home_score"]) - int(p["away_score"])
            if key == "close":
                if p["closing_line"] in ("", None):
                    continue
                pred = -float(p["closing_line"])
            else:
                pred = float(p[key])
            errs.append(abs(actual - pred))
        return (sum(errs) / len(errs), len(errs)) if errs else (0.0, 0)
    mae_model, n_mae = mae("model_margin")
    mae_adj, _ = mae("adj_margin")
    mae_close, _ = mae("close")

    issued = sum(float(t["amount"]) for t in bonus if t["kind"] == "bonus")
    bonus_won = sum(float(t["payout"] or 0) for t in bonus if t["kind"] == "bonus" and t["result"] == "WIN")
    expired = sum(float(t["amount"]) for t in bonus if t["kind"] == "bonus" and t["status"] == "expired")
    qual = sum(float(t["payout"] or 0) for t in bonus if t["kind"] == "qualifying" and t["result"])
    pending = sum(1 for t in bonus if t["status"] == "placed")

    bankroll = config.START_BANKROLL + news["profit"]
    combined = bankroll + bonus_won + qual

    if news["n"] < config.TARGET_PICKS:
        verdict = f"Too early to judge: {news['n']} of {config.TARGET_PICKS} graded picks."
    elif avg_clv > 0 and news["win_pct"] > BREAKEVEN:
        verdict = "Passes the bar: beats the closing line on average and wins more than 52.4%."
    else:
        verdict = "Does not pass yet: it needs to beat the closing line on average and win more than 52.4%."

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# NBA paper test scorecard",
        "",
        f"Updated {now}. Pretend money only. Started {state.get('start_date', '?')}.",
        "",
        f"**Verdict:** {verdict}",
        "",
        "## Spread picks ($10 pretend stake each)",
        "",
        "| Version | Picks | W-L-P | Win % | Profit | ROI |",
        "|---|---|---|---|---|---|",
        f"| Model + DeepSeek news | {news['n']} | {news['w']}-{news['l']}-{news['p']} | {news['win_pct']:.1f}% | ${news['profit']:+.2f} | {news['roi']:+.1f}% |",
        f"| Model alone | {base['n']} | {base['w']}-{base['l']}-{base['p']} | {base['win_pct']:.1f}% | ${base['profit']:+.2f} | {base['roi']:+.1f}% |",
        "",
        f"Break-even at -110 is {BREAKEVEN}%.",
        "",
        "## Closing line value (the honest test)",
        "",
        f"- Average closing line value: {avg_clv:+.2f} points over {len(clvs)} picks",
        f"- Picks that beat the closing line: {beat_close:.0f}%",
        f"- Average miss on the final margin, {n_mae} games: model {mae_model:.2f}, model + news {mae_adj:.2f}, Vegas closing line {mae_close:.2f}",
        "",
        "## Pretend sign-up bonuses (DraftKings $150, FanDuel $150)",
        "",
        f"- Bonus bets issued so far: ${issued:.0f} total planned; won ${bonus_won:.2f}; expired unused ${expired:.0f}; waiting on games: {pending}",
        f"- Qualifying $5 bets net: ${qual:+.2f}",
        "",
        "## Pretend bankroll",
        "",
        f"- Spread picks alone: ${bankroll:.2f} (started at ${config.START_BANKROLL:.0f})",
        f"- With the bonus bets added: ${combined:.2f}",
        "",
    ]
    return "\n".join(lines)
