# Backtest: stats only, trained on 2019-20 to 2024-25, tested on 2025-26

Run 2026-12-22 07:44 UTC. Inputs are numbers only: player box scores (who suited up and their per-minute production), team margin ratings, rest, back-to-backs, travel, and, as an A/B, crowd size and neutral site. No news and no betting lines go in; closing lines are used only to grade.

Games: {'train_pick': 5439, 'validate': 1153, 'train_final': 6592, 'test': 1153}. Test games with a closing line: 1151 of 1153.

**Model picked on 2024-25 (never saw 2025-26):** Linear, alpha 1, with crowd

## 2025-26 test against closing lines (bet when model and line disagree by N points, -110)

| Disagreement | Bets | W-L-P | Win % (95% range) | ROI |
|---|---|---|---|---|
| 1+ pts | 759 | 376-382-1 | 49.6% (46-53%) | -5.3% |
| 2+ pts | 419 | 207-212-0 | 49.4% (45-54%) | -5.7% |
| 3+ pts | 229 | 118-111-0 | 51.5% (45-58%) | -1.6% |
| 4+ pts | 100 | 51-49-0 | 51.0% (41-61%) | -2.6% |
| 5+ pts | 36 | 20-16-0 | 55.6% (39-72%) | +6.1% |

Break-even is 52.4%. Average miss on the final margin: model 11.01 points, closing line 10.87 points.

## Crowd size A/B

- Validation (2024-25) average miss: {'Linear, alpha 1, with crowd': 10.736, 'Linear, alpha 1, no crowd': 10.744}
- 2025-26 average miss: Linear, alpha 1, with crowd 11.01; Linear, alpha 1, no crowd 11.02
- 2025-26 at 3+ points: Linear, alpha 1, with crowd | 3+ pts | 229 | 118-111-0 | 51.5% (45-58%) | -1.6% |; Linear, alpha 1, no crowd | 3+ pts | 230 | 117-113-0 | 50.9% (44-57%) | -2.9% |

## Baseline: team ratings only

Average miss 11.41; at 3+ points | 3+ pts | 469 | 223-246-0 | 47.5% (43-52%) | -9.2% |

## All models tried on 2024-25 (lower is better)

| Model | Average miss |
|---|---|
| Linear, alpha 1, with crowd | 10.736 |
| Linear, alpha 10, with crowd | 10.737 |
| Linear, alpha 100, with crowd | 10.743 |
| Linear, alpha 1, no crowd | 10.744 |
| Linear, alpha 10, no crowd | 10.745 |
| Linear, alpha 100, no crowd | 10.748 |
| XGBoost d3 n400 lr0.03, no crowd | 10.756 |
| XGBoost d3 n800 lr0.02, with crowd | 10.758 |
| XGBoost d3 n800 lr0.02, no crowd | 10.768 |
| XGBoost d3 n400 lr0.03, with crowd | 10.778 |
| XGBoost d4 n400 lr0.03, no crowd | 10.809 |
| XGBoost d5 n300 lr0.03, no crowd | 10.810 |
| XGBoost d4 n400 lr0.03, with crowd | 10.812 |
| XGBoost d5 n300 lr0.03, with crowd | 10.829 |
| Team ratings only | 11.095 |
