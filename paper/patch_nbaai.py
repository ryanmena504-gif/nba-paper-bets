"""stats.nba.com times out from GitHub's servers, so point NBA AI's schedule
at the NBA's public CDN copy of the same data (same leagueSchedule format).

    python paper/patch_nbaai.py nbaai/config.yaml
"""
import sys

import yaml

CDN_SCHEDULE = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"

path = sys.argv[1]
cfg = yaml.safe_load(open(path))
api = cfg["nba_api"]
api["schedule_endpoint"] = CDN_SCHEDULE
api["schedule_headers"] = dict(api["pbp_live_headers"])  # carries the nba.com Referer the CDN wants
with open(path, "w") as f:
    yaml.safe_dump(cfg, f, sort_keys=False)
print("NBA AI schedule now read from", CDN_SCHEDULE)
