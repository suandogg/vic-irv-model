# NSW 2027 branch (`codex/nsw-2027`)

Separate NSW checkout (decision NSW-D2). Cloned from `codex/october-testing-2026-10-08` at 3d99287; Victorian code paths are unchanged.

## Done (5 Dec 2026)
- `SRC/nsw_opv.py`: six-category optional-preferential count with exhaustion (NSW-D1), by first-preference origin and alive set (NSW-D3), from 2023 ballot evidence (NSW-D4). It is a standalone module: it does not call or modify `SRC/irv.py` or `SRC/preference_engine.py`.
- `data/nsw/nsw2023_ballot_origin_sequences.csv`: all 4,701,930 formal 2023 ballots aggregated to (district, origin category, ordered later categories, ballots).
- `tools/nsw_backtest_2023.py` gives backtest results in `reports/nsw_backtest_2023/`; `TestsNSW/` holds the unit tests.

## Provisional
- `DEFAULT_SHRINKAGE_K = 5000` ballots (district vs pooled weighting) is provisional pending NSW-OPEN-1.

## Known limitation
- Six-category compression: LIB vs NAT contests, multiple independents and OTH finalists are merged at category level (e.g. Wagga Wagga 2023, Port Macquarie, Cessnock).

## Not done yet
NSW Streamlit entrypoint, NSW sheet sync, primary-vote pipeline/regions, forecast wiring.

Tests: `PYTHONHASHSEED=0 python -B -m unittest discover -s TestsNSW`
