# NBA paper betting test

A **paper-only** test of whether an open NBA model, plus a DeepSeek news reader,
can beat the betting market. No sportsbook accounts, no real bets, no money moves.

## How it works

Twice a day (10:00 am and 4:45 pm Central) a GitHub Actions job:

1. Runs [NBA AI](https://github.com/NBA-Betting/NBA_AI) (MIT license, pinned commit) to
   collect results, DraftKings lines (opening, current, closing) and the NBA's official
   injury report, and to predict tonight's margins with its included models.
2. Asks **DeepSeek V4.1 Flash** (`deepseek-flash`) to read the injury report and the latest
   lineup news on the web, and nudge each predicted margin by up to 4 points.
3. Logs every game in `ledger/picks.csv`. When model and line disagree by 2+ points it makes
   a pretend $10 spread pick, for two versions: model alone, and model + news.
4. Places pretend bonus bets modeled on the DraftKings ($150) and FanDuel ($150) sign-up
   offers on underdog moneylines, in `ledger/bonus_bets.csv`.
5. Grades finished games: win/loss, profit, and **closing line value** (did we get a better
   number than the line at tip-off?). Writes `ledger/scorecard.md`.

## The bar

After 200 graded picks, the model passes only if it **beats the closing line on average**
and wins more than **52.4%** against the spread. Until then, no real money.

## Setup (one time)

Add your DeepSeek key as a repository secret named `DEEPSEEK_API_KEY`
(Settings > Secrets and variables > Actions > New repository secret).
Without it everything still runs, with the news nudge at 0.

## Run the tests

    python -m pytest -q
