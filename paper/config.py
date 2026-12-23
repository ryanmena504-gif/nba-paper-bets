"""Settings for the paper test. Change numbers here, not in the code."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "ledger"
PICKS_CSV = LEDGER / "picks.csv"
BONUS_CSV = LEDGER / "bonus_bets.csv"
NEWS_LOG = LEDGER / "news_log.jsonl"
SCORECARD_MD = LEDGER / "scorecard.md"
STATE_JSON = LEDGER / "state.json"
ESPN_CSV = LEDGER / "espn_games.csv"
ESPN_PAUSE = 0.2               # seconds between ESPN requests

# Season and team-ratings settings (ratings come from ESPN final scores)
SEASON_START = "2026-10-20"
RATINGS_MIN_GAMES = 60          # don't rate teams until this many games are in
RATINGS_HALF_LIFE_DAYS = 45     # a game 45 days old counts half as much as last night's
RATINGS_RIDGE = 8.0             # pulls ratings toward average when data is thin

# Paper bankroll and staking (pretend dollars)
START_BANKROLL = 100.0
FLAT_STAKE = 10.0            # every spread pick risks $10 of pretend money
DEFAULT_ODDS = -110          # used when the line has no price

# A pick is made when model and line disagree by at least this many points
EDGE_THRESHOLD = 2.0

# The news nudge is capped so one bad read can't swing a pick wildly
NEWS_ADJ_CAP = 4.0
NEWS_ADJ_CAP_KNOWN = 2.0          # when the player-stats model already removed Out/Doubtful players
PLAYER_STATS_PREDICTOR = "Player-stats model"
MODEL_REMOVES_STATUSES = {"out", "doubtful"}
# Free models on OpenRouter, tried in this order (change ids here)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# DeepSeek V4 Flash's and Kimi K2.6's free routes were not listed on Dec 21, 2026,
# so these are free models that were. INTELLECT-4 is built on DeepSeek V4 Flash.
NEWS_MODELS = [
    "prime-intellect/intellect-4:free",
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
]
NEWS_MAX_TOKENS = 6000
NEWS_RETRIES_ON_BUSY = 1
NEWS_BUSY_WAIT_SECONDS = 20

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
