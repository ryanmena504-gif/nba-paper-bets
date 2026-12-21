# NBA paper betting test

A **paper-only** test of whether an open NBA model, plus an AI injury-news reader,
can beat the betting market. No sportsbook accounts, no real bets, no money moves.

## How it works

Twice a day (10:00 am and 4:45 pm Central) a GitHub Actions job:

1. Reads this season's games, scores and DraftKings lines (opening, current, closing) from
   ESPN's public scoreboard into `ledger/espn_games.csv`.
2. Runs [NBA AI](https://github.com/NBA-Betting/NBA_AI) (MIT license, pinned commit) to collect
   the NBA's official injury report and opening lines. The NBA's stats and CDN sites refuse
   GitHub's servers, so NBA AI can't add new games here; when it has no prediction for a game,
   the pick uses **team ratings** fit to this season's ESPN scores (weighted ridge regression,
   recent games count more), the same idea as NBA AI's Linear model.
3. Sends the injury report to a **free model on OpenRouter** (several free models tried in
   order, listed in `paper/config.py`) and nudges each predicted margin by up to 4 points.
4. Logs every game in `ledger/picks.csv`. When model and line disagree by 2+ points it makes
   a pretend $10 spread pick, for two versions: model alone, and model + news.
5. Places pretend bonus bets modeled on the DraftKings ($150) and FanDuel ($150) sign-up
   offers on underdog moneylines, in `ledger/bonus_bets.csv`.
6. Grades finished games: win/loss, profit, and **closing line value** (did we get a better
   number than the line at tip-off?). Writes `ledger/scorecard.md`.

## The bar

After 200 graded picks, the model passes only if it **beats the closing line on average**
and wins more than **52.4%** against the spread. Until then, no real money.

## Setup (one time)

Add a free OpenRouter key as a repository secret named `OPENROUTER_API_KEY`
(Settings > Secrets and variables > Actions > New repository secret).
Without it everything still runs, with the news nudge at 0.

Free OpenRouter models allow about 50 requests a day without credits; this job uses
two or three. Free routes can change or go away; the model ids are in `paper/config.py`,
and each run logs whether they are still listed. Only team names, tip times and the
public injury report are sent.

## Run the tests

    python -m pytest -q
