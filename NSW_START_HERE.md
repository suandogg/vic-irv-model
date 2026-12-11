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

## App (added 5 Dec 2026)
- `streamlit run nsw_app.py`: statewide primaries go to seat primaries, then the OPV count. Shows seats, regions (12 Parliament regions) and a seat-by-seat count trace. Deterministic only.
- `SRC/nsw_model.py`: reuses the unchanged Victorian `build_corrected_primary_table` (additive PVI + ON index, raked to the 93-seat mean).
- `tools/nsw_build_inputs.py` builds `data/nsw/NSW_PRIMARY_INPUTS.csv` and `NSW_DEFAULT_TARGETS.csv` (2023 seat means).
- `nsw_sync_from_sheets.py`: read-only refresh of SEAT HELPER from the NSW sheet, then rebuilds the inputs. **Untested**: it needs credentials.json and view access for the service account.
- At default (2023) targets, 92/93 seats match the 2023 winners (Holsworthy flips by 0.05 pp because ON is spread to all seats); ALP 2PP 53.8% vs official 54.0%.

## Provisional input choices (need review)
- PVI comes from 2023 only (no 75/25 two-election weighting on current boundaries).
- **ON geography (updated 7 Dec 2026, Victorian D-012 method):** `tools/nsw_build_on_strength.py` turns the 2025 federal House One Nation vote into a seat index.
  - Booth ON shares (declaration votes use the division's vote-type share) are applied to AEC 'votes by SA1'.
  - SA1s are split across districts by Mesh Block area (ABS SED 2025 + MB 2021).
  - ON_strength = district share / NSW share (6.02%). District federal ON shares run from 1.5% (Willoughby) to 15.9% (Cessnock). Correlation with the old 2023 LC proxy is 0.75.
  - Output: `data/nsw/nsw_on_strength_fed2025.csv`; 8 votes unmatched. Raw inputs are in `nsw_2027_ground_work/data/raw/federal2025/`.
  - ON alpha is 0.8 (Victorian PARAMS). The LC proxy is kept as `ON_strength_lc2023` for comparison only.
- **ON geography, Senate adjustment (decision NSW-D14, 8 Dec 2026; amends NSW-D8):** `tools/nsw_build_on_strength_senate.py` multiplies the House index by each district's division Senate/House ON ratio, a vote-weighted mean using the same SA1 → district weights.
  - Why: the House ON vote reflects each division's House candidate field. Short fields inflate it (Kingsford Smith, Sydney, Grayndler: factor 0.57–0.62); strong independents or Nationals contests suppress it (Page, Farrer, Calare, Cowper: 1.38–1.54). The Senate ballot is the same everywhere.
  - Evidence: Victoria 2026 under actual primaries. ON seat RMSE fell 4.50 → 2.82 with no fitted parameters, and central seats rose 71 → 76/88 (`reports/residual_study_2026-12-08`).
  - `ON_strength` in `NSW_PRIMARY_INPUTS.csv` is now the Senate-adjusted index. `ON_strength_house2025` keeps the unadjusted House index for comparison. Raw division totals: `nsw_2027_ground_work/data/raw/federal2025/aec2025_nsw_division_on_house_senate.csv`.
  - Effect at the 8 Dec poll aggregate: ALP 49 → 48, ON 9 → 12, IND 3 → 1, LNP 29. Dubbo, Murray, Orange and Oxley go to ON; Hawkesbury and Winston Hills go to LNP. No change at the 2023 default targets.
- Seat-mean calibration (Victorian R-06 denominator issue) is kept; the app also shows formal-weighted figures.
- Seat types come from the proposed density/region rule in the sheet's SEAT HELPER.

## Seat adjustments (added 6 Dec 2026)
- `data/nsw/NSW_SEAT_ADJUSTMENTS.csv` (built by `tools/nsw_build_adjustments.py`): 12 retirements and 28 first re-elections. First re-election means current members first elected in 2023 or at a 2024–25 by-election (Victorian convention: any first-term member). Ryde's first-term member is retiring, so only the retirement applies. Steve Whan (Monaro, returned 2023) is not counted.
- Applied with the unchanged Victorian `apply_seat_primary_adjustments`. Defaults are 1.0 pp each (Victorian PARAMS values), provisional for NSW and editable in the app.
- Source for first-elected years: Wikipedia, Members of the NSW Legislative Assembly 2023–2027 (`data/nsw/nsw_members_first_elected.csv`).
- **By-election seat changes (decision NSW-D5, 6 Dec 2026):** Kiama (2025, IND to ALP) and Pittwater (2024, LIB to IND) blend the by-election primaries into the 2023 baseline, with a discount for by-election effects (`apply_byelection_blend`).
  - Only parties that stood at both elections are blended. By-election shares are rescaled to those parties' combined 2023 share, so ALP and GRN (absent in Pittwater 2024) keep their 2023 shares. ON is not blended.
  - Weight = 0.5 is a provisional judgement, adjustable with a slider in the app. Kiama gives ALP and Pittwater gives IND at any weight ≥ 0.25; at 0 the old result returns (IND Kiama, LNP Pittwater).
  - Source: Wikipedia by-election pages (NSWEC check counts) in `data/nsw/nsw_byelection_primaries.csv`. Not yet verified against NSWEC directly, because the past VTR by-election pages return 403.

## Simulations (added 6 Dec 2026)
- `SRC/nsw_forecast.py`, and the "Forecast (simulations)" tab in the app. Each draw:
  - draws the statewide primaries and the ON alpha, retirement and first re-election effects;
  - builds seat primaries (with the by-election blend and adjustments) and adds regional (12 Parliament regions) and seat noise, rebalanced to the drawn totals;
  - tilts the 2023 ballot flows, including exhaustion, with shocks shared across seats;
  - counts all 93 seats plus a forced ALP–LNP 2PP.
- Reuses the unchanged Victorian `draw_targets`, `perturb_local_primaries` and `binomial_interval`.
- Settings are in `data/nsw/NSW_FORECAST_PARAMS.csv`, all provisional copies of Victorian values: statewide SDs from the v7 release defaults; region 0.75, seat 2.5, ON alpha 0.08, retirement/sophomore 0.3 from Victorian FORECAST PARAMS. The NSW flow tilt (0.10 log SD) uses the Victorian scale for transported evidence (PREF_FEDERAL_LOG_SD).
- Drawn targets get a 0.01 pp floor for any party with a positive central target, because a simplex draw of 0 for ON breaks the Victorian seat calibration.
- Outputs: seat ranges, P(majority) (47 seats), P(most seats), hung parliament, seat win probabilities and median ALP 2PP. No coalition/support arithmetic (Victorian R-07 is still open).
- Speed is about 0.1 s per draw on the Cowork VM (200 draws ≈ 20 s).

## Polls (added 6 Dec 2026)
- Polls are also in the NSW sheet tab **POLL DATABASE** (Victorian layout and checks, all rows Draft). Following the Victorian guide, IND+OTH is left blank where unreported.
- `data/nsw/NSW_POLLS.csv`: 35 NSW state voting-intention rows, May 2023 to Nov 2026. Sources are the Wikipedia opinion-polling page and Poll Bludger for the two November 2026 polls. Where IND+OTH was not reported, it is derived as 100 minus the reported parties (noted per row).
- `SRC/nsw_polls.py` ports the Victorian website method `weighted-primary-v2-inclusive`: 21-day half-life, sqrt(n), ON + IND/OTH as one remainder, ON only from polls that report it, no house effects.
  - Eligibility follows the Victorian federal rule (ALP/LNP/GRN reported, total 98–102, sample size known).
  - Model targets split IND/OTH by the poll-weighted IND share (decision 8 Dec, below).
- Aggregate at 6 Dec 2026, from 28 eligible polls with the two November polls carrying about 89% of the weight: ALP 30.0, LNP 23.4, GRN 13.7, ON 24.4, IND+OTH 8.6. Stable for half-lives of 7–90 days.
- The app has a "Starting primaries" choice: 2023 result (default) or the NSW poll aggregate as of a date.
- **Review before use:**
  - Polls are statewide formal-vote shares, while the model calibrates to the 93-seat mean (R-06).
  - The equal split puts IND at about 4.3% against 8.8% in 2023, and IND seats fall from 9 to 4 centrally. Statewide polls likely understate local independents.
  - ON at about 24% is far beyond the 2023 evidence (1.8%, 17 seats) for ON preference flows. The Victorian ON donor geography (D-013, ON_PRIMARY_DONOR_STRENGTH 0.35) is not ported, so ON growth comes proportionally from every party, including local independents.

## ON donor geography (added 7 Dec 2026, Victorian D-013)
- `project_primaries` now runs the unchanged Victorian `deplete_on_primary_source_matrix`, then `apply_on_primary_donor_geography`, before seat adjustments (the Victorian primary_pipeline order).
- Matrix `data/nsw/NSW_ON_SOURCE_MATRIX.csv`, copied from the Victorian PARAMS ON Vote source matrix. NSW seat types are mapped to Victorian classes: Inner Metro = Inner Ring, Metro Fringe = Peri-urban.
- Params `data/nsw/NSW_PRIMARY_PARAMS.csv`: donor strength 0.35; OTH depletion 0.75 between 10% and 30% ON (1/3 to ALP, 2/3 to LNP).
- Simulations draw donor strength with SD 0.05 (Victorian FORECAST PARAMS). The app has a donor strength control.
- Sheet tabs LOWER_PRIMARY_INPUTS and LOWER_ON_SOURCE_MATRIX hold these inputs; the app reads them (see Sheet inputs).
- Effect at the poll aggregate: ALP 50, LNP 29, ON 9, GRN 3, IND 2 (proportional gave ALP 52, ON 8). Independents barely move. Their collapse comes from the equal IND/OTH split (IND 4.3% vs 8.8% in 2023): holding IND at 6–7.4% gives 7 IND seats, and at 8.6% gives 11.

## Decisions 8 Dec 2026
- **NSW-D14:** ON seat geography uses the Senate-adjusted 2025 federal index (see Provisional input choices). Callum's rule: adopt model changes supported by at least two of Vic 2026, SA 2026 and federal 2025. The Senate adjustment is supported by two, needs no fitting, and has no tuned parameter.
  - Seat ON RMSE, House → Senate-based prior: Vic 2026 state 4.50 → 2.82; federal 2022→25 (unchanged bounds) 1.92 → 1.74 and (all divisions) 1.99 → 1.85. SA 2026 state goes the other way, 2.73 → 3.08; its 2025 House fields were uniform, with factors of only 0.79–1.09 (`reports/residual_study_2026-12-08/senate_validation.csv`).
- Poll IND/OTH remainder is split by the poll-weighted IND share from polls reporting both (about 53/47 at 8 Dec, giving IND 4.5%). Derived residuals (100 minus reported parties) are approved.
- The 2023 ballot flows are blended with priors because ON is inserted far above its 2023 level. `OnFinalPairPrior` blends the Victorian ON_SPECIAL_SCENARIO_PRIORS (`data/nsw/NSW_ON_FINAL_PAIR_PRIORS.csv`) into the non-exhausted split for ALP+ON and LNP+ON final contests, with weight 0.5 (provisional, `ON_FINAL_PAIR_PRIOR_WEIGHT`).
  - Exhaustion stays from the NSW ballots. The prior is keyed by parcel origin; Victoria keys by the excluded holder.
  - Effect at the poll aggregate is small (Goulburn to ON; ALP 49, ON 9), because 70–80% of LNP preferences exhaust in ALP v ON finals.
  - The ON-origin prior (ALP+LNP alive) is ALP 0.275 / LNP 0.725, from the AEC 2025 federal NSW TCP flow by party, pooled over all NSW TCP contests. It is close to the 2023 NSW ballot split (31/69), so it barely moves results.

## Candidate splits (added 8 Dec 2026)
- `run_count_split` handles categories with two or more candidates (LIB v NAT, several independents, competitive OTH candidates). Each candidate is excluded on its own.
  - An excluded candidate's parcels go a fixed share to same-category siblings: LNP 0.37, IND 0.21, OTH 0.178 (pooled 2023 ballots, `data/nsw/nsw2023_sibling_transfers.csv`). The rest follow the category's conditional flow.
  - Forced ALP–LNP / ALP–ON comparisons stay merged.
- 2023 backtest rule: split LNP/IND with 2+ candidates, and OTH when its top candidate had at least 10%.
  - With exact district evidence, the largest 2CP error falls from 9.9 to 1.5 pp and 92/93 final pairs are right.
  - Leave-one-out: 2CP MAE 1.16 → 1.09 pp, max 10.6 → 5.0 pp, final pairs 90 → 92.
- 2027 splits come from `data/nsw/NSW_CANDIDATE_SPLITS.csv` (sheet LOWER_CANDIDATE_SPLITS). The only entry is Port Stephens (Liberal and National both endorsed). It is disabled with placeholder 50/50 shares until a split is chosen.

## Sheet inputs (added 8 Dec 2026)
- The app reads its editable inputs from the NSW testing sheet, not the committed CSVs. `SRC/nsw_sheet_sync.py` reads the tabs in one batch request at app start and on **Refresh from Google Sheet**. It converts them to the repo CSV layout in a temporary overlay folder. Every loader goes through `nsw_path()`, which uses the overlay copy if there is one and the repo copy otherwise.

  | Sheet tab | Replaces |
  |---|---|
  | LOWER_PRIMARY_INPUTS (+ SEAT HELPER current party and retirements) | `NSW_PRIMARY_INPUTS.csv` (region, seat type, holder, PVIs, ON strength; 2023 results and formal votes stay from the repo) |
  | LOWER_SEAT_ADJUSTMENTS | `NSW_SEAT_ADJUSTMENTS.csv` (LIB/NAT read as LNP; rows with no flag and no effect dropped) |
  | POLL DATABASE | `NSW_POLLS.csv` (ONP read as ON; rows with status Exclude, Excluded, Rejected, Superseded, Duplicate or Withdrawn are left out; Draft rows are used) |
  | LOWER_ON_SOURCE_MATRIX | `NSW_ON_SOURCE_MATRIX.csv` and `NSW_PRIMARY_PARAMS.csv` (Parameter block) |
  | FORECAST PARAMS | `NSW_FORECAST_PARAMS.csv` |
  | LOWER_CANDIDATE_SPLITS | `NSW_CANDIDATE_SPLITS.csv` |
  | LOWER_ON_FINAL_PAIR_PRIORS | `NSW_ON_FINAL_PAIR_PRIORS.csv` |

- Fallback works tab by tab. A tab that is missing or fails validation keeps the committed CSV. Validation covers columns, numbers, all 93 districts, matrix rows and priors summing to 1, and required parameters. With no credentials or no connection, everything comes from the repo. The sidebar **Data source** panel shows the status of each tab.
- Credentials follow the Victorian convention: Streamlit secret `gcp_service_account`, or a local `credentials.json` (gitignored). The service account needs view access to the NSW sheet. The sheet ID can be overridden with secret or env `NSW_SHEET_ID`.
- The poll aggregate now derives a blank IND/OTH residual itself (100 minus the reported parties), so the sheet can leave it blank as the guide says.
- Historical evidence always comes from the repo: 2023 ballots and results, by-elections, members, sibling transfers and default targets.
- The CSVs in `data/nsw` are a fallback. Refresh them from the sheet before a release.

## Sheet poll aggregate (added 10 Dec 2026)
- The sheet tab **POLL AGGREGATE** recomputes the app's aggregate with formulas, in the federal sheet's layout. Working columns H:X are grouped. It matches `SRC/nsw_polls.py` (10 Dec: ALP 30.01, LNP 23.41, GRN 13.68, ON 24.35, IND 4.51, OTH 4.04, from 28 polls).
- It differs from the federal tab where the NSW method differs:
  - Draft rows count.
  - Fieldwork end, not the later of end and publication, decides availability.
  - It uses the raw sample, with no Roy Morgan weight and no overlap-group split.
  - ON is averaged only over polls that report it.
  - A blank IND+OTH is derived.
- POLL DATABASE now has the federal formatting.

## Decisions 10 Dec 2026
- The app's default starting primaries are the poll aggregate (NSW-OPEN-3 closed); the 2023 result stays as an option.
- `data/nsw/NSW_POLLS.csv` (the fallback when the sheet can't be read) was refreshed from the sheet's POLL DATABASE: 36 rows, with the sheet's poll IDs, and including the Newspoll and Resolve polls of early December. At 10 Dec: 30 eligible polls; ALP 30.8, LNP 23.2, GRN 12.0, ON 25.5, IND 5.9, OTH 2.6.
- Port Stephens LIB/NAT split adopted at Liberal 0.6 / Nationals 0.4 and enabled (sheet and repo). Reasons are in the CSV notes. The outcome doesn't depend on it at the 10 Dec aggregate (ALP v ON final for any split from 70/30 to 40/60).
- The sheet is shared (view) with the `vic-irv-sync` service account. The Streamlit secret is added by Callum.

## NSW-D21 (10 Dec 2026): settings from the 2019→2023 backtest
- Approved by Callum. Retirement penalty 2.0 pp, first re-election bonus 2.0 pp, by-election weight 0.75 (were 1.0 / 1.0 / 0.5). Set in `SRC/nsw_model.py` defaults; the app sliders follow them.
- Evidence: `tools/nsw_backtest_2019_2023.py` (forecast 2023 from Green's 2019 notionals with the actual 2023 statewide vote):
  - The retiring party ran about 3 pp below the projection.
  - First-term MPs ran about 4 pp above it.
  - The five 2019–23 by-elections fit best at weight 1.0.
- 2.0 is a deliberately partial move. Kiama and Pittwater rest on personal votes, so the by-election weight stops at 0.75.
- Conditional backtest: winners 83 → 85/93; 2CP MAE 4.37 → 4.18 pp.
- 10 Dec aggregate: ALP 49, LNP 24, ON 10, IND 7, GRN 3 (was ALP 50, LNP 23, ON 11, IND 6). 2023 targets: ALP 48, LNP 33, IND 9, GRN 3.
- The backtest's retirement and first-term lists were checked against Wikipedia's 2019–23 members list, the 2023 election page and the 2023 candidate list. Kiama (Ward left the Liberals) is now counted as an LNP retirement; the exclusions are documented in the script.
- The 2027 list (12 retirements as at 19 Nov; first-term MPs from 2023 and the 2024–25 by-elections) was checked against news on 10 Dec: no further retirements found.
- All POLL DATABASE rows were set to Include (Callum approved them, 10 Dec).

## 2019 ballots (added 10 Dec 2026)
- `data/nsw/nsw2019_ballot_origin_sequences.csv` holds 2019 ballots from the NSWEC SG1901 ballot files, on the 2015 boundaries.
  - It is built the same way as the 2023 file.
  - First preferences match the official count in all 93 districts (4,551,886 formal).
- **Backtest with pooled 2019 flows (fully out-of-sample):** 85/93 winners and 2CP MAE 4.24 pp, against 4.18 with 2023 leave-one-out flows.
- **Counting the actual 2023 primaries with 2019 flows:** 92/93 winners and 2CP MAE 1.06 pp, the same as 1.09 with 2023 leave-one-out flows.
  - Exhaustion is 2.0 pp too high on average: exhaustion fell between 2019 and 2023.
- Preference flows carry across elections; exhaustion drifts by about 2 pp.

## Not done yet
Candidate fields, 2027 nominations, upper house.

Tests: `PYTHONHASHSEED=0 python -B -m unittest discover -s TestsNSW`

## Reproducible central counts (11 December 2026)
Iterate over party sets in PARTIES order, followed by EXH for exhausted ballots.
This includes the active donor list in legacy_primary_model, the NSW prior, evidence
and conditional flows, and the browser lookup of the trimmed transfer tables.
Hash order previously changed the last bits of floating-point sums. No parameters,
preferences or modelling assumptions changed. The original 10,000 draws remain frozen.
Run python3 -B -m unittest TestsNSW.test_nsw_determinism with NSW_SHEET_OVERLAY_DIR
pointing at the release inputs to compare the December defaults and 20 scenarios under
three Python hash seeds. Cross-platform library equality is a separate browser check.
The calculator adapter uses math.fsum for the same formal-vote weighted averages
on native and WebAssembly builds, avoiding platform-dependent BLAS reduction order.
The compiled browser path uses tools/nsw_browser_columns.py for the small subset of
column operations used by the count. Its NumPy matrices retain native column-major
layout. Only the browser omits unused adjustment diagnostics. The bundle gate compares
29 complete outputs exactly, with 1e-12 used only for comparison to frozen release data.
