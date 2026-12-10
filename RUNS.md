# Data versions

One row per disaggregated data version. Every run also writes a detailed record (steps, scenarios, years, git commit) to `s3://{bucket}/{DISAG_ID}/run_manifest.json`.

| Release | DISAG_ID | VERSION_ID (multipliers) | Scout run | Scout branch | Scout JSON folder | Athena database | Bucket | Publish folder | Notes |
|---|---|---|---|---|---|---|---|---|---|
| v1.1 | 20260227 | 20260227 | 2026-02-27 | | `scout/scout_json_datalake_v1_1` | rerun2 | yujie-bucket | | AEO 2025 baseline; years 2026, 2030, 2040, 2050 |
| intermediate | 20260729 | 20260722 | 2026-07-29 | | Drive:Building Sector Scenarios/FY26/Model_Runs/072926 | rerun2 | yujie-bucket | | AEO 2025 baseline; years 2026, 2030, 2040, 2050 |
| v2 | 20261123 | 20260722 | 2026-11-16 | `bss-develop-26` | `scout/scout_json_111626`, from Drive:Building Sector Scenarios/FY26/Model_Runs/111626 | new_scenario | yujie-bucket | v6 | AEO 2026 baseline; recalibrated with `aeo_cal`. First run 2026-11-25 (measure map from `14b3497`). Multipliers rebuilt 2026-12-09 under the same VERSION_ID; residential county results rerun from 2026-12-10 with the measure map from `ecc1dcd` |
