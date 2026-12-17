# Data versions

One row per disaggregated data version. Every run also writes a detailed record (steps, scenarios, years, git commit) to `s3://{bucket}/{DISAG_ID}/run_manifest.json`.

| Release | DISAG_ID | VERSION_ID (multipliers) | Scout run | Scout branch | Scout JSON folder | Athena database | Bucket | Publish folder | Notes |
|---|---|---|---|---|---|---|---|---|---|
| v1.1 | 20260227 | 20260227 | 2026-02-27 | | `scout/scout_json_datalake_v1_1` | rerun2 | yujie-bucket | v4 | AEO 2025 baseline; years 2026, 2030, 2040, 2050. v4 also has the disaggregation multipliers (`v4/multipliers/`) |
| intermediate | 20260729 | 20260722 | 2026-07-29 | | Drive:Building Sector Scenarios/FY26/Model_Runs/072926 | rerun2 | yujie-bucket | v5 | AEO 2025 baseline; years 2026, 2030, 2040, 2050 |
| v2 | 20261123 | 20260722 | 2026-11-16 | `bss-develop-26` | `scout/scout_json_111626`, from Drive:Building Sector Scenarios/FY26/Model_Runs/111626 | new_scenario | yujie-bucket | v6 | AEO 2026 baseline; recalibrated with `aeo_cal`. First run 2026-11-25 (measure map from `14b3497`). Multipliers rebuilt 2026-12-09 under the same VERSION_ID; residential county results rerun from 2026-12-10 with the measure map from `ecc1dcd`. Superseded by v2.1 |
| v2.1 | 20261216 | 20260722 | 2026-12-16 | `bss-develop-26` | `scout/scout_json_121626`, from Drive:Building Sector Scenarios/FY26/Model_Runs/121626 | new_scenario | yujie-bucket | v7 | AEO 2026 baseline. Rerun of v2 with corrected Scout results from the author. Compared with v2 (uncalibrated annual totals): baseline/`aeo` +0.02%; other scenarios +0.2% to +1.2% by 2050, mostly residential "Other" (electric +3.5%, gas +7.5% in 2050, all scenarios except `aeo`); `agg_neutral` commercial gas heating +14% in 2050; WV commercial Distillate/Other 2.35x in all scenarios and years, baseline included. All expected. Not recalibrated: uses the v2 calibration multipliers (author confirmed `aeo_cal` is unchanged). Same disaggregation multipliers as v2; measure map from `ecc1dcd`. Same DC gap as v2: the three "HP Pt. FS (Other Fossil Heat, No Cool)" res measures have no DC multipliers in `res_hvac_ann_77`, so their DC energy is dropped (largest gap 0.29 GWh, 1.6% of DC res Distillate/Other) |

Publish folders are top-level folders in the `bss-workflow` bucket, set by `Config.PUBLISH_VERSION`. Folders not in the table above:

- `v1/` (written 2025-09-30): earlier scenarios (baseline, breakthrough, high, ineff, mid, stated).
- `v2/` (2025-10-14 to 2025-11-01): BSS paper (v1) scenarios: aeo, ref, brk, accel, fossil, state, dual_switch, high_switch, min_switch.
- `v3/` (2026-02-24 to 2026-02-27): same scenarios as v1.1. Not the official v1.1 release, which is `v4/`.
