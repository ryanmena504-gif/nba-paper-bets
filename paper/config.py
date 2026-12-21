"""Settings for the paper test. Change numbers here, not in the code."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "ledger"
PICKS_CSV = LEDGER / "picks.csv"
BONUS_CSV = LEDGER / "bonus_bets.csv"
NEWS_LOG = LEDGER / "news_log.jsonl"
SCORECARD_MD = LEDGER / "scorecard.md"
STATE_JSON = LEDGER / "state.json"

# Paper bankroll and staking (pretend dollars)
START_BANKROLL = 100.0
FLAT_STAKE = 10.0            # every spread pick risks $10 of pretend money
DEFAULT_ODDS = -110          # used when the line has no price

# A pick is made when model and line disagree by at least this many points
EDGE_THRESHOLD = 2.0

# The news nudge is capped so one bad read can't swing a pick wildly
NEWS_ADJ_CAP = 4.0
# Free models on OpenRouter, tried in this order (change ids here)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
NEWS_MODELS = [
    "deepseek/deepseek-v4-flash:free",   # main: DeepSeek V4 Flash, free route
    "moonshotai/kimi-k2.6:free",         # backup if the first call fails or is rate-limited
]
NEWS_MAX_TOKENS = 3000

# NBA game margins have a standard deviation of roughly 12 to 13 points.
MARGIN_SD = 12.5

# Pretend sign-up bonuses, modeled on the Louisiana offers seen Dec 2026.
# Each token: (book, day offset from start, amount). Bonus bets expire 7 days
# after they're issued and the stake is NOT returned when they win.
QUALIFYING_STAKE = 5.0
BONUS_EXPIRY_DAYS = 7
BONUS_TOKENS = (
    # DraftKings: bet $5, get $150 = two $25 now, two more on day 7 and day 14
    [("DraftKings", d, 25.0) for d in (0, 0, 7, 7, 14, 14)]
    # FanDuel: bet $5, get $150 = $10 a day for 15 days
    + [("FanDuel", d, 10.0) for d in range(15)]
)
# Bonus bets go on underdog moneylines at these odds or longer
BONUS_MIN_ML = 150

# Scorecard checkpoint
TARGET_PICKS = 200
