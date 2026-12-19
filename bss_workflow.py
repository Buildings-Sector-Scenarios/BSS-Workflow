# bss_workflow.py (refactored)

import os
import sys
import time
import json
import math
import boto3
import pandas as pd
from io import StringIO
from os import getcwd
from argparse import ArgumentParser
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait

# Optional R support (platform-specific setup)
import platform
import sys
from contextlib import redirect_stderr

# Try to import rpy2, but fail gracefully if R is not available
# First, try to set R_HOME if using conda environment
robjects = None
if "CONDA_PREFIX" in os.environ:
    conda_env = os.environ["CONDA_PREFIX"]
    potential_r = os.path.join(conda_env, "lib", "R")
    if os.path.exists(potential_r):
        os.environ["R_HOME"] = potential_r

try:
    # Suppress stderr to hide rpy2 initialization errors
    with redirect_stderr(open(os.devnull, 'w')):
        import rpy2.robjects as robjects
except Exception:
    # Silently fail - R support is optional
    robjects = None

pd.set_option("display.max_columns", None)

# ----------------------------
# Configuration
# ----------------------------

def _load_dotenv(path: str = ".env"):
    """Load KEY=VALUE lines from a local, git-ignored .env file into os.environ.

    Variables that are already set in the environment take precedence, so
    `export BSS_BUCKET=...` or `conda env config vars set BSS_BUCKET=...` override .env.
    """
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            os.environ.setdefault(key, val.strip().strip('"').strip("'"))


_load_dotenv()


class Config:
    # input/output file locations are set at the end of this class

    # data version identifiers
    SCOUT_RUN_DATE = "2026-12-17"       # identifier for the Scout result vintage
    VERSION_ID = "20260722"
    DISAG_ID = "20261216"               # identifier for disaggregated energy data (v2: 20261123, v1.1: 20260729)
    WEATHER = "amy"

    # Max number of Athena queries to run concurrently (bounded by the account's
    # concurrent-DML-query quota; keep well under it to leave headroom for other jobs)
    # use 3 or 2 for gen_mults, to prevent throttling errors when creating tables in parallel
    # use 15 for gen_county, combine_county to speed up the queries
    ATHENA_MAX_WORKERS = 3

    # S3 locations -- set per person who runs the workflow, via environment variables or a
    # git-ignored .env file (copy .env.example to .env). The defaults below are only fallbacks.
    # Which database/bucket each data version was built in is recorded in
    # s3://{BUCKET_NAME}/{DISAG_ID}/run_manifest.json (see write_run_manifest) and RUNS.md.
    DATABASE_NAME = os.environ.get("BSS_DATABASE", "euss_oedi")         # Athena database in which all tables are located
    BUCKET_NAME = os.environ.get("BSS_BUCKET", "margaretbucket")        # bucket where intermediate and long results will be stored
    EXTERNAL_S3_DIR = "datasets"        # folder in BUCKET_NAME where the files in MAP_EU_DIR, MAP_MEAS_DIR, CALIB_MULT_PATH will be uploaded
    DEST_BUCKET = os.environ.get("BSS_DEST_BUCKET", "bss-workflow")     # bucket where publication ready results (e.g. wide tables) will be stored
    PUBLISH_VERSION = "v7"              # top-level folder in DEST_BUCKET for this data release; bump for a new shared release (see RUNS.md)

    # names of tables that contain disaggregation multipliers
    MULTIPLIERS_TABLES = [
        f"com_annual_disaggregation_multipliers_{WEATHER}",   # mult_com_annual
        f"res_annual_disaggregation_multipliers_{WEATHER}",   # mult_res_annual
        f"com_hourly_disaggregation_multipliers_{WEATHER}",   # mult_com_hourly
        f"res_hourly_disaggregation_multipliers_{WEATHER}",   # mult_res_hourly
    ]

    # names of tables that contain BuildStock data - required to calculate disaggregation multipliers
    MULTIPLIERS_SUFFIX = "disaggregation_multipliers_" + WEATHER

    BLDSTOCK_TABLES = [
        "comstock_2025.1_parquet",                  # meta_com Commercial metadata
        "comstock_2025.1_by_state",                 # ts_com Commercial hourly data
        "comstock_2025.1_upgrade_0",                # gap_com Gap model
        "resstock_amy2018_release_2024.2_metadata", # meta_res Residential metadata
        "resstock_amy2018_release_2024.2_by_state"  # ts_res Residential hourly data
    ]

    # Scenarios to process
    # TURNOVERS = ["breakthrough", "ineff", "mid", "high", "stated"]
    # TURNOVERS = ['brk','aeo25_20to50_bytech_indiv','aeo25_20to50_bytech_gap_indiv']
    # this is used in bss paper (v1, Scout batch/bss-v1)
    # TURNOVERS = ["aeo", "ref", "brk", "accel", "fossil", "state","dual_switch", "high_switch", "min_switch"]
    # v2 (Scout batch/bss-v2, run 2026-11-16); aeo_cal is used only for calibration (see opts.calibrate)
    TURNOVERS = ["aeo", "ref", "fossil", "first_cost", "agg", "agg_elec", "agg_elec_dual", "agg_elec_hdc", "agg_neutral"]
    ALL_TURNOVERS = TURNOVERS   # full list; stays complete when --turnovers narrows TURNOVERS for one run
    CALIB_TURNOVER = "aeo_cal"  # Scout run with historical years (2020-2024) for calibration
    # TURNOVERS = ["aeo_010926"]
    # TURNOVERS = ['brk_010926']
    # TURNOVERS = ['brk_010926','aeo_010926']

    # Every scenario carries its own copy of the baseline. Published baseline results and R graphs
    # use the copy in BASELINE_TURNOVER, so to save time only the scenarios in
    # HOURLY_BASELINE_TURNOVERS get hourly baseline rows (annual tables keep all of them).
    # Set HOURLY_BASELINE_TURNOVERS = None to keep hourly baseline rows for every scenario.
    BASELINE_TURNOVER = "aeo"
    HOURLY_BASELINE_TURNOVERS = [BASELINE_TURNOVER, CALIB_TURNOVER]

    # scenarios that do NOT have envelope measures
    # NOTE: compared against f"{turnover}.json" in _gen_scoutdata_for_turnover, so bare
    # names here never match and every scenario takes the envelope path (which also
    # handles scenarios without packages)
    no_env_meas = [
        "aeo",
        "aeo_cal",
        "test",
        "aeo25_20to50_byeu_indiv",
        "aeo25_20to50_bytech_gap_indiv",
        "aeo25_20to50_bytech_indiv",
        "min_switch",
        "dual_switch",
        "aeo_010926"
    ]

    # years in Scout results to process
    # YEARS = ['2026','2030','2035','2040','2045','2050']
    YEARS = ['2026','2030','2040','2050']
    # YEARS = ['2026']
    # YEARS = ['2022']
    # YEARS = ['2050']
    # YEARS = ['2020','2021','2022','2023','2024']
    # YEARS = ['2023','2024']
    # YEARS = ['2026','2030','2040']
    
    BASE_YEAR = '2026'      # baseline year for calculating % differences

    # states in Scout results to process
    US_STATES = [
        'AL', 'AR', 'AZ', 'CA', 'CO', 'CT', 'DC', 'DE', 'FL', 'GA',
        'IA', 'ID', 'IL', 'IN', 'KS', 'KY', 'LA', 'MA', 'MD', 'ME',
        'MI', 'MN', 'MO', 'MS', 'MT', 'NC', 'ND', 'NE', 'NH', 'NJ', 
        'NM', 'NV', 'NY', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC', 'SD',
        'TN', 'TX', 'UT', 'VA', 'VT', 'WA', 'WI', 'WV', 'WY',
    ]
    # US_STATES = ['WY']
    # US_STATES = ['OR']


    # input file locations -- change only if you rearranged folders and files compared to the repo
    JSON_PATH = "json/input.json"
    SQL_DIR = "sql"                     # folder that contains the SQL files
    MAP_EU_DIR = "map_eu"               # folder that contains the mapping files to define the disaggregation multipliers
    MAP_MEAS_DIR = "map_meas"           # folder that contains the measure map, envelope map, and calibration multipliers
    ENVELOPE_MAP_PATH = os.path.join(MAP_MEAS_DIR, "envelope_map.tsv")
    MEAS_MAP_PATH = os.path.join(MAP_MEAS_DIR, "measure_map.tsv")
    CALIB_MULT_PATH = os.path.join(MAP_MEAS_DIR, "calibration_multipliers.tsv")
    EIA_GROSS_PATH = "map_meas/eia_gross_consumption_by_state_sector_year_month.csv"    # file with monthly EIA electricity and gas consumption
    SCOUT_OUT_TSV = "scout/scout_tsv"         # location where transformed Scout files will be saved as TSV
    SCOUT_IN_JSON = "scout/scout_json_121726"     # location of raw JSON files from Scout (v2.1 first run: scout/scout_json_121626, v2: scout/scout_json_111626, v1.1: scout/scout_json)
    OUTPUT_DIR = "agg_results"                # local folder for aggregated results

    # Measures whose gap-model portion (see GAP SPLIT in _calc_annual_common) should be
    # kept out of the shared "Gap" bucket and routed to their own measure_map.tsv entry
    # instead, so they can be assigned a load shape different from the generic
    # com_gap_ts_1 shape used by every other measure's gap portion.
    GAP_MEAS_OVERRIDE = {
        "(C) Ref. Case Data Centers": "Gap - Data Centers",
    }


# ----------------------------
# Utilities
# ----------------------------

def get_end_uses(sectorid: str):
    if sectorid == "res":
        return ['Computers and Electronics', 'Cooking', 'Cooling (Equip.)', 'Heating (Equip.)',
                'Lighting', 'Other', 'Refrigeration', 'Water Heating'
                ]
    return ['Computers and Electronics', 'Cooking', 'Cooling (Equip.)', 'Heating (Equip.)',
            'Lighting', 'Other', 'Refrigeration', 'Ventilation', 'Water Heating'
            ]


def get_boto3_clients():
    session = boto3.Session()
    return session.client("s3"), session.client("athena")


def start_athena_query(athena_client, query: str, output_location: str, database: str):
    return athena_client.start_query_execution(
        QueryString=query,
        QueryExecutionContext={"Database": database},
        ResultConfiguration={"OutputLocation": output_location},
    )["QueryExecutionId"]


def wait_for_query_completion(athena_client, query_execution_id: str):
    while True:
        resp = athena_client.get_query_execution(QueryExecutionId=query_execution_id)
        status = resp["QueryExecution"]["Status"]["State"]
        if status == "SUCCEEDED":
            print("Query succeeded.")
            return resp
        if status in ["FAILED", "CANCELLED"]:
            reason = resp["QueryExecution"]["Status"].get("StateChangeReason", "Unknown")
            raise RuntimeError(f"Athena query {status.lower()}: {reason}")
        time.sleep(2)


def fetch_athena_results_csv_to_df(s3_client, results_s3_uri: str) -> pd.DataFrame:
    """
    Download CSV from s3://bucket/prefix/key into a DataFrame via boto3.
    """
    if not results_s3_uri.startswith("s3://"):
        raise ValueError(f"Unexpected results location: {results_s3_uri}")

    _, rest = results_s3_uri.split("s3://", 1)
    bucket, key = rest.split("/", 1)

    obj = s3_client.get_object(Bucket=bucket, Key=key)
    body = obj["Body"].read().decode("utf-8")
    return pd.read_csv(StringIO(body))


def execute_athena_query(athena_client, query: str, cfg: Config, *, is_create: bool, wait=True):
    """
    Generic runner. If wait=True, returns (results_s3_uri, df_or_None).
    If is_create=True, df_or_None is None.

    Retries up to 4 times on HIVE_S3_THROTTLING with exponential backoff, but only for
    is_create=True (DDL like CREATE TABLE) -- those are safe to retry blindly. INSERT
    queries (is_create=False) are NOT retried: a throttled INSERT can leave partial
    output files in S3 (these are plain Hive/Parquet external tables, not transactional,
    so a failed INSERT doesn't roll back), and blindly resubmitting the same INSERT on
    top of a surviving partial write silently duplicates rows -- multiplier sums come
    out as exact integer multiples (2x, 3x) of 1 instead of missing/NaN, so it doesn't
    even fail loud. Fail fast instead and re-run --gen_mults --force, which drops+clears
    all tables before rebuilding.
    """
    output_location = f"s3://{cfg.BUCKET_NAME}/configs/"
    max_retries = 4 if is_create else 0
    backoff = 30  # seconds; doubles each attempt

    for attempt in range(max_retries + 1):
        qid = start_athena_query(athena_client, query, output_location, cfg.DATABASE_NAME)

        if not wait:
            return qid, None

        try:
            qexec = wait_for_query_completion(athena_client, qid)
            result_loc = qexec["QueryExecution"]["ResultConfiguration"]["OutputLocation"]
            print(f"Results at: {result_loc}")
            return result_loc, (None if is_create else result_loc)
        except RuntimeError as exc:
            if "HIVE_S3_THROTTLING" in str(exc) and attempt < max_retries:
                wait_time = backoff * (2 ** attempt)
                print(f"S3 throttling on attempt {attempt + 1}/{max_retries + 1}, retrying in {wait_time}s …")
                time.sleep(wait_time)
            else:
                raise


def run_queries_concurrently(athena_client, cfg: Config, queries, *, is_create: bool, max_workers: int = None):
    """
    Run a batch of independent Athena queries concurrently (each query must write to
    its own table/partition/state so there's no cross-query dependency).

    `queries` is a list of (label, sql) tuples, where `label` is only used for logging.
    All queries are submitted before any results are collected, so one failure doesn't
    stop the others; if any query failed, raises after every query has finished.
    """
    if not queries:
        return
    max_workers = max_workers or cfg.ATHENA_MAX_WORKERS
    errors = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_label = {
            pool.submit(execute_athena_query, athena_client, sql, cfg, is_create=is_create, wait=True): label
            for label, sql in queries
        }
        for future in as_completed(future_to_label):
            label = future_to_label[future]
            try:
                future.result()
                print(f"DONE {label}")
            except Exception as exc:
                print(f"FAILED {label}: {exc}")
                errors.append((label, exc))
    if errors:
        raise RuntimeError(
            f"{len(errors)} of {len(queries)} queries failed:\n"
            + "\n".join(f"  {label}: {exc}" for label, exc in errors)
        )


def run_jobs_concurrently(cfg: Config, jobs, *, max_workers: int = None):
    """
    Run independent jobs concurrently, such as SELECT queries whose results are downloaded.

    `jobs` is a list of (label, fn) tuples, where fn takes no arguments. Returns a dict of
    label -> fn's return value. Every job runs even if another fails; if any failed, raises
    after all of them have finished.
    """
    if not jobs:
        return {}
    max_workers = max_workers or cfg.ATHENA_MAX_WORKERS
    results, errors = {}, []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_label = {pool.submit(fn): label for label, fn in jobs}
        for future in as_completed(future_to_label):
            label = future_to_label[future]
            try:
                results[label] = future.result()
                print(f"DONE {label}")
            except Exception as exc:
                print(f"FAILED {label}: {exc}")
                errors.append((label, exc))
    if errors:
        raise RuntimeError(
            f"{len(errors)} of {len(jobs)} jobs failed:\n"
            + "\n".join(f"  {label}: {exc}" for label, exc in errors)
        )
    return results


def execute_athena_query_to_df(s3_client, athena_client, query: str, cfg: Config) -> pd.DataFrame:
    """
    Execute a SELECT and return a DataFrame.
    """
    output_location = f"s3://{cfg.BUCKET_NAME}/diagnosis_csv/"
    qid = start_athena_query(athena_client, query, output_location, cfg.DATABASE_NAME)
    qexec = wait_for_query_completion(athena_client, qid)
    results_uri = qexec["QueryExecution"]["ResultConfiguration"]["OutputLocation"]
    return fetch_athena_results_csv_to_df(s3_client, results_uri)

def execute_athena_query_to_df2(s3_client, athena_client, query: str, table_name, cfg: Config) -> pd.DataFrame:
    """
    Execute a SELECT and return a DataFrame.
    """

    s3_bucket_target = "bss-workflow"
    s3_folder = f"{cfg.PUBLISH_VERSION}/annual/"
    s3_output_prefix = "athena_results/"
    output_location = f"s3://{cfg.BUCKET_NAME}/{s3_output_prefix}/"
    qid = start_athena_query(athena_client, query, output_location, cfg.DATABASE_NAME)
    qexec = wait_for_query_completion(athena_client, qid)
    results_uri = qexec["QueryExecution"]["ResultConfiguration"]["OutputLocation"]
    df = fetch_athena_results_csv_to_df(s3_client, results_uri)

    local_parquet_file = f"{table_name}.parquet"
    df.to_csv(f"{table_name}.csv", index=False)
    df.to_parquet(local_parquet_file, engine="pyarrow")
    print(f"Results saved as {local_parquet_file}")
    
    s3_client.upload_file(local_parquet_file, s3_bucket_target, f"{s3_folder}{local_parquet_file}")
    print(f"{local_parquet_file} is uploaded to {s3_bucket_target}/{s3_folder}")   


def drop_athena_table_if_exists(athena, t, cfg):
    """
    Drop an Athena table if it exists.
    
    Parameters:
    - athena: Boto3 Athena client
    - t: Table name to drop
    - cfg: Config object containing DATABASE_NAME
    """
    query = f"DROP TABLE IF EXISTS {t};"
    print(f"Dropping table if exists: {t}")
    execute_athena_query(athena, query, cfg, is_create=True, wait=True)


def upload_file_to_s3(s3_client, local_path: str, bucket: str, s3_path: str):
    s3_client.upload_file(local_path, bucket, s3_path)
    print(f"UPLOADED {os.path.basename(local_path)} to s3://{bucket}/{s3_path}")


def list_all_objects(s3_client, bucket: str, prefix: str):
    paginator = s3_client.get_paginator("list_objects_v2")
    items = []
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        items.extend(page.get("Contents", []))
    return items


def infer_column_types(df: pd.DataFrame):
    dtypes_map = {
        "object": "string",
        "int64": "int",
        "int32": "int",
        "float64": "double",
        "float32": "double",
        "bool": "boolean",
        "datetime64[ns]": "timestamp",
    }
    cols = []
    for col in df.columns:
        dtype = str(df[col].dtype)
        athena_type = "string" if col == "upgrade" else dtypes_map.get(dtype, "string")
        cols.append(f"`{col}` {athena_type}")
    return ",\n    ".join(cols)


def sql_create_table(df: pd.DataFrame, table_name: str, file_format: str, cfg: Config):
    file_format = file_format.lower()
    if file_format not in ("csv", "tsv"):
        raise ValueError("Unsupported file format. Use 'csv' or 'tsv'.")
    delimiter = "," if file_format == "csv" else "\t"
    schema = infer_column_types(df)
    return f"""
    CREATE EXTERNAL TABLE IF NOT EXISTS {table_name} (
        {schema}
    )
    ROW FORMAT DELIMITED
    FIELDS TERMINATED BY '{delimiter}'
    LOCATION 's3://{cfg.BUCKET_NAME}/{cfg.EXTERNAL_S3_DIR}/{table_name}/'
    TBLPROPERTIES ('skip.header.line.count'='1');
    """.strip()


def read_sql_file(rel_path: str, cfg: Config):
    abs_path = os.path.join(cfg.SQL_DIR, rel_path) if not os.path.isabs(rel_path) else rel_path
    with open(abs_path, "r", encoding="utf-8") as f:
        return f.read()


def file_to_df(file_path: str) -> pd.DataFrame:
    if file_path.endswith(".tsv"):
        return pd.read_csv(file_path, sep="\t")
    if file_path.endswith(".csv"):
        return pd.read_csv(file_path)
    raise ValueError("Please provide a .tsv or .csv file.")


def reshape_json(data, path=None):
    if path is None:
        path = []
    rows = []
    if isinstance(data, dict):
        for key, value in data.items():
            rows.extend(reshape_json(value, path + [key]))
    else:
        rows.append(path + [data])
    return rows


# ----------------------------
# Scout Generation # CORRECT
# ----------------------------


def add_sector(row: pd.Series):
    meas = row.get("meas")
    if pd.isna(meas):
        return None
    sec = str(meas).split(" ")[0]
    if "(C)" in sec or "Gap" in sec:
        return "com"
    if "(R)" in sec:
        return "res"
    return None

def compute_no_package_energy(wide_df: pd.DataFrame) -> pd.DataFrame:
    """
    From efficient_* columns (MMBtu), compute annual kWh columns.
    """
    if "efficient_measure_env_mmbtu" not in wide_df.columns:
        df = wide_df.copy()
    else:
        df = wide_df[wide_df["efficient_measure_env_mmbtu"].isna()].copy()

    df["original_ann"] = (df["efficient_mmbtu"] - df["efficient_measure_mmbtu"]) / 3412 * 1e6
    df["measure_ann"] = df["efficient_measure_mmbtu"] / 3412 * 1e6
    return df


def compute_with_package_energy(wide_df: pd.DataFrame, include_bldg_type: bool, envelope_map: pd.DataFrame) -> pd.DataFrame:
    """
    For envelope packages; requires efficient_measure_env_mmbtu column.
    """
    if "efficient_measure_env_mmbtu" not in wide_df.columns:
        return pd.DataFrame(columns=wide_df.columns)

    df = wide_df[~pd.isna(wide_df["efficient_measure_env_mmbtu"])].copy()
    df = df.merge(envelope_map, on="meas", how="left")

    def calc_measure(row):
        comp = row.get("component")
        if comp == "equipment":
            return (row["efficient_measure_mmbtu"] - row["efficient_measure_env_mmbtu"]) / 3412 * 1e6
        if comp == "equipment + env":
            return row["efficient_measure_env_mmbtu"] / 3412 * 1e6
        return None

    def calc_original(row):
        comp = row.get("component")
        if comp == "equipment":
            return (row["efficient_mmbtu"] - row["efficient_measure_mmbtu"]) / 3412 * 1e6
        if comp == "equipment + env":
            return 0
        return None

    df["measure_ann"] = df.apply(calc_measure, axis=1)
    df["original_ann"] = df.apply(calc_original, axis=1)

    keep_cols = ["meas_separated", "reg", "end_use", "fuel", "year",
                 "efficient_mmbtu", "efficient_measure_mmbtu",
                 "efficient_measure_env_mmbtu", "original_ann", "measure_ann"]
    if include_bldg_type and "bldg_type" in df.columns:
        keep_cols.insert(2, "bldg_type")
    keep_cols = [c for c in keep_cols if c in df.columns]
    return df[keep_cols].rename(columns={"meas_separated": "meas"})


def _scout_json_to_df(filename: str, include_env: bool, cfg: Config) -> pd.DataFrame:
    new_columns = [
        "meas", "adoption_scn", "metric", "reg",
        "bldg_type", "end_use", "fuel", "year", "value"
    ]
    with open(filename, "r") as f:
        json_df = json.load(f)
    meas_keys = list(json_df.keys())[:-1]

    all_df = pd.DataFrame()
    weights_df_all = pd.DataFrame() 

    for mea in meas_keys:
        json_data = json_df[mea]["Markets and Savings (by Category)"]
        data_from_json = reshape_json(json_data)
        df_from_json = pd.DataFrame(data_from_json)
        df_from_json["meas"] = mea
        all_df = df_from_json if all_df.empty else pd.concat([all_df, df_from_json], ignore_index=True)
        cols = ["meas"] + [c for c in all_df.columns if c != "meas"]
        all_df = all_df[cols]

        # ---- ComStock Electric Gap Weights ----
        if "ComStock Electric Gap Weights" in json_df[mea]:
            w_data = reshape_json(json_df[mea]["ComStock Electric Gap Weights"])
            wdf = pd.DataFrame(w_data)
            wdf["meas"] = mea
            wdf = wdf[["meas",0,1,2]]
            wdf.columns = ["meas", "bldg_type", "year", "gap_weight"]
            weights_df_all = wdf if weights_df_all.empty else pd.concat([weights_df_all, wdf], ignore_index=True)

    # Name Markets & Savings columns and keep only energy-use metrics there
    all_df.columns = new_columns

    metrics = [
        "Efficient Energy Use (MMBtu)",
        "Efficient Energy Use, Measure (MMBtu)",
        "Baseline Energy Use (MMBtu)"
    ]
    if include_env:
        metrics.append("Efficient Energy Use, Measure-Envelope (MMBtu)")
        
    all_df = all_df[all_df["metric"].isin(metrics)].copy()

    # Fix measures without a fuel key
    to_shift = all_df[pd.isna(all_df["value"])].copy()
    if not to_shift.empty:
        to_shift.loc[:, "value"] = pd.to_numeric(to_shift["year"], errors="coerce")
        to_shift.loc[:, "year"] = to_shift["fuel"]
        to_shift.loc[:, "fuel"] = "Electric"
        df = pd.concat([all_df[pd.notna(all_df["value"])], to_shift])
    else:
        df = all_df

    out_path = os.path.join(f"{cfg.SCOUT_OUT_TSV}",
        f"scout_annual_state_{os.path.basename(filename).split('/')[0]}_df.tsv")
    os.makedirs(cfg.SCOUT_OUT_TSV, exist_ok=True)
    df.to_csv(out_path, sep="\t", index=False)

    out_weight_path = os.path.join(f"{cfg.SCOUT_OUT_TSV}",
        f"scout_annual_state_{os.path.basename(filename).split('/')[0]}_weights_df.tsv")
    weights_df_all.to_csv(out_weight_path, sep="\t", index=False)

    return df, weights_df_all



def scout_to_df(filename: str, cfg: Config) -> pd.DataFrame:
    return _scout_json_to_df(filename, include_env=True, cfg=cfg)


def scout_to_df_noenv(filename: str, cfg: Config) -> pd.DataFrame:
    return _scout_json_to_df(filename, include_env=False, cfg=cfg)


def _calc_annual_common(df: pd.DataFrame, gap_weights: pd.DataFrame, include_baseline: bool, turnover: str, include_bldg_type: bool, cfg: Config, include_env: bool): 
    envelope_map = file_to_df(cfg.ENVELOPE_MAP_PATH)

    grouping_cols = ["meas", "metric", "reg", "end_use", "fuel", "year"]
    pivot_index = ["meas", "reg", "end_use", "fuel", "year"]


    if include_bldg_type:
        if "bldg_type" in df.columns:
            grouping_cols.insert(3, "bldg_type")
            pivot_index.insert(2, "bldg_type")

    efficient_metrics = [
        "Efficient Energy Use (MMBtu)",
        "Efficient Energy Use, Measure (MMBtu)",
    ]
    if include_env:
        efficient_metrics.append("Efficient Energy Use, Measure-Envelope (MMBtu)")

    df = df.copy()

    efficient = df[df["metric"].isin(efficient_metrics)].copy()
    grouped = efficient.groupby(grouping_cols, dropna=False)["value"].sum().reset_index()
    wide = grouped.pivot(index=pivot_index, columns="metric", values="value").reset_index()

    rename_map = {
        "Efficient Energy Use (MMBtu)": "efficient_mmbtu",
        "Efficient Energy Use, Measure (MMBtu)": "efficient_measure_mmbtu",
        "Efficient Energy Use, Measure-Envelope (MMBtu)": "efficient_measure_env_mmbtu",
    }
    wide = wide.rename(columns={k: v for k, v in rename_map.items() if k in wide.columns})

    keep_cols = pivot_index + ["original_ann", "measure_ann"]

    # No-package
    no_pkg = compute_no_package_energy(wide)
    no_pkg = no_pkg[keep_cols] if set(keep_cols).issubset(no_pkg.columns) else no_pkg

    # With env-package (optional)
    frames = [no_pkg]
    if include_env:
        with_pkg = compute_with_package_energy(wide, include_bldg_type, envelope_map)
        with_pkg = with_pkg[keep_cols] if set(keep_cols).issubset(with_pkg.columns) else with_pkg
        frames.append(with_pkg)

    dflong = pd.concat(frames, ignore_index=True).melt(
        id_vars=pivot_index,
        value_vars=["original_ann", "measure_ann"],
        var_name="tech_stage",
        value_name="state_ann_kwh",
    )
    dflong["turnover"] = turnover

    # Optional baseline
    if include_baseline:
        base = df[df["metric"] == "Baseline Energy Use (MMBtu)"].copy()
        grouped_base = base.groupby(grouping_cols, dropna=False)["value"].sum().reset_index()
        grouped_base["state_ann_kwh"] = grouped_base["value"] / 3412 * 1e6
        grouped_base["tech_stage"] = "original_ann"
        grouped_base["turnover"] = "baseline"

        if include_env:
            # Align with 'equipment' split only
            grouped_base = grouped_base.merge(
                envelope_map[envelope_map["component"] == "equipment"],
                on="meas",
                how="left",
            )
            grouped_base["meas"] = grouped_base.apply(
                lambda r: r["meas_separated"] if pd.notnull(r.get("meas_separated")) and isinstance(r.get("meas_separated"), str) else r["meas"],
                axis=1,
            )

        final_cols = pivot_index + ["tech_stage", "state_ann_kwh", "turnover"]
        final_cols = [c for c in final_cols if c in grouped_base.columns]
        dflong = pd.concat([dflong, grouped_base[final_cols]], ignore_index=True)

    dflong["sector"] = dflong.apply(add_sector, axis=1)
    dflong["scout_run"] = cfg.SCOUT_RUN_DATE

    dflong_before_split = dflong.copy()
    # --- GAP SPLIT: commercial-electric only, using mirrored gap_weights ---
    if not gap_weights.empty:
        subset_mask = (dflong.get("sector") == "com") & (dflong.get("fuel") == "Electric")
        long_subset = dflong.loc[subset_mask].copy()

        # Join keys mirror baseline key set (present in dflong)
        join_keys = ["meas", "bldg_type", "year"]  

        if not long_subset.empty and all(k in long_subset.columns for k in join_keys):
            merged = long_subset.merge(
                gap_weights, on=join_keys, how="left", validate="m:1"
            )
            merged["gap_weight"] = merged["gap_weight"].fillna(0.0).astype(float)

            cols = list(merged.columns)
            # portion modeled in ComStock
            part1 = merged.copy()
            part1["state_ann_kwh"] = (1.0 - part1["gap_weight"]) * part1["state_ann_kwh"]

            # gap portion -- most measures collapse into the shared "Gap" bucket, but
            # measures listed in GAP_MEAS_OVERRIDE get their own bucket instead (see
            # Config.GAP_MEAS_OVERRIDE for why)
            part2 = merged.copy()
            part2["state_ann_kwh"] = part2["gap_weight"] * part2["state_ann_kwh"]
            part2["meas"] = part2["meas"].map(lambda m: cfg.GAP_MEAS_OVERRIDE.get(m, "Gap"))

            expanded = pd.concat([part1[cols], part2[cols]], ignore_index=True)
            dflong = pd.concat([dflong.loc[~subset_mask], expanded], ignore_index=True)


            # --- conservation check: state_ann_kwh before vs after applying gap split ---
            os.makedirs("diagnostics", exist_ok=True)

            # group-by keys that should remain identical across the split (exclude 'meas')
            group_keys = [k for k in [
                "reg", "bldg_type", "end_use", "fuel", "year",
                "tech_stage", "turnover", "sector", "scout_run"
            ] if k in dflong.columns]

            # OVERALL (all rows, excluding 'meas')
            pre_all = (
                dflong_before_split
                .groupby(group_keys, dropna=False)["state_ann_kwh"].sum()
                .reset_index()
                .rename(columns={"state_ann_kwh": "kwh_before"})
            )
            post_all = (
                dflong
                .groupby(group_keys, dropna=False)["state_ann_kwh"].sum()
                .reset_index()
                .rename(columns={"state_ann_kwh": "kwh_after"})
            )

            cmp_all = pre_all.merge(post_all, on=group_keys, how="outer")

            # Explicitly convert to numeric first
            cmp_all["kwh_before"] = pd.to_numeric(cmp_all["kwh_before"], errors="coerce")
            cmp_all["kwh_after"]  = pd.to_numeric(cmp_all["kwh_after"], errors="coerce")

            # Now fill NaNs safely
            cmp_all = cmp_all.fillna({"kwh_before": 0.0, "kwh_after": 0.0})

            cmp_all["delta"] = cmp_all["kwh_after"] - cmp_all["kwh_before"]
            cmp_all["pct_delta"] = cmp_all.apply(
                lambda r: (r["delta"] / r["kwh_before"]) if r["kwh_before"] else (0.0 if r["kwh_after"] == 0 else float("inf")),
                axis=1
            )
            cmp_all["scope"] = "ALL_ROWS"

            # COM + ELECTRIC subset (the only rows we modify)
            mask_pre = (dflong_before_split.get("sector") == "com") & (dflong_before_split.get("fuel") == "Electric")
            mask_post = (dflong.get("sector") == "com") & (dflong.get("fuel") == "Electric")

            pre_sub = (
                dflong_before_split.loc[mask_pre, group_keys + ["state_ann_kwh"]]
                .groupby(group_keys, dropna=False)["state_ann_kwh"].sum()
                .reset_index()
                .rename(columns={"state_ann_kwh": "kwh_before"})
            )
            post_sub = (
                dflong.loc[mask_post, group_keys + ["state_ann_kwh"]]
                .groupby(group_keys, dropna=False)["state_ann_kwh"].sum()
                .reset_index()
                .rename(columns={"state_ann_kwh": "kwh_after"})
            )
            cmp_sub = pre_sub.merge(post_sub, on=group_keys, how="outer")

            # Explicitly convert to numeric first
            cmp_sub["kwh_before"] = pd.to_numeric(cmp_sub["kwh_before"], errors="coerce")
            cmp_sub["kwh_after"]  = pd.to_numeric(cmp_sub["kwh_after"], errors="coerce")

            cmp_sub = cmp_sub.fillna({"kwh_before": 0.0, "kwh_after": 0.0})

            cmp_sub["delta"] = cmp_sub["kwh_after"] - cmp_sub["kwh_before"]
            cmp_sub["pct_delta"] = cmp_sub.apply(
                lambda r: (r["delta"] / r["kwh_before"]) if r["kwh_before"] else (0.0 if r["kwh_after"] == 0 else float("inf")),
                axis=1
            )
            cmp_sub["scope"] = "COM_ELECTRIC_ONLY"

            # Totals rows at the top for quick glance
            def _totals_row(scope, df):
                tot_before = df["kwh_before"].sum()
                tot_after = df["kwh_after"].sum()
                row = {k: "ALL" for k in group_keys}
                row.update({
                    "kwh_before": tot_before,
                    "kwh_after": tot_after,
                    "delta": tot_after - tot_before,
                    "pct_delta": ((tot_after - tot_before) / tot_before) if tot_before else (0.0 if tot_after == 0 else float("inf")),
                    "scope": scope + "_TOTAL"
                })
                return pd.DataFrame([row])

            cmp_all = pd.concat([_totals_row("ALL_ROWS", cmp_all), cmp_all], ignore_index=True)
            cmp_sub = pd.concat([_totals_row("COM_ELECTRIC_ONLY", cmp_sub), cmp_sub], ignore_index=True)

            diagnostics_df = pd.concat([cmp_all, cmp_sub], ignore_index=True)
            out_csv = os.path.join("diagnostics", f"gap_kwh_conservation_{turnover}.csv")
            diagnostics_df.to_csv(out_csv, index=False)
            print(f"[Gap conservation check] Wrote {out_csv}")


    os.makedirs(cfg.SCOUT_OUT_TSV, exist_ok=True)
    local_path = os.path.join(cfg.SCOUT_OUT_TSV, f"scout_annual_state_{turnover}.tsv")
    dflong.to_csv(local_path, sep="\t", index=False)
    return dflong, local_path


def calc_annual(df: pd.DataFrame, gap_weights: pd.DataFrame, include_baseline: bool, turnover: str, include_bldg_type: bool, cfg: Config):
    return _calc_annual_common(df, gap_weights, include_baseline, turnover, include_bldg_type, cfg, include_env=True)


def calc_annual_noenv(df: pd.DataFrame, gap_weights: pd.DataFrame, include_baseline: bool, turnover: str, include_bldg_type: bool, cfg: Config):
    return _calc_annual_common(df, gap_weights, include_baseline, turnover, include_bldg_type, cfg, include_env=False)


# ----------------------------
# CSV/JSON conversions for templates
# ----------------------------

def convert_json_to_csv_folder(json_path: str, out_dir: str):
    os.makedirs(out_dir, exist_ok=True)
    with open(json_path, "r") as jf:
        data = json.load(jf)
    for key, val in data.items():
        df = pd.DataFrame(val)
        out = os.path.join(out_dir, f"{key}.csv")
        df.to_csv(out, index=False)
        print(f"CSV saved: {out}")


def convert_csv_folder_to_json(folder_path: str, json_path: str):
    json_dat = {}
    for file_name in os.listdir(folder_path):
        full = os.path.join(folder_path, file_name)
        if os.path.isfile(full) and file_name.endswith(".csv"):
            df = pd.read_csv(full).fillna("None")
            json_dat[os.path.splitext(file_name)[0]] = {col: df[col].tolist() for col in df.columns}
    with open(json_path, "w") as jf:
        json.dump(json_dat, jf, indent=4)
    print(f"Combined JSON saved to {json_path}")


# ----------------------------
# S3 table creators
# ----------------------------

def s3_create_tables_from_csvdir(s3_client, athena_client, cfg: Config):
    for file_name in os.listdir(cfg.MAP_EU_DIR):
        local_path = os.path.join(cfg.MAP_EU_DIR, file_name)
        table_name = os.path.splitext(file_name)[0]
        file_ext = os.path.splitext(file_name)[-1][1:].lower()
        if not os.path.isfile(local_path) or file_ext not in ("csv", "tsv"):
            continue

        s3_path = f"{cfg.EXTERNAL_S3_DIR}/{table_name}/{file_name}"
        upload_file_to_s3(s3_client, local_path, cfg.BUCKET_NAME, s3_path)

        delimiter = "," if file_ext == "csv" else "\t"
        df = pd.read_csv(local_path, delimiter=delimiter)
        query = sql_create_table(df, table_name, file_ext, cfg)
        execute_athena_query(athena_client, query, cfg, is_create=True, wait=True)


def s3_create_table_from_tsv(s3_client, athena_client, local_path: str, cfg: Config):
    file_name = os.path.basename(local_path)
    table_name = os.path.splitext(file_name)[0]
    file_ext = os.path.splitext(file_name)[-1][1:].lower()
    if file_ext not in ("csv", "tsv"):
        raise ValueError("Provide a .csv or .tsv file.")

    s3_path = f"{cfg.EXTERNAL_S3_DIR}/{table_name}/{file_name}"
    upload_file_to_s3(s3_client, local_path, cfg.BUCKET_NAME, s3_path)

    delimiter = "," if file_ext == "csv" else "\t"
    df = pd.read_csv(local_path, delimiter=delimiter)
    query = sql_create_table(df, table_name, file_ext, cfg)
    execute_athena_query(athena_client, query, cfg, is_create=True, wait=True)


def s3_insert_to_table_from_tsv(s3_client, athena_client, local_path: str, dest_table_name: str, cfg: Config):
    table_name = os.path.splitext(os.path.basename(local_path))[0]
    s3_create_table_from_tsv(s3_client, athena_client, local_path, cfg)
    sql = f"INSERT INTO {dest_table_name} SELECT * FROM {table_name};"
    execute_athena_query(athena_client, sql, cfg, is_create=True, wait=True)


def keeps_hourly_baseline(cfg: Config, turnover: str) -> bool:
    """True if this scenario's hourly tables should include baseline rows."""
    return cfg.HOURLY_BASELINE_TURNOVERS is None or turnover in cfg.HOURLY_BASELINE_TURNOVERS


def build_queries_for_sql_file(cfg: Config, sql_file: str, sectorid: str, yearid: str, turnover: str):
    """
    Render sql_file into one or more (label, sql) tuples, expanding {state}/{enduse}
    placeholders into independent per-partition queries. Pure rendering, no execution --
    lets callers batch queries from multiple files together before running them.
    """
    sql_rel = f"{sectorid}/{sql_file}"
    template_raw = read_sql_file(sql_rel, cfg)

    sectorlong = "Commercial" if sectorid == "com" else "Residential"
    base_kwargs = dict(
        turnover=turnover,
        # version=cfg.MULT_VERSION_ID,
        sector=sectorid,
        year=yearid,
        dest_bucket=cfg.BUCKET_NAME,
        scout_version=cfg.SCOUT_RUN_DATE,
        sectorlong=sectorlong,
        disag_id=cfg.DISAG_ID,
        baseyear=cfg.BASE_YEAR,
        # used in hourly_county.sql
        baseline_filter="" if keeps_hourly_baseline(cfg, turnover) else "AND turnover != 'baseline'",

        mult_com_annual=cfg.MULTIPLIERS_TABLES[0],
        mult_res_annual=cfg.MULTIPLIERS_TABLES[1],
        mult_com_hourly=cfg.MULTIPLIERS_TABLES[2],
        mult_res_hourly=cfg.MULTIPLIERS_TABLES[3],
        # used in test_multipliers functions
        mult_suffix=cfg.MULTIPLIERS_SUFFIX,

        meta_com=cfg.BLDSTOCK_TABLES[0],
        ts_com=cfg.BLDSTOCK_TABLES[1],
        gap_com=cfg.BLDSTOCK_TABLES[2],
        meta_res=cfg.BLDSTOCK_TABLES[3],
        ts_res=cfg.BLDSTOCK_TABLES[4]
    )

    contains_state = "{state}" in template_raw
    contains_enduse = "{enduse}" in template_raw

    def render(**kw):
        return template_raw.format(**kw)

    def label(**kw):
        extra = " ".join(f"{k}={v}" for k, v in kw.items())
        return f"{sql_rel} | sector={sectorid} turnover={turnover} year={yearid} {extra}".strip()

    # both {state} and {enduse} -- independent per (state, enduse)
    if contains_state and contains_enduse:
        return [
            (label(state=st, enduse=eu), render(**base_kwargs, state=st, enduse=eu))
            for st in cfg.US_STATES
            for eu in get_end_uses(sectorid)
        ]
    # only {state} -- independent per state
    if contains_state:
        return [(label(state=st), render(**base_kwargs, state=st)) for st in cfg.US_STATES]
    # only {enduse} -- independent per enduse
    if contains_enduse:
        return [(label(enduse=eu), render(**base_kwargs, enduse=eu)) for eu in get_end_uses(sectorid)]
    # neither placeholder -> single render
    return [(label(), render(**base_kwargs))]


def sql_to_s3table(athena_client, cfg: Config, sql_file: str, sectorid: str, yearid: str, turnover: str):
    queries = build_queries_for_sql_file(cfg, sql_file, sectorid, yearid, turnover)
    if len(queries) > 1:
        print(f"RUN {len(queries)} queries concurrently for {sectorid}/{sql_file} sector={sectorid} turnover={turnover} year={yearid}")
        run_queries_concurrently(athena_client, cfg, queries, is_create=False)
        return
    label, q = queries[0]
    print(f"RUN {label}")
    execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)


# ----------------------------
# Specific pipelines
# ----------------------------

def gen_multipliers(s3_client, athena_client, cfg: Config, force: bool = False, sectors=("res", "com")):
    # drop tables before rerunning multipliers
    drop_tables = [
        "com_annual_disaggregation_multipliers_amy",
        "com_hourly_disaggregation_multipliers_amy",
        f"com_hourly_hvac_temp_{cfg.VERSION_ID}",
        "com_hourly_disaggregation_multipliers_amy_hvac_temp",
        "res_annual_disaggregation_multipliers_amy",
        "res_hourly_disaggregation_multipliers_amy",
        "res_hourly_disaggregation_multipliers_amy_temp",
    ]
    # only drop/rebuild tables for the requested sector(s) -- e.g. after a com-only
    # failure there's no need to also wipe and re-run the (unaffected) res tables
    drop_tables = [t for t in drop_tables if t.split("_", 1)[0] in sectors]

    # gen_multipliers always drops+rebuilds from scratch (see execute_athena_query's
    # docstring on why a throttled INSERT can't just be safely re-run in place), so
    # require --force before wiping existing tables -- same guard as --gen_county.
    existing = [t for t in drop_tables if athena_table_exists(athena_client, cfg, t)]
    if existing and not force:
        print(
            "SKIP gen_multipliers: multiplier tables already exist "
            f"({', '.join(existing)}). Pass --force to drop and rebuild them."
        )
        return

    for t in drop_tables:
        drop_athena_table_if_exists(athena_client, t, cfg)
        delete_folder_from_s3(s3_client, cfg.BUCKET_NAME, f"{t}/")

    # Files are grouped into three execution tiers because the hourly pipeline has real
    # cross-file dependencies (unlike the annual shares files, which are all independent
    # of each other and of the destination table):
    #   tier1 (create): creates the destination/temp tables that tier2 inserts into.
    #   tier2 (independent inserts): only reads meta/ts/static lookup tables, never the
    #       multiplier or temp tables -- safe to run fully concurrently.
    #   tier3 (norm): reads the *_temp tables that tier2 populates (res_hourly_norm.sql
    #       reads mult_res_hourly_temp; com_hourly_hvac_norm.sql reads
    #       mult_com_hourly_hvac_temp), so it must wait for all of tier2 to land first.
    tier1_res = ["tbl_ann_mult.sql", "tbl_hr_mult.sql", "tbl_hr_mult_temp.sql"]
    tier2_res = [
        "res_ann_shares_cook.sql",
        "res_ann_shares_cooling_delivered.sql",
        "res_ann_shares_cw.sql",
        "res_ann_shares_dry.sql",
        "res_ann_shares_dw.sql",
        "res_ann_shares_fanspumps.sql",
        "res_ann_shares_heating_delivered.sql",
        "res_ann_shares_hvac.sql",
        "res_ann_shares_lighting.sql",
        "res_ann_shares_misc.sql",
        "res_ann_shares_poolpump.sql",
        "res_ann_shares_refrig.sql",
        "res_ann_shares_wh.sql",
        "res_ann_shares_wh_delivered.sql",
        "res_hourly_shares_cook.sql",
        "res_hourly_shares_cw.sql",
        "res_hourly_shares_dry.sql",
        "res_hourly_shares_dw.sql",
        "res_hourly_shares_fanspumps.sql",
        # "res_hourly_shares_gap.sql",
        "res_hourly_shares_lighting.sql",
        "res_hourly_shares_misc.sql",
        "res_hourly_shares_poolpump.sql",
        "res_hourly_shares_refrig.sql",
        "res_hourly_shares_wh.sql",
        "res_hourly_shares_cooling.sql",
        "res_hourly_shares_heating.sql",
    ]
    tier3_res = ["res_hourly_norm.sql"]

    tier1_com = ["tbl_ann_mult.sql", "tbl_hr_mult.sql", "tbl_hr_mult_hvac_temp.sql"]
    tier2_com = [
        "com_ann_shares_cook.sql",
        "com_ann_shares_cool_delivered.sql",
        "com_ann_shares_gap.sql",
        "com_ann_shares_hvac.sql",
        "com_ann_shares_heat_agnostic.sql",
        "com_ann_shares_lighting.sql",
        "com_ann_shares_misc.sql",
        "com_ann_shares_refrig.sql",
        "com_ann_shares_ventilation_ref.sql",
        "com_ann_shares_wh.sql",
        "com_ann_shares_wh_agnostic.sql",
        "com_hourly_shares_cooking.sql",
        "com_hourly_shares_lighting.sql",
        "com_hourly_shares_misc.sql",
        "com_hourly_shares_refrig.sql",
        "com_hourly_shares_wh.sql",
        "com_hourly_shares_cooling.sql",
        "com_hourly_shares_heating.sql",
        "com_hourly_shares_ventilation.sql",
        "com_hourly_shares_ventilation_ref.sql",
    ]
    # com_hourly_shares_gap.sql has no {state} placeholder -- it writes every
    # (end_use, state) partition of {mult_com_hourly} in a single query, which
    # overlaps every partition the per-state files above write to. Running it
    # concurrently with tier2_com causes HIVE_CONCURRENT_MODIFICATION_DETECTED
    # (two writers racing to add the same partition), so it gets its own serial
    # tier instead.
    tier2b_com = ["com_hourly_shares_gap.sql"]
    # com_hourly_shares_flat.sql (the flat com_flat_ts shape) also has no {state}
    # placeholder and also writes into the end_use='Computers and Electronics'
    # partition that both tier2_com (com_hourly_shares_misc.sql) and tier2b_com
    # (com_hourly_shares_gap.sql) write to -- give it its own serial tier for the
    # same reason tier2b is separate from tier2.
    tier2c_com = ["com_hourly_shares_flat.sql"]
    tier3_com = ["com_hourly_hvac_norm.sql"]

    # year/turnover are not used by these templates -> pass placeholders anyway
    yearid, turnover = "2024", "brk"

    # res and com are fully independent pipelines -- run res to completion, then com,
    # rather than batching their tiers together. This costs no wall-clock time (the same
    # total query count still drains through the same ATHENA_MAX_WORKERS pool either
    # way, just as two sequential batches instead of one combined one) and guarantees
    # a failure in one sector can never affect the other, since no batch ever contains
    # queries from both sectors.
    sector_tiers = {
        "res": [
            ("res tier1 (create tables)", tier1_res, True),
            ("res tier2 (independent shares)", tier2_res, False),
            ("res tier3 (norm, depends on tier2)", tier3_res, False),
        ],
        "com": [
            ("com tier1 (create tables)", tier1_com, True),
            ("com tier2 (independent shares)", tier2_com, False),
            ("com tier2b (gap, serial to avoid partition race)", tier2b_com, False),
            ("com tier2c (flat shape, serial to avoid partition race)", tier2c_com, False),
            ("com tier3 (norm, depends on tier2)", tier3_com, False),
        ],
    }

    errors = []
    for sectorid in ("res", "com"):
        if sectorid not in sectors:
            continue
        for tier_label, files, is_create in sector_tiers[sectorid]:
            queries = [
                q
                for tbl_name in files
                for q in build_queries_for_sql_file(cfg, tbl_name, sectorid, yearid, turnover)
            ]
            if not queries:
                continue
            print(f"RUN {len(queries)} queries concurrently for {tier_label}")
            try:
                run_queries_concurrently(athena_client, cfg, queries, is_create=is_create)
            except RuntimeError as exc:
                errors.append((tier_label, exc))
                print(f"WARNING: {tier_label} failed; skipping remaining {sectorid} tiers")
                break  # stop this sector's pipeline; the other sector still runs

    if errors:
        raise RuntimeError(
            "gen_multipliers failed:\n" + "\n".join(f"  {label}: {exc}" for label, exc in errors)
        )


def county_hourly_examples_60_days(s3_client, athena_client, cfg: Config, turnover: str):
    # Step 1: find counties with largest annual increase and decrease
    dynamic_sql = """
    WITH ns AS (
        SELECT "in.county"
        FROM "{meta_res}"
        WHERE upgrade = 0
        GROUP BY "in.county"
        HAVING COUNT("in.state") >= 50
    ),
    county_totals AS (
        SELECT lca."in.county", lca.turnover, lca."in.state", lca."year",
            SUM(lca.county_ann_kwh) AS county_total_ann_kwh 
        FROM ns
        LEFT JOIN long_county_annual_{turnover}_{disag_id} lca ON ns."in.county" = lca."in.county"
        WHERE turnover != 'baseline'
        AND lca.county_ann_kwh IS NOT NULL
        AND "year" IN ({baseyear}, 2050)
        AND fuel = 'Electric'
        GROUP BY lca."in.county", turnover, "in.state", "year"
    ),
    county_differences AS (
        SELECT "in.county", turnover, "in.state",
            (MAX(CASE WHEN year = 2050 THEN county_total_ann_kwh END) - 
            MAX(CASE WHEN year = {baseyear} THEN county_total_ann_kwh END)) 
            / NULLIF(MAX(CASE WHEN year = {baseyear} THEN county_total_ann_kwh END), 0) AS percent_difference
        FROM county_totals
        GROUP BY "in.county", turnover, "in.state"
    )
    SELECT "in.county", 'Large decrease' AS example_type FROM (
        SELECT "in.county" FROM county_differences ORDER BY percent_difference ASC LIMIT 2
    )
    UNION ALL
    SELECT "in.county", 'Large increase' AS example_type FROM (
        SELECT "in.county" FROM county_differences ORDER BY percent_difference DESC LIMIT 2
    )
    """.format(
        meta_res=cfg.BLDSTOCK_TABLES[3],
        turnover=turnover,
        disag_id=cfg.DISAG_ID,
        baseyear=cfg.BASE_YEAR
    )

    dynamic_results = execute_athena_query_to_df(s3_client, athena_client, dynamic_sql, cfg)

    # Step 2: combine with hardcoded counties
    hardcoded = [
        ('G1200110', 'Hot'),                # Boward County, FL
        ('G0400130', 'Hot'),                # Maricopa County, AZ
        ('G3800170', 'Cold'),               # Cass County, ND
        ('G2700530', 'Cold'),               # Hennepin County, MN
        ('G3600810', 'High fossil heat'),   # Queens, NY
        ('G1700310', 'High fossil heat'),   # Cook County, IL
        ('G1200310', 'High electric heat'), # Duval County, FL
        ('G4500510', 'High electric heat'), # Horry County, SC
    ]
    dynamic = [(row['in.county'], row['example_type']) for _, row in dynamic_results.iterrows()]
    values_clause = ",\n        ".join(f"('{c}', '{t}')" for c, t in hardcoded + dynamic)

    # Step 3: find hourly consumption for example counties
    main_sql = """
    WITH example_counties AS (
        SELECT "in.county", example_type FROM (VALUES
            {values_clause}
        ) AS t("in.county", example_type)
    ),
    -- scenario rows from this scenario's table; baseline rows from the baseline scenario's table
    hourly_rows AS (
        SELECT "in.county", turnover, year, sector, fuel, timestamp_hour, county_hourly_cal_kwh
        FROM long_county_hourly_{turnover}_{disag_id}
        WHERE turnover != 'baseline'
        UNION ALL
        SELECT "in.county", turnover, year, sector, fuel, timestamp_hour, county_hourly_cal_kwh
        FROM long_county_hourly_{baseline_turnover}_{disag_id}
        WHERE turnover = 'baseline'
    ),
    hourly_data AS (
        SELECT
            lch."in.county",
            ec.example_type,
            lch.turnover,
            lch.year,
            -- timestamp_hour labels the END of the hour it covers (see README, "Hourly timestamps").
            -- Shift to the start of the hour so the hour of day, day and month are right; the hour
            -- labeled 2018-01-01 00:00 holds 2018-12-31 23:00-24:00, so put it back on Dec 31.
            CASE WHEN year(lch.timestamp_hour - INTERVAL '1' HOUR) < 2018
                 THEN lch.timestamp_hour - INTERVAL '1' HOUR + INTERVAL '1' YEAR
                 ELSE lch.timestamp_hour - INTERVAL '1' HOUR END AS hour_start,
            SUM(lch.county_hourly_cal_kwh) AS county_hourly_kwh,
            -- sector split of county_hourly_kwh, for plots that show residential and commercial separately
            SUM(CASE WHEN lch.sector = 'res' THEN lch.county_hourly_cal_kwh ELSE 0 END) AS res_hourly_kwh,
            SUM(CASE WHEN lch.sector = 'com' THEN lch.county_hourly_cal_kwh ELSE 0 END) AS com_hourly_kwh
        FROM hourly_rows lch
        INNER JOIN example_counties ec ON lch."in.county" = ec."in.county"
        WHERE lch.year IN ({baseyear}, 2050)
        AND lch.fuel = 'Electric'
        GROUP BY 1, 2, 3, 4, 5
    ),
    monthly_peak_min_days AS (
        SELECT DISTINCT
            h."in.county",
            h.example_type,
            h.year,
            h.turnover AS peak_source_turnover,
            month(h.hour_start) AS month,
            FIRST_VALUE(date_trunc('day', h.hour_start)) 
                OVER (PARTITION BY h."in.county", h.turnover, h.year, month(h.hour_start)
                    ORDER BY h.county_hourly_kwh DESC) AS peak_day,
            FIRST_VALUE(date_trunc('day', h.hour_start)) 
                OVER (PARTITION BY h."in.county", h.turnover, h.year, month(h.hour_start)
                    ORDER BY h.county_hourly_kwh ASC) AS min_peak_day
        FROM hourly_data h
    ),
    monthly_peak_profiles AS (
        SELECT
            h."in.county",
            h.example_type,
            h."year",
            h.turnover,
            md.peak_source_turnover,
            'monthly_peak_day' AS day_type,
            month(h.hour_start) AS month,
            hour(h.hour_start)+1 AS hour_of_day,  -- hour ending, 1-24 EST
            h.county_hourly_kwh,
            h.res_hourly_kwh,
            h.com_hourly_kwh,
            md.peak_day AS "date"
        FROM hourly_data h
        INNER JOIN monthly_peak_min_days md
            ON h."in.county" = md."in.county"
           AND h.example_type = md.example_type  -- a county can be an example of more than one type
           AND h.year = md.year
           AND month(h.hour_start) = md.month
           AND date_trunc('day', h.hour_start) = md.peak_day
    ),
    monthly_min_profiles AS (
        SELECT
            h."in.county",
            h.example_type,
            h.year,
            h.turnover,
            md.peak_source_turnover,
            'monthly_min_peak_day' AS day_type,
            month(h.hour_start) AS month,
            hour(h.hour_start)+1 AS hour_of_day,
            h.county_hourly_kwh,
            h.res_hourly_kwh,
            h.com_hourly_kwh,
            md.min_peak_day AS "date"
        FROM hourly_data h
        INNER JOIN monthly_peak_min_days md
            ON h."in.county" = md."in.county"
           AND h.example_type = md.example_type  -- a county can be an example of more than one type
           AND h.year = md.year
           AND month(h.hour_start) = md.month
           AND date_trunc('day', h.hour_start) = md.min_peak_day
    ),
    monthly_mean_profiles AS (
        SELECT
            h."in.county",
            h.example_type,
            h.year,
            h.turnover,
            NULL AS peak_source_turnover,
            'monthly_mean' AS day_type,
            month(h.hour_start) AS month,
            hour(h.hour_start)+1 AS hour_of_day,
            AVG(h.county_hourly_kwh) AS county_hourly_kwh,
            AVG(h.res_hourly_kwh) AS res_hourly_kwh,
            AVG(h.com_hourly_kwh) AS com_hourly_kwh,
            NULL AS "date"
        FROM hourly_data h
        GROUP BY h."in.county", h.example_type, h.year, h.turnover, month(h.hour_start), hour(h.hour_start)
    )
    SELECT *
    FROM monthly_mean_profiles
    UNION ALL
    SELECT *
    FROM monthly_peak_profiles
    UNION ALL
    SELECT *
    FROM monthly_min_profiles
    ORDER BY "in.county", year, turnover, month, day_type, hour_of_day
    """.format(
        values_clause=values_clause,
        turnover=turnover,
        baseline_turnover=cfg.BASELINE_TURNOVER,
        disag_id=cfg.DISAG_ID,
        baseyear=cfg.BASE_YEAR
    )

    return main_sql

def get_csvs_for_R(s3_client, athena_client, cfg: Config, for_calibration: bool = False):
    turnovers = cfg.TURNOVERS
    sql_files = [
        "county_ann_eu.sql",
        "county_monthly_maxes.sql",
        "state_monthly.sql",
        "county_peak_hour.sql",
        "county_share_winter.sql"
    ]
    
    if for_calibration:
        sql_files = ["state_monthly.sql"]
    
    out_dir = "R/generated_csvs"
    os.makedirs(out_dir, exist_ok=True)

    # Every query is independent and writes its own CSV, so they all run concurrently
    # (up to cfg.ATHENA_MAX_WORKERS at a time; set with --max_workers).
    def download(q, out):
        execute_athena_query_to_df(s3_client, athena_client, q, cfg).to_csv(out, index=False)
        print(f"Saved {out}")

    def download_examples(t, out):
        # finding the example counties runs its own query first
        q = county_hourly_examples_60_days(s3_client, athena_client, cfg, turnover=t)
        download(q, out)

    jobs = []
    for sql_file in sql_files:
        template = read_sql_file(f"data_downloads/{sql_file}", cfg)
        for t in turnovers:
            q = template.format(turnover=t, dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID, baseyear=cfg.BASE_YEAR)
            out = os.path.join(out_dir, f"{t}_{os.path.basename(sql_file).replace('.sql', '.csv')}")
            jobs.append((f"{t} {sql_file}", lambda q=q, out=out: download(q, out)))

    # find the example days
    for t in turnovers:
        out = os.path.join(out_dir, f"{t}_county_hourly_examples_60_days.csv")
        jobs.append((f"{t} county_hourly_examples_60_days",
                     lambda t=t, out=out: download_examples(t, out)))

    run_jobs_concurrently(cfg, jobs)

def get_csv_for_calibration(s3_client, athena_client, cfg: Config):
    t = cfg.TURNOVERS[0]
    sql_file = "state_monthly_for_cal.sql"
    out_dir = "diagnostics"
    os.makedirs(out_dir, exist_ok=True)

    sql_path = f"data_downloads/{sql_file}"
    template = read_sql_file(sql_path, cfg)
    q = template.format(turnover=t, dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID, baseyear=cfg.BASE_YEAR)
    df = execute_athena_query_to_df(s3_client, athena_client, q, cfg)
    out = os.path.join(out_dir, "state_monthly_for_cal.csv")
    df.to_csv(out, index=False)
    print(f"Saved {out}")

def calc_calibration_multipliers(cfg: Config):
    state_monthly = pd.read_csv("diagnostics/state_monthly_for_cal.csv")
    eia_gross = pd.read_csv(cfg.EIA_GROSS_PATH)

    monthly_ratios = (
    state_monthly
        .merge(
            eia_gross,
            on=["in.state", "month", "sector", "year", "fuel"],
            how="inner"
        )
        .assign(
            gross_over_bss=lambda df: df["gross.kWh"] / df["state_monthly_uncal_kwh"]
        )
        .groupby(["sector", "in.state", "month", "fuel"], as_index=False)
        .agg(calibration_multiplier=("gross_over_bss", "mean"))
        )

    cmpath = cfg.CALIB_MULT_PATH
    monthly_ratios.to_csv(f"{cmpath}", index=False, sep="\t")
    print(f"Saved {cmpath}")

def generate_state_monthly_for_cal(s3_client, athena_client, cfg: Config):
    """
    Generate state monthly for calibration from the long_county_hourly_ref_amy table
    and save to diagnostics/state_monthly_for_cal.csv
    """
    os.makedirs("diagnostics", exist_ok=True)
    out_path = "diagnostics/state_monthly_for_cal.csv"

    # Using the state_monthly.sql template, but specifically for 'ref' turnover and 'amy' weather
    sql_path = "data_downloads/state_monthly.sql"
    template = read_sql_file(sql_path, cfg)
    
    # Override the default SQL to use specific table and turnover
    q = template.format(
        turnover='aeo', 
        weather='amy', 
        dest_bucket=cfg.BUCKET_NAME
    )

    # Execute the query and save to CSV
    df = execute_athena_query_to_df(s3_client, athena_client, q, cfg)
    df.to_csv(out_path, index=False)
    print(f"Saved {out_path}")

def county_partition_multipliers(athena_client, cfg: Config):
    """
    Partition multipliers per-county using UNLOAD.
    """
    sql_dir = cfg.SQL_DIR
    # The county list comes from CSVs under ./sql/
    input_files = ["counties_com_hourly_mults.csv", "counties_res_hourly_mults.csv"]

    # Queries parameterized by {county_fips}
    q_com = """
        UNLOAD (
            SELECT "in.county", shape_ts, "timestamp_hour", multiplier_hourly, "in.state"
            FROM {mult_com_hourly}
            WHERE "in.county" = '{county_fips}'
        )
        TO 's3://bss-ief-bucket/multipliers_partitioned/com/in_county={county_fips}/'
        WITH (format = 'PARQUET');
    """.strip()

    q_res = """
        UNLOAD (
            SELECT "in.county", shape_ts, "timestamp_hour", multiplier_hourly, "in.state"
            FROM {mult_res_hourly}
            WHERE "in.county" = '{county_fips}'
        )
        TO 's3://bss-ief-bucket/multipliers_partitioned/res/in_county={county_fips}/'
        WITH (format = 'PARQUET');
    """.strip()

    for fname in input_files:
        path = os.path.join(sql_dir, fname)
        if not os.path.exists(path):
            print(f"Skip missing {path}")
            continue

        df = pd.read_csv(path)
        if "in.county" not in df.columns:
            print(f"File {fname} missing 'in.county' column.")
            continue
        fips_list = df["in.county"].dropna().astype(str).tolist()

        for fips in fips_list:
            template = q_com if "com" in fname else q_res
            q = template.format(county_fips=fips, mult_com_hourly=cfg.MULTIPLIERS_TABLES[2], mult_res_hourly=cfg.MULTIPLIERS_TABLES[3])
            print(f"UNLOAD county={fips} ({'com' if 'com' in fname else 'res'})")
            execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)

# process Scout json from SCOUT_IN_JSON, register to Athena, and save as TSV to SCOUT_OUT_TSV
def _gen_scoutdata_for_turnover(s3_client, athena_client, cfg: Config, turnover: str):
    scout_file = f"{turnover}.json"
    print(f">>> SCOUT FILE: {scout_file}")
    fp = os.path.join(cfg.SCOUT_IN_JSON, scout_file)

    # choose conversion path
    # Scout scenario does NOT have envelope measures
    if scout_file in cfg.no_env_meas:
        sdf, gap_weights = scout_to_df_noenv(fp, cfg)
        use_gap_model = not gap_weights.empty

        ann_df, out_path = calc_annual_noenv(
            sdf,
            gap_weights,
            include_baseline=True,
            turnover=turnover,
            include_bldg_type=use_gap_model,
            cfg=cfg,
        )

    # Scout scenario HAS have envelope measures
    else:
        sdf, gap_weights = scout_to_df(fp, cfg)
        use_gap_model = not gap_weights.empty

        ann_df, out_path = calc_annual(
            sdf,
            gap_weights,
            include_baseline=True,
            turnover=turnover,
            include_bldg_type=use_gap_model,
            cfg=cfg,
        )
    # check coverage of: measure map, envelope packages
    check_missing_meas_path = sdf
    check_missing_meas(check_missing_meas_path, cfg)
    if scout_file not in cfg.no_env_meas:
        check_missing_packages(sdf, cfg)

    # register TSV to Athena
    s3_create_table_from_tsv(s3_client, athena_client, out_path, cfg)
    print(f"Finished adding scout data {scout_file}")


def gen_scoutdata(s3_client, athena_client, cfg: Config):

    # Ensure measure_map exists in Athena
    s3_create_table_from_tsv(s3_client, athena_client, cfg.MEAS_MAP_PATH, cfg)

    # Turnovers are independent (separate local files, separate Athena tables), so run them
    # concurrently -- each spends most of its time blocked on the CREATE TABLE Athena call
    # (s3_create_table_from_tsv), which otherwise serializes the whole loop on network waits.
    # Keep worker count low (same as gen_mults) since concurrent CREATE TABLE calls are prone
    # to HIVE_S3_THROTTLING.
    max_workers = min(cfg.ATHENA_MAX_WORKERS, len(cfg.TURNOVERS))
    errors = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_turnover = {
            pool.submit(_gen_scoutdata_for_turnover, s3_client, athena_client, cfg, turnover): turnover
            for turnover in cfg.TURNOVERS
        }
        for future in as_completed(future_to_turnover):
            turnover = future_to_turnover[future]
            try:
                future.result()
            except Exception as exc:
                print(f"FAILED turnover={turnover}: {exc}")
                errors.append((turnover, exc))
    if errors:
        raise RuntimeError(
            f"{len(errors)} of {len(cfg.TURNOVERS)} turnovers failed in gen_scoutdata:\n"
            + "\n".join(f"  {turnover}: {exc}" for turnover, exc in errors)
        )

def athena_table_exists(athena_client, cfg: Config, table_name: str) -> bool:
    """Return True if the given table already exists in the Athena database."""
    try:
        athena_client.get_table_metadata(
            CatalogName="AwsDataCatalog",
            DatabaseName=cfg.DATABASE_NAME,
            TableName=table_name,
        )
        return True
    except athena_client.exceptions.MetadataException:
        return False
    except Exception:
        return False


# disaggregate to county, hourly; one table per sector, year, and scenario combination
def run_disaggregation_diagnostics(s3, athena_client, cfg: Config, sectors=("res", "com")):
    """Run diagnostics to check that disaggregation multipliers are present and sum to 1."""
    test_missing_mults(s3, athena_client, cfg, "test_missing_group_ann.sql")
    for s in sectors:
        test_missing_mults(s3, athena_client, cfg, f"test_missing_shape_ts_{s}.sql")


def _run_county_tables(s3, athena_client, cfg: Config, kind: str, create_sql: str, insert_sql: str,
                       force: bool, sectors):
    """
    Build the county_{kind} tables (one per sector, year, and turnover) using one shared
    pool of Athena queries, so a slow query in one table doesn't leave workers idle.

    Tables are dropped/created one at a time, only when the pool is about to run short of
    queries. That way a run that stops early leaves only a few tables incomplete, rather
    than having already dropped every table. After a failure, no new tables are started,
    queries already submitted finish, and an error lists what still needs to be built.
    """
    jobs = [(s, y, t) for s in sectors for y in cfg.YEARS for t in cfg.TURNOVERS]
    names = [f"county_{kind}_{s}_{y}_{t}_{cfg.DISAG_ID}" for s, y, t in jobs]
    low_water = 2 * cfg.ATHENA_MAX_WORKERS
    unfinished = {}     # started table -> number of queries that haven't succeeded
    pending = {}        # future -> (table, label)
    errors = []
    n_handled = 0       # tables either started or skipped

    def collect():
        """Wait for at least one query to finish, then record all finished queries."""
        finished, _ = wait(pending, return_when=FIRST_COMPLETED)
        for future in finished:
            table, label = pending.pop(future)
            try:
                future.result()
            except Exception as exc:
                print(f"FAILED {label}: {exc}")
                errors.append((label, exc))
                continue
            print(f"DONE {label}")
            unfinished[table] -= 1
            if unfinished[table] == 0:
                print(f"TABLE COMPLETE: {table}")

    pool = ThreadPoolExecutor(max_workers=cfg.ATHENA_MAX_WORKERS)
    interrupted = True
    try:
        for (s, y, t), table in zip(jobs, names):
            while len(pending) >= low_water and not errors:
                collect()
            if errors:
                break
            try:
                if athena_table_exists(athena_client, cfg, table):
                    if not force:
                        print(f"SKIP (already exists): {table}")
                        n_handled += 1
                        continue
                    unfinished[table] = -1  # incomplete from here on, until its queries are counted
                    drop_athena_table_if_exists(athena_client, table, cfg)
                    delete_folder_from_s3(s3, cfg.BUCKET_NAME, f"{cfg.DISAG_ID}/county_runs/{table}/")
                unfinished[table] = -1
                sql_to_s3table(athena_client, cfg, create_sql, s, y, t)
                queries = build_queries_for_sql_file(cfg, insert_sql, s, y, t)
            except Exception as exc:
                print(f"FAILED preparing {table}: {exc}")
                errors.append((f"preparing {table}", exc))
                n_handled += 1
                break
            n_handled += 1
            unfinished[table] = len(queries)
            print(f"START {table}: {len(queries)} queries ({n_handled} of {len(jobs)} tables)")
            for label, sql in queries:
                future = pool.submit(execute_athena_query, athena_client, sql, cfg, is_create=False, wait=True)
                pending[future] = (table, label)
        while pending:
            collect()
        interrupted = False
    finally:
        pool.shutdown(wait=not interrupted, cancel_futures=interrupted)
        incomplete = [t for t, n in unfinished.items() if n != 0]
        not_started = names[n_handled:]
        if interrupted or errors:
            print(f"\ncounty_{kind} run stopped early.")
            if incomplete:
                print("INCOMPLETE tables. Before rerunning without --force, drop each one and delete "
                      f"its folder in s3://{cfg.BUCKET_NAME}/{cfg.DISAG_ID}/county_runs/ "
                      "(otherwise it will be skipped as already existing):")
                print("\n".join(f"  {t}" for t in incomplete))
            if not_started:
                print("NOT STARTED (any existing version is from an earlier run):")
                print("\n".join(f"  {t}" for t in not_started))

    if errors:
        raise RuntimeError(
            f"{len(errors)} county_{kind} queries failed:\n"
            + "\n".join(f"  {label}: {exc}" for label, exc in errors)
        )


def gen_countydata_annual(s3, athena_client, cfg: Config, force: bool = False, sectors=("res", "com")):
    """Run annual disaggregation, then diagnostics to catch missing/bad multipliers
    before burning time on the (much slower) hourly disaggregation."""
    # Sync measure_map.tsv to S3 so the Athena EXTERNAL table picks up any local changes
    s3_create_table_from_tsv(s3, athena_client, cfg.MEAS_MAP_PATH, cfg)

    # annual disaggregation
    _run_county_tables(s3, athena_client, cfg, "annual", "tbl_ann_county.sql", "annual_county.sql",
                       force, sectors)

    # test_missing_shape_ts_{res,com}.sql only needs county_annual_* (just built above)
    # and mult_res_hourly/mult_com_hourly (already built by gen_multipliers), so this
    # catches missing/bad multipliers before burning time on hourly disaggregation.
    run_disaggregation_diagnostics(s3, athena_client, cfg, sectors=sectors)


def gen_countydata_hourly(s3, athena_client, cfg: Config, force: bool = False, sectors=("res", "com")):
    # Sync measure_map.tsv to S3 so the Athena EXTERNAL table picks up any local changes
    s3_create_table_from_tsv(s3, athena_client, cfg.MEAS_MAP_PATH, cfg)

    # hourly disaggregation
    _run_county_tables(s3, athena_client, cfg, "hourly", "tbl_hr_county.sql", "hourly_county.sql",
                       force, sectors)


def gen_countydata(s3, athena_client, cfg: Config, force: bool = False, sectors=("res", "com")):
    """Run annual disaggregation + diagnostics, then hourly disaggregation.
    Prefer calling gen_countydata_annual and gen_countydata_hourly separately
    when you want to verify diagnostics pass before starting the slow hourly run."""
    gen_countydata_annual(s3, athena_client, cfg, force=force, sectors=sectors)
    gen_countydata_hourly(s3, athena_client, cfg, force=force, sectors=sectors)


# ----------------------------
# Athena data conversions (long<->wide, county aggregation, etc.)
# ----------------------------

def convert_countyhourly_long_to_wide(s3_client, athena_client, cfg: Config, force: bool = False):
    sql_dir = "data_conversion"
    turnovers = cfg.TURNOVERS

    # # baseline
    # template = read_sql_file(f"{sql_dir}/long_to_wide_baseline.sql", cfg)
    # q = template.format(dest_bucket=cfg.BUCKET_NAME, version=cfg.MULT_VERSION_ID, disag_id=cfg.DISAG_ID)
    # execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)

    # scenarios
    template = read_sql_file(f"{sql_dir}/long_to_wide.sql", cfg)
    queries = []
    for t in turnovers:
        table = f"wide_county_hourly_{t}_{cfg.DISAG_ID}"
        if athena_table_exists(athena_client, cfg, table):
            if force:
                drop_athena_table_if_exists(athena_client, table, cfg)
                delete_folder_from_s3(s3_client, cfg.BUCKET_NAME,
                    f"{cfg.DISAG_ID}/wide/county_hourly_{t}_{cfg.DISAG_ID}/")
            else:
                print(f"SKIP (already exists): {table}")
                continue
        queries.append((t, template.format(turnover=t, dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID)))
    run_queries_concurrently(athena_client, cfg, queries, is_create=True)


def convert_scout_long_to_wide(s3_client, athena_client, cfg: Config, force: bool = False):
    sql_dir = "data_conversion"
    # One table holds every scenario, so always build it from the full list, even with --turnovers
    turnovers = cfg.ALL_TURNOVERS

    # baseline
    baseline_table = "wide_scout_annual_state_baseline"
    baseline_exists = athena_table_exists(athena_client, cfg, baseline_table)
    if baseline_exists and not force:
        print(f"SKIP (already exists): {baseline_table}")
    else:
        if baseline_exists:
            drop_athena_table_if_exists(athena_client, baseline_table, cfg)
            delete_folder_from_s3(s3_client, cfg.BUCKET_NAME,
                f"{cfg.DISAG_ID}/wide/scout_annual_state_baseline/")
        template = read_sql_file(f"{sql_dir}/long_to_wide_ann_baseline.sql", cfg)
        q = template.format(dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID, years=", ".join(cfg.YEARS))
        execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)

    # scenarios
    scenario_table = "wide_scout_annual_state"
    scenario_exists = athena_table_exists(athena_client, cfg, scenario_table)
    if scenario_exists and not force:
        print(f"SKIP (already exists): {scenario_table}")
        return
    if scenario_exists:
        drop_athena_table_if_exists(athena_client, scenario_table, cfg)
        delete_folder_from_s3(s3_client, cfg.BUCKET_NAME, f"{cfg.DISAG_ID}/wide/scout_annual_state/")

    scout_header = f"""CREATE TABLE wide_scout_annual_state
        WITH (
            external_location = 's3://{{dest_bucket}}/{{disag_id}}/wide/scout_annual_state/',
            format = 'Parquet'
        ) AS
        WITH scout_agg AS(
        """
    scout_select_tpl = (
        'SELECT "year", reg, turnover, fuel, sector, end_use,sum(state_ann_kwh) AS state_ann_kwh '
        "FROM scout_annual_state_{turnover} "
        "WHERE turnover != 'baseline' "
        'GROUP BY "year", reg, turnover, fuel, sector, end_use '
    )
    scout_footer = f"""
        scout_formatted AS (
            SELECT
                turnover AS scenario,
                "year",
                reg AS state,
                LOWER(REGEXP_REPLACE(end_use, '[^A-Za-z0-9]+', '_')) AS eu,
                CASE fuel
                    WHEN 'Electric' THEN 'uncal_elec'
                    WHEN 'Propane' THEN 'propane'
                    WHEN 'Natural Gas' THEN 'natural_gas'
                    WHEN 'Biomass' THEN 'biomass'
                    WHEN 'Distillate/Other'THEN 'other'
                    ELSE 'other'
                END AS fuel_alias,
                sector,
                state_ann_kwh
            FROM scout_agg
        ),
        """

    county_hourly_header = "long_hourly AS("

    county_hourly_select_tpl = (
        'SELECT "year", "in.state" AS state, turnover AS scenario, sector, '
        "LOWER(REGEXP_REPLACE(end_use, '[^A-Za-z0-9]+', '_')) AS eu, "
        # rows cover all fuels, so each sum must select its own fuel
        "sum(CASE WHEN fuel = 'Electric' THEN county_hourly_cal_kwh END) AS cal_elec, "
        "sum(CASE WHEN fuel = 'Electric' THEN county_hourly_uncal_kwh END) AS uncal_elec1, "
        "sum(CASE WHEN fuel = 'Natural Gas' THEN county_hourly_cal_kwh END) AS cal_natural_gas "
        "FROM long_county_hourly_{turnover}_{disag_id} "
        "WHERE turnover != 'baseline' AND fuel IN ('Electric', 'Natural Gas') "
        'GROUP BY "year", "in.state", turnover, sector, end_use '
    )
    
    combined_footer = f"""
        combined AS (
            SELECT
                coalesce(sc.state, hr.state)    AS state,
                coalesce(sc.sector, hr.sector)  AS sector,
                coalesce(sc.scenario, hr.scenario) AS scenario,
                coalesce(sc."year", hr."year")  AS "year",
                coalesce(sc.eu, hr.eu)          AS eu,

                MAX(CASE WHEN sc.fuel_alias = 'propane'      THEN sc.state_ann_kwh END)     AS propane_val,
                MAX(CASE WHEN sc.fuel_alias = 'natural_gas'  THEN sc.state_ann_kwh END)     AS natural_gas_val,
                MAX(CASE WHEN sc.fuel_alias = 'biomass'      THEN sc.state_ann_kwh END)     AS biomass_val,
                MAX(CASE WHEN sc.fuel_alias = 'other'        THEN sc.state_ann_kwh END)     AS other_val,
                MAX(CASE WHEN sc.fuel_alias = 'uncal_elec'        THEN sc.state_ann_kwh END)     AS uncal_elec_val,
                -- MAX(CASE WHEN sc.fuel_alias = 'uncal_elec'   THEN sc.state_ann_kwh END)     AS uncal_elec_scout_val,
                MAX(hr.uncal_elec1) AS uncal_elec1_val,
                MAX(hr.cal_elec)   AS cal_elec_val,
                MAX(hr.cal_natural_gas) AS cal_natural_gas_val
            FROM scout_formatted sc
            FULL OUTER JOIN long_hourly hr
              ON sc.state   = hr.state
             AND sc.sector  = hr.sector
             AND sc.scenario= hr.scenario
             AND sc."year"  = hr."year"
             AND sc.eu      = hr.eu
            GROUP BY
                coalesce(sc.state, hr.state),
                coalesce(sc.sector, hr.sector),
                coalesce(sc.scenario, hr.scenario),
                coalesce(sc."year", hr."year"),
                coalesce(sc.eu, hr.eu)
        ),

        -- Pivot to wide
        wide AS (
            SELECT
                state,
                sector,
                scenario,
                "year",


                -- === COOLING ===
                MAX(CASE WHEN eu = 'cooling_equip_' THEN natural_gas_val END) AS "natural_gas.cooling.kwh",
                MAX(CASE WHEN eu = 'cooling_equip_' THEN cal_natural_gas_val END) AS "natural_gas_calibrated.cooling.kwh",
                MAX(CASE WHEN eu = 'cooling_equip_' THEN uncal_elec_val  END) AS "electricity_uncalibrated.cooling.kwh",
                MAX(CASE WHEN eu = 'cooling_equip_' THEN cal_elec_val    END) AS "electricity_calibrated.cooling.kwh",

                -- === HEATING ===
                MAX(CASE WHEN eu = 'heating_equip_' THEN propane_val     END) AS "propane.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN natural_gas_val END) AS "natural_gas.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN cal_natural_gas_val END) AS "natural_gas_calibrated.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN biomass_val     END) AS "biomass.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN other_val       END) AS "other.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN uncal_elec_val  END) AS "electricity_uncalibrated.heating.kwh",
                MAX(CASE WHEN eu = 'heating_equip_' THEN cal_elec_val    END) AS "electricity_calibrated.heating.kwh",

                -- === WATER HEATING ===
                MAX(CASE WHEN eu = 'water_heating' THEN propane_val     END) AS "propane.water_heating.kwh",
                MAX(CASE WHEN eu = 'water_heating' THEN natural_gas_val END) AS "natural_gas.water_heating.kwh",
                MAX(CASE WHEN eu = 'water_heating' THEN cal_natural_gas_val END) AS "natural_gas_calibrated.water_heating.kwh",
                MAX(CASE WHEN eu = 'water_heating' THEN other_val       END) AS "other.water_heating.kwh",
                MAX(CASE WHEN eu = 'water_heating' THEN uncal_elec_val  END) AS "electricity_uncalibrated.water_heating.kwh",
                MAX(CASE WHEN eu = 'water_heating' THEN cal_elec_val    END) AS "electricity_calibrated.water_heating.kwh",

                -- === LIGHTING ===
                MAX(CASE WHEN eu = 'lighting' THEN uncal_elec_val  END) AS "electricity_uncalibrated.lighting.kwh",
                MAX(CASE WHEN eu = 'lighting' THEN cal_elec_val    END) AS "electricity_calibrated.lighting.kwh",

                -- === VENTILATION ===
                MAX(CASE WHEN eu = 'ventilation' THEN uncal_elec_val  END) AS "electricity_uncalibrated.ventilation.kwh",
                MAX(CASE WHEN eu = 'ventilation' THEN cal_elec_val    END) AS "electricity_calibrated.ventilation.kwh",

                -- === REFRIGERATION ===
                MAX(CASE WHEN eu = 'refrigeration' THEN uncal_elec_val  END) AS "electricity_uncalibrated.refrigeration.kwh",
                MAX(CASE WHEN eu = 'refrigeration' THEN cal_elec_val    END) AS "electricity_calibrated.refrigeration.kwh",

                -- === COOKING ===
                MAX(CASE WHEN eu = 'cooking' THEN propane_val     END) AS "propane.cooking.kwh",
                MAX(CASE WHEN eu = 'cooking' THEN natural_gas_val END) AS "natural_gas.cooking.kwh",
                MAX(CASE WHEN eu = 'cooking' THEN cal_natural_gas_val END) AS "natural_gas_calibrated.cooking.kwh",
                MAX(CASE WHEN eu = 'cooking' THEN uncal_elec_val  END) AS "electricity_uncalibrated.cooking.kwh",
                MAX(CASE WHEN eu = 'cooking' THEN cal_elec_val    END) AS "electricity_calibrated.cooking.kwh",

                -- === OTHER ===
                MAX(CASE WHEN eu = 'computers_and_electronics' THEN uncal_elec_val  END) AS "electricity_uncalibrated.computers_and_electronics.kwh",
                MAX(CASE WHEN eu = 'computers_and_electronics' THEN cal_elec_val    END) AS "electricity_calibrated.computers_and_electronics.kwh",

                -- === OTHER ===
                MAX(CASE WHEN eu = 'other' THEN natural_gas_val END) AS "natural_gas.other.kwh",
                MAX(CASE WHEN eu = 'other' THEN cal_natural_gas_val END) AS "natural_gas_calibrated.other.kwh",
                MAX(CASE WHEN eu = 'other' THEN other_val       END) AS "other.other.kwh",
                MAX(CASE WHEN eu = 'other' THEN uncal_elec_val  END) AS "electricity_uncalibrated.other.kwh",
                MAX(CASE WHEN eu = 'other' THEN cal_elec_val    END) AS "electricity_calibrated.other.kwh"

            FROM combined
            GROUP BY state, sector, scenario, "year"
        )

        SELECT *
        FROM wide
        WHERE "year" IN ({', '.join(cfg.YEARS)})
        ;
    """
    scout_parts = []
    county_hourly_parts = []
    for turnover in turnovers:
        scout_parts.append(
            scout_select_tpl.format(turnover=turnover)
        )
        county_hourly_parts.append(
            county_hourly_select_tpl.format(turnover=turnover, disag_id=cfg.DISAG_ID)
        )
    all_sql = scout_header + "\nUNION ALL\n".join(scout_parts) + "),\n" + scout_footer + \
                county_hourly_header + "\nUNION ALL\n".join(county_hourly_parts) + "),\n" + combined_footer

    q = all_sql.format(turnover=turnover, dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID)

    # print(q)
    execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)



def _combine_countydata(
    sectors,
    years,
    use_insert: bool = False,
    keep_hourly_baseline: bool = True
):

    # ---- HOURLY ----
    if use_insert:
        hourly_header = f"""INSERT INTO long_county_hourly_{{turnover}}_{{disag_id}}
        WITH
        """
    else:
        hourly_header = f"""CREATE TABLE long_county_hourly_{{turnover}}_{{disag_id}}
        WITH (
            external_location = 's3://{{dest_bucket}}/{{disag_id}}/long/county_hourly_{{turnover}}_{{disag_id}}/',
            format = 'Parquet',
            partitioned_by = ARRAY['sector', 'year', 'in.state']
        ) AS
        WITH
        """
    
    
    hourly_cte_tpl = (
        "hourly_with_month_{sector}_{year} AS ("
        "SELECT *, month(timestamp_hour) AS month_num "
        "FROM county_hourly_{sector}_{year}_{{turnover}}_{{disag_id}})"
    )

    hourly_select_tpl = (
        'SELECT h."in.county", h.timestamp_hour, h.turnover, h.county_hourly_uncal_kwh, '
        'h.county_hourly_uncal_kwh * COALESCE(cm.calibration_multiplier, 1) AS county_hourly_cal_kwh, '
        'h.scout_run, h.end_use, h.fuel, h.sector, h.year, h."in.state"\n'
        'FROM hourly_with_month_{sector}_{year} AS h\n'
        'LEFT JOIN (SELECT * FROM calibration_multipliers WHERE sector = \'{sector}\') AS cm '
        'ON cm."in.state" = h."in.state" '
        'AND cm."month" = h.month_num '
        'AND cm.fuel = h.fuel '
        'WHERE h.timestamp_hour IS NOT NULL'
    )
    if not keep_hourly_baseline:
        # also drops baseline rows from county_hourly tables built before they were skipped
        hourly_select_tpl += " AND h.turnover != 'baseline'"

    cte_parts = []
    select_parts = []
    for sector in sectors:
        for yr in years:
            cte_parts.append(hourly_cte_tpl.format(sector=sector, year=yr))
            select_parts.append(hourly_select_tpl.format(sector=sector, year=yr))

    hourly_sql = (
        hourly_header
        + ",\n".join(cte_parts)
        + "\n"
        + "\nUNION ALL\n".join(select_parts)
        + ";"
    )

    # ---- ANNUAL ----
    if use_insert:
        annual_header = f"""INSERT INTO long_county_annual_{{turnover}}_{{disag_id}}
        """
    else:
        annual_header = f"""CREATE TABLE long_county_annual_{{turnover}}_{{disag_id}}
        WITH (
            external_location = 's3://{{dest_bucket}}/{{disag_id}}/long/county_annual_{{turnover}}_{{disag_id}}/',
            format = 'Parquet',
            partitioned_by = ARRAY['sector', 'year', 'in.state']
        ) AS
        """

    annual_select_tpl = (
        'SELECT "in.county", fuel, meas, tech_stage, multiplier_annual, '
        'state_ann_kwh, turnover, county_ann_kwh, scout_run, end_use, '
        'sector, year, "in.state"\n'
        "FROM county_annual_{sector}_{year}_{turnover}_{disag_id}"
    )
    annual_parts = []
    for sector in sectors:
        for yr in years:
            annual_parts.append(
                annual_select_tpl.format(sector=sector, year=yr, turnover="{turnover}", disag_id="{disag_id}")
            )
    annual_sql = annual_header + "\nUNION ALL\n".join(annual_parts) + ";"

    return {"hourly": hourly_sql, "annual": annual_sql}

# combine the tables for each year and sector combination (output of gen_countydata) into one per scenario
# apply electricity and gas calibration multipliers
def combine_countydata(s3_client, athena_client, cfg: Config, force: bool = False):

    # Ensure the calibration multipliers exist in Athena
    s3_create_table_from_tsv(s3_client, athena_client, cfg.CALIB_MULT_PATH, cfg)

    # sql_dir = "data_conversion"
    turnovers = cfg.TURNOVERS
    years = cfg.YEARS

    # Per-turnover setup (drop/clean or detect INSERT-vs-CREATE) is quick and has
    # ordering requirements, so it stays sequential. The actual combine queries are
    # independent across turnovers (and annual/hourly within a turnover don't depend
    # on each other), so they're collected here and run concurrently below.
    all_queries = []
    for t in turnovers:
        # When force=True, drop existing combined tables and clean S3 before recreating.
        # Otherwise for AEO, INSERT into existing tables if they exist.
        use_insert = False
        if force:
            for table_type in ["annual", "hourly"]:
                table = f"long_county_{table_type}_{t}_{cfg.DISAG_ID}"
                drop_athena_table_if_exists(athena_client, table, cfg)
                delete_folder_from_s3(s3_client, cfg.BUCKET_NAME,
                    f"{cfg.DISAG_ID}/long/county_{table_type}_{t}_{cfg.DISAG_ID}/")
        elif t == "aeo":
            annual_table = f"long_county_annual_{t}_{cfg.DISAG_ID}"
            hourly_table = f"long_county_hourly_{t}_{cfg.DISAG_ID}"
            if athena_table_exists(athena_client, cfg, annual_table) and \
               athena_table_exists(athena_client, cfg, hourly_table):
                use_insert = True
                print(f"Tables for turnover '{t}' already exist. Data will be appended using INSERT.")

        q_combined = _combine_countydata(
            ["res","com"],
            years,
            use_insert=use_insert,
            keep_hourly_baseline=keeps_hourly_baseline(cfg, t))

        for qtype in ["annual", "hourly"]:
            q = q_combined[qtype].format(turnover=t, dest_bucket=cfg.BUCKET_NAME, disag_id=cfg.DISAG_ID)
            all_queries.append((f"combine_countydata turnover={t} type={qtype}", q))

    run_queries_concurrently(athena_client, cfg, all_queries, is_create=False)

# ----------------------------
# R runner
# ----------------------------

def run_r_script(r_file: str):
    if robjects is None:
        print("rpy2 not available; skipping R execution.")
        return
    # Get the absolute path to the folder containing THIS Python file
    project_root = os.path.dirname(os.path.abspath(__file__))
    # Build the absolute path to the R script
    r_path = os.path.join(project_root, "R", r_file)
    with open(r_path, "r", encoding="utf-8") as f:
        r_code = f.read()
    original_cwd = os.getcwd()
    try:
        robjects.r(r_code)
        print("R script executed successfully.")
    except Exception as e:
        print(f"Error executing R script: {e}")
    finally:
        os.chdir(original_cwd)
        robjects.r(f'setwd("{original_cwd}")')


# ----------------------------
# Data movers for bss buckets
# ----------------------------

def bssiefbucket_insert(athena_client, s3_bucket: str, cfg: Config):
    turnovers = cfg.TURNOVERS
    years = cfg.YEARS
    s3_bucket = "bss-ief-bucket"

    query_template = """
    CREATE TABLE bss_ief_buildings_total_{turnover}_{year}
    WITH (
        external_location = 's3://{dest_bucket}/{turnover}/year={year}/',
        format = 'PARQUET',
        write_compression = 'SNAPPY',
        partitioned_by = ARRAY['state']
    ) AS
    SELECT 
        timestamp_hour,
        turnover,
        "in.county" AS county,
        buildings_kwh,
        year,
        "in.state" AS state
    FROM buildings_total_{turnover}
    WHERE year = {year};
    """.strip()


    for t in turnovers:
        for y in years:
            q = query_template.format(turnover=t, year=y, dest_bucket=s3_bucket)
            print(f"bss_ief insert: turnover={t} year={y}")
            execute_athena_query(athena_client, q, cfg, is_create=False, wait=True)

def bssiefbucket_parquetmerge(s3_client, cfg: Config):
    turnovers = cfg.TURNOVERS
    years = cfg.YEARS
    s3_bucket = "bss-ief-bucket"
    for t in turnovers:
        for y in years:
            top = f"{t}/year={y}/"
            print(f"Merging IEF bucket for {t} {y}")
            _merge_parquet_folders(s3_client, top, s3_bucket)


# def _merge_parquet_folders(s3_client, top_level_prefix: str, s3_bucket: str):
#     files = list_all_objects(s3_client, s3_bucket, top_level_prefix)
#     if not files:
#         print(f"No files found under s3://{s3_bucket}/{top_level_prefix}")
#         return

#     state_folders = set()
#     for f in files:
#         key = f["Key"]
#         rel = key[len(top_level_prefix):]
#         if "/" in rel:
#             state_folders.add(rel.split("/")[0])

#     print(f"Found state folders: {state_folders}")

#     for state in state_folders:
#         print(f"Processing state: {state}")
#         state_prefix = f"{top_level_prefix}{state}/"
#         page = s3_client.list_objects_v2(Bucket=s3_bucket, Prefix=state_prefix)
#         state_files = page.get("Contents", [])
#         os.makedirs(os.path.join("temp_files", state), exist_ok=True)
#         local_files = []

#         for obj in state_files:
#             k = obj["Key"]
#             if k.endswith("/"):
#                 continue
#             local = os.path.join("temp_files", state, os.path.basename(k))
#             s3_client.download_file(s3_bucket, k, local)
#             local_files.append(local)

#         df_list = []
#         for lf in local_files:
#             try:
#                 df = pd.read_parquet(lf)
#             except Exception:
#                 try:
#                     df = pd.read_csv(lf)
#                 except Exception:
#                     print(f"Skipping unreadable file: {lf}")
#                     continue
#             df_list.append(df)

#         if df_list:
#             combined = pd.concat(df_list, ignore_index=True)
#             combined_path = f"{state}.parquet"
#             combined.to_parquet(combined_path, engine="pyarrow", index=False)
#             s3_client.upload_file(combined_path, s3_bucket, f"{top_level_prefix}US states/{combined_path}")
#             print(f"Uploaded combined {combined_path} to s3://{s3_bucket}/{top_level_prefix}US states/")

#         for lf in local_files:
#             try:
#                 os.remove(lf)
#             except Exception:
#                 pass
#         try:
#             os.rmdir(os.path.join("temp_files", state))
#         except Exception:
#             pass
#         try:
#             if df_list:
#                 os.remove(combined_path)
#         except Exception:
#             pass


def bssbucket_insert(s3_client, athena_client, cfg: Config, force: bool = False):
    """
    Write one publication table per scenario, sector and year to s3://{DEST_BUCKET}/{PUBLISH_VERSION}/county_hourly/.

    A table that already exists is skipped, so a rerun after a failure only builds what is
    missing; with force=True every table is dropped and its folder deleted, then rebuilt.
    A table that doesn't exist has its folder deleted first, because a failed CREATE TABLE
    can leave files behind and Athena won't write into a folder that isn't empty.
    """
    turnovers = cfg.TURNOVERS
    years = cfg.YEARS
    dest_bucket = cfg.DEST_BUCKET

    sectors = ["res", "com"]
    # bucket_count = 1 makes Athena write a single file per state, so bssbucket_parquetmerge can
    # move files within S3 instead of downloading and merging them
    query_template = """
        CREATE TABLE bss_county_hourly_{turnover}_amy_{sector}_{year}
        WITH (
            external_location = 's3://{dest_bucket}/{version}/county_hourly/{turnover}/sector={sector}/year={year}/',
            format = 'PARQUET',
            write_compression = 'SNAPPY',
            partitioned_by = ARRAY['state'],
            bucketed_by = ARRAY['county'],
            bucket_count = 1
        ) AS
        SELECT *
        FROM wide_county_hourly_{turnover}_{disag_id}
        WHERE sector = '{sectorlong}' AND year = {year};
    """.strip()

    queries = []
    for t in turnovers:
        for s in sectors:
            for y in years:
                table = f"bss_county_hourly_{t}_amy_{s}_{y}"
                if athena_table_exists(athena_client, cfg, table):
                    if not force:
                        print(f"SKIP (already exists): {table}")
                        continue
                    drop_athena_table_if_exists(athena_client, table, cfg)
                delete_folder_from_s3(s3_client, dest_bucket,
                    f"{cfg.PUBLISH_VERSION}/county_hourly/{t}/sector={s}/year={y}/")
                queries.append((
                    f"bss insert: {t} {s} {y}",
                    query_template.format(
                        turnover=t, sector=s, year=y, dest_bucket=dest_bucket, disag_id=cfg.DISAG_ID,
                        version=cfg.PUBLISH_VERSION,
                        sectorlong="Commercial" if s == "com" else "Residential",
                    ),
                ))
    run_queries_concurrently(athena_client, cfg, queries, is_create=True)


#rename the files for publication
#unzip parquets
#merge into state folder
#zip back to parquet file
def bssbucket_parquetmerge(s3_client, cfg: Config):
    turnovers = cfg.TURNOVERS
    years = cfg.YEARS
    dest_bucket = cfg.DEST_BUCKET
    sectors = ["com", "res"]

    # Each (turnover, sector, year) merges a disjoint S3 prefix into its own local
    # scratch dir (see merge_and_replace_folders' prefix_safe namespacing), so these
    # are safe to run concurrently. This is pure S3/local I/O, not Athena, so it isn't
    # subject to HIVE_S3_THROTTLING -- still cap workers to avoid saturating local
    # disk/bandwidth with simultaneous downloads.
    jobs = [(t, s, y) for t in turnovers for s in sectors for y in years]
    max_workers = min(cfg.ATHENA_MAX_WORKERS, len(jobs)) or 1
    errors = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_job = {
            pool.submit(
                merge_and_replace_folders,
                s3_client, dest_bucket, f"{cfg.PUBLISH_VERSION}/county_hourly/{t}/sector={s}/year={y}/",
            ): (t, s, y)
            for t, s, y in jobs
        }
        for future in as_completed(future_to_job):
            t, s, y = future_to_job[future]
            try:
                future.result()
                print(f"DONE merging BSS bucket for {t} {s} {y}")
            except Exception as exc:
                print(f"FAILED merging BSS bucket for {t} {s} {y}: {exc}")
                errors.append(((t, s, y), exc))
    if errors:
        raise RuntimeError(
            f"{len(errors)} of {len(jobs)} bssbucket_parquetmerge jobs failed:\n"
            + "\n".join(f"  {job}: {exc}" for job, exc in errors)
        )


def bssbucket_parquet_scout(s3_client, athena_client, cfg:Config):
    tables = ["wide_scout_annual_state", "wide_scout_annual_state_baseline"]
    for tname in tables:
        q = f"SELECT * FROM {tname};"
        execute_athena_query_to_df2(s3_client, athena_client, q, tname, cfg)


def _is_parquet_object(s3_client, bucket_name: str, key: str) -> bool:
    """True if the S3 object starts with the Parquet magic bytes."""
    try:
        obj = s3_client.get_object(Bucket=bucket_name, Key=key, Range="bytes=0-3")
        return obj["Body"].read() == b"PAR1"
    except Exception:
        return False


def merge_and_replace_folders(s3_client, bucket_name: str, prefix: str):
    """
    Merge folders into parquet files and replace the original folders.
    A folder that holds a single parquet file is moved within S3, without downloading it.
    
    Args:
        s3_client: Boto3 S3 client
        bucket_name: S3 bucket name (e.g., 'handibucket')
        prefix: S3 prefix path (e.g., 'multipliers/')
    
    Example:
        merge_and_replace_folders(s3_client, 'handibucket', 'multipliers/')
        This will merge folders a/, b/, c/, d/ into a.parquet, b.parquet, c.parquet, d.parquet
        and delete the original folders.
    """
    # List all objects under the prefix
    files = list_all_objects(s3_client, bucket_name, prefix)
    if not files:
        print(f"No files found under s3://{bucket_name}/{prefix}")
        return

    # Find all folder names (first level subdirectories)
    folder_names = set()
    for f in files:
        key = f["Key"]
        rel = key[len(prefix):]
        if "/" in rel:
            folder_name = rel.split("/")[0]
            folder_names.add(folder_name)

    print(f"Found folders to merge: {folder_names}")

    # Namespace local scratch paths by `prefix` so concurrent calls for different
    # prefixes (e.g. different turnover/sector/year) never collide, even when they
    # happen to process a folder_name (county) in common.
    prefix_safe = prefix.strip("/").replace("/", "_").replace("=", "-")

    for folder_name in folder_names:
        print(f"Processing folder: {folder_name}")
        folder_prefix = f"{prefix}{folder_name}/"

        # List all files in this folder
        page = s3_client.list_objects_v2(Bucket=bucket_name, Prefix=folder_prefix)
        folder_files = page.get("Contents", [])

        if not folder_files:
            print(f"No files found in folder {folder_name}")
            continue

        # Already a single parquet file: move it within S3 instead of downloading it
        data_files = [obj for obj in folder_files if not obj["Key"].endswith("/")]
        if len(data_files) == 1 and _is_parquet_object(s3_client, bucket_name, data_files[0]["Key"]):
            source_key = data_files[0]["Key"]
            parquet_key = f"{prefix}{folder_name}.parquet"
            s3_client.copy({"Bucket": bucket_name, "Key": source_key}, bucket_name, parquet_key)
            copied_size = s3_client.head_object(Bucket=bucket_name, Key=parquet_key)["ContentLength"]
            if copied_size != data_files[0]["Size"]:
                raise RuntimeError(
                    f"Copy of s3://{bucket_name}/{source_key} is {copied_size} bytes, "
                    f"expected {data_files[0]['Size']}; original folder was kept"
                )
            print(f"Moved s3://{bucket_name}/{source_key} to {parquet_key}")
            delete_folder_from_s3(s3_client, bucket_name, folder_prefix)
            continue

        # Create temporary directory for this folder
        temp_dir = os.path.join("temp_files", prefix_safe, folder_name)
        os.makedirs(temp_dir, exist_ok=True)
        local_files = []

        # Download all files from the folder
        for obj in folder_files:
            k = obj["Key"]
            if k.endswith("/"):
                continue
            local_file = os.path.join(temp_dir, os.path.basename(k))
            s3_client.download_file(bucket_name, k, local_file)
            local_files.append(local_file)

        # Read and combine all files
        df_list = []
        for lf in local_files:
            try:
                df = pd.read_parquet(lf)
            except Exception:
                try:
                    df = pd.read_csv(lf)
                except Exception:
                    print(f"Skipping unreadable file: {lf}")
                    continue
            df_list.append(df)

        if df_list:
            # Combine all dataframes
            combined = pd.concat(df_list, ignore_index=True)

            # Create parquet file (kept inside this call's own temp_dir)
            parquet_filename = f"{folder_name}.parquet"
            local_parquet_path = os.path.join(temp_dir, parquet_filename)
            combined.to_parquet(local_parquet_path, engine="pyarrow", index=False)

            # Upload the parquet file to the same location as the original folder
            parquet_key = f"{prefix}{parquet_filename}"
            s3_client.upload_file(local_parquet_path, bucket_name, parquet_key)
            print(f"Uploaded {parquet_filename} to s3://{bucket_name}/{parquet_key}")

            # Delete the original folder
            delete_folder_from_s3(s3_client, bucket_name, folder_prefix)
            print(f"Deleted original folder: s3://{bucket_name}/{folder_prefix}")

            # Clean up local parquet file
            try:
                os.remove(local_parquet_path)
            except Exception:
                pass

        # Clean up local temporary files
        for lf in local_files:
            try:
                os.remove(lf)
            except Exception:
                pass
        try:
            os.rmdir(temp_dir)
        except Exception:
            pass


def delete_folder_from_s3(s3_client, bucket_name: str, folder_prefix: str):
    """
    Delete all objects in a folder from S3.
    
    Args:
        s3_client: Boto3 S3 client
        bucket_name: S3 bucket name
        folder_prefix: S3 prefix for the folder to delete (should end with '/')
    """
    # List all objects with the folder prefix
    paginator = s3_client.get_paginator('list_objects_v2')
    pages = paginator.paginate(Bucket=bucket_name, Prefix=folder_prefix)
    
    objects_to_delete = []
    for page in pages:
        if 'Contents' in page:
            for obj in page['Contents']:
                objects_to_delete.append({'Key': obj['Key']})
    
    if objects_to_delete:
        # Delete all objects in batches
        for i in range(0, len(objects_to_delete), 1000):
            batch = objects_to_delete[i:i+1000]
            s3_client.delete_objects(
                Bucket=bucket_name,
                Delete={'Objects': batch}
            )
        print(f"Deleted {len(objects_to_delete)} objects from s3://{bucket_name}/{folder_prefix}")
    else:
        print(f"No objects found to delete in s3://{bucket_name}/{folder_prefix}")


# ----------------------------
# Diagnostics & checks
# ----------------------------

# check that all measures in Scout json are in measure_map.tsv
def check_missing_meas(annual_state_scout_df: pd.DataFrame, cfg: Config):
    meas_files = [cfg.MEAS_MAP_PATH, cfg.ENVELOPE_MAP_PATH]
    for mfile in meas_files:
        try:
            measures = file_to_df(mfile)
            
            # Create sets of measure-end_use combinations from both sources
            if "Scout_end_use" in measures.columns:
                # For measure_map.tsv, use meas and Scout_end_use columns
                meas_enduse_in_map = set(
                    zip(measures.get("meas", pd.Series(dtype=str)), 
                        measures.get("Scout_end_use", pd.Series(dtype=str)))
                )
            else:
                # For envelope_map.tsv or other files, fall back to just meas
                meas_enduse_in_map = set(measures.get("meas", pd.Series(dtype=str)))
            
            # Create combinations from Scout data
            if "end_use" in annual_state_scout_df.columns:
                meas_enduse_in_scout = set(
                    zip(annual_state_scout_df.get("meas", pd.Series(dtype=str)), 
                        annual_state_scout_df.get("end_use", pd.Series(dtype=str)))
                )
            else:
                # Fallback to just meas if end_use column doesn't exist
                meas_enduse_in_scout = set(annual_state_scout_df.get("meas", pd.Series(dtype=str)))
            
            # Find missing combinations
            missing = meas_enduse_in_scout - meas_enduse_in_map
            
            if missing:
                n_missing = len(missing)
                print(f"WARNING: {n_missing} measure-end_use combinations from scout are missing in {mfile}.")
                for combo in missing:
                    if isinstance(combo, tuple):
                        print(f"  Measure: '{combo[0]}', End Use: '{combo[1]}'")
                    else:
                        print(f"  Measure: '{combo}'")
            else:
                print(f"PASSED: All measure-end_use combinations in scout are present in {mfile}.")
                
        except Exception as e:
            print(f"Error processing {mfile}: {e}")

# check that all packages in Scout json are in envelope_map.tsv
def check_missing_packages(scout_df: pd.DataFrame, cfg: Config):
    """
    Ensure all envelope package measures present in Scout json are defined in envelope_map.tsv.

    Logic:
    - Detect envelope-capable measures in Scout by presence of the metric
      "Efficient Energy Use, Measure-Envelope (MMBtu)".
    - Validate that each such 'meas' exists in envelope_map.tsv's 'meas' column.
    - Report any missing measures.
    """
    try:
        # Measures in Scout that require envelope mapping
        if "metric" not in scout_df.columns or "meas" not in scout_df.columns:
            print("Scout dataframe missing required columns for envelope check; skipping.")
            return

        env_metric = "Efficient Energy Use, Measure-Envelope (MMBtu)"
        # Only require mapping for measures that actually include the envelope metric
        # with a defined positive value
        scout_env_meas = set(
            scout_df.loc[
                (scout_df["metric"] == env_metric)
                & (scout_df["value"].notna())
                & (pd.to_numeric(scout_df["value"], errors="coerce").fillna(0) != 0),
                "meas"
            ].dropna().astype(str)
        )
        if not scout_env_meas:
            print("No envelope-package measures detected in Scout; nothing to validate.")
            return

        # Measures listed in envelope_map
        envelope_map_df = file_to_df(cfg.ENVELOPE_MAP_PATH)
        env_map_meas = set(envelope_map_df.get("meas", pd.Series(dtype=str)).dropna().astype(str))
        # Also accept matches against 'meas_separated' to avoid false positives
        if "meas_separated" in envelope_map_df.columns:
            env_map_meas |= set(envelope_map_df.get("meas_separated", pd.Series(dtype=str)).dropna().astype(str))

        missing = scout_env_meas - env_map_meas
        if missing:
            print("Missing envelope package measures in envelope_map.tsv:")
            for m in sorted(missing):
                print(f"  Measure: '{m}'")
            print("Warning: Some envelope package measures from Scout are missing in envelope_map.tsv.")
        else:
            print("All envelope package measures in Scout are present in envelope_map.tsv.")
    except Exception as e:
        print(f"Error during envelope packages check: {e}")


# check that all multipliers sum to 1
def test_multipliers(s3_client, athena_client, cfg: Config):
    sql_dir = "run_check"
    os.makedirs("diagnostics", exist_ok=True)

    # annual disaggregation multipliers sum to 1
    template = read_sql_file(f"{sql_dir}/test_multipliers_annual.sql", cfg)
    q = template.format(mult_com_annual=cfg.MULTIPLIERS_TABLES[0], mult_res_annual=cfg.MULTIPLIERS_TABLES[1])
    # print(q)
    df = execute_athena_query_to_df(s3_client, athena_client, q, cfg)
    out_csv = "./diagnostics/test_multipliers_annual.csv"
    if os.path.exists(out_csv):
        os.remove(out_csv)
    df.to_csv(out_csv, index=False)
    print(f"Saved {out_csv}")

    bad_group_ann = df.loc[((df['multiplier_sum'] > 1.01) | (df['multiplier_sum'] < 0.99) | (df['multiplier_sum'].isna()))]
    n_missing = len(bad_group_ann.index)
    if len(bad_group_ann.index) > 0:
        print(f"WARNING: {n_missing} multipliers in group_ann's do not sum to 1. Check {out_csv} for details.")
        print(bad_group_ann.head())
    else:
        print("PASSED: all group_ann's sum to 1.")

    # hourly disaggregation multipliers sum to 1
    hourly_test_files = ["test_multipliers_hourly_com.sql",
                        "test_multipliers_hourly_res.sql"]
    for sql_file in hourly_test_files:
        template = read_sql_file(f"{sql_dir}/{sql_file}", cfg)
        q = template.format(mult_com_hourly=cfg.MULTIPLIERS_TABLES[2], mult_res_hourly=cfg.MULTIPLIERS_TABLES[3])
        # print(q)
        df = execute_athena_query_to_df(s3_client, athena_client, q, cfg)
        out_csv = "./diagnostics/" + sql_file.split(".")[0] + ".csv"
        if os.path.exists(out_csv):
            os.remove(out_csv)
        df.to_csv(out_csv, index=False)

        bad_shape_ts = df.loc[((df['multiplier_sum'] > 1.01) | (df['multiplier_sum'] < 0.99) | (df['multiplier_sum'].isna()))]
        n_missing = len(bad_shape_ts.index)
        if len(bad_shape_ts.index) > 0:
            print(f"WARNING: {n_missing} shape_ts's do not sum to 1 in {sql_file}. Check {out_csv} for details.")
            print(bad_shape_ts.head())
        else:
            print(f"PASSED: all shape_ts's sum to 1 in {sql_file}.")

# check that all group_ann and shape_ts required for the scenarios are defined
def test_missing_mults(s3_client, athena_client, cfg: Config, sql_file):
    sql_dir = "run_check"
    years = cfg.YEARS
    turnovers = cfg.TURNOVERS
    disag_id = cfg.DISAG_ID

    os.makedirs("diagnostics", exist_ok=True)

    out_csv = f"./diagnostics/{sql_file.split('.')[0]}.csv"
    dfs = []
    template = read_sql_file(f"{sql_dir}/{sql_file}", cfg)

    for t in turnovers:
        for y in years:
            q = template.format(dest_bucket=cfg.BUCKET_NAME, turnover=t, year=y, disag_id=cfg.DISAG_ID, 
            mult_com_annual=cfg.MULTIPLIERS_TABLES[0], mult_res_annual=cfg.MULTIPLIERS_TABLES[1], 
            mult_com_hourly=cfg.MULTIPLIERS_TABLES[2], mult_res_hourly=cfg.MULTIPLIERS_TABLES[3]
            )
            df = execute_athena_query_to_df(s3_client, athena_client, q, cfg)

            dfs.append(df)

    final = pd.concat(dfs, ignore_index=True).drop_duplicates()
    if os.path.exists(out_csv):
        os.remove(out_csv)
    final.to_csv(out_csv, index=False)
    print(f"Saved {out_csv}")

    missing_mults = final[((final['mult_sum'] > 1.01) | (final['mult_sum'] < 0.99) | (final['mult_sum'].isna()))]
    n_missing = len(missing_mults.index)
    if n_missing > 0:
        print(f"WARNING: {n_missing} multipliers are missing or do not sum to 1 in {sql_file}.")
        print(missing_mults.head())
    else:
        print(f"PASSED: all multipliers are present and sum to 1 in {sql_file}.")

# check that county hourly results re-aggregate correctly
def test_county(s3_client, athena_client, cfg: Config):

    sql_dir = "run_check"
    years = cfg.YEARS
    turnovers = cfg.TURNOVERS
    disag_id = cfg.DISAG_ID
    years_sql = ", ".join(cfg.YEARS)

    os.makedirs("diagnostics", exist_ok=True)

    # Run every test query (each test file x scenario) concurrently, up to
    # cfg.ATHENA_MAX_WORKERS at a time, then check the results one test file at a time.
    sql_files = ["test_scout_disagg_fuel.sql","test_scout_disagg_enduse.sql"]
    meas_sql_file = "test_scout_disagg_meas.sql"
    jobs = []
    for sql_file in sql_files + [meas_sql_file]:
        template = read_sql_file(f"{sql_dir}/{sql_file}", cfg)
        for t in turnovers:
            q = template.format(dest_bucket=cfg.BUCKET_NAME, turnover=t, disag_id=disag_id, years=years_sql)
            jobs.append(((sql_file, t), lambda q=q: execute_athena_query_to_df(s3_client, athena_client, q, cfg)))
    results = run_jobs_concurrently(cfg, jobs)

    # test energy reaggregates to Scout results at end use and fuel level
    for sql_file in sql_files:
        out_csv = f"./diagnostics/{sql_file.split('.')[0]}.csv"
        dfs = [results[(sql_file, t)] for t in turnovers]

        final = pd.concat(dfs, ignore_index=True).drop_duplicates()
        if os.path.exists(out_csv):
            os.remove(out_csv)
        final.to_csv(out_csv, index=False)
        print(f"Saved {out_csv}")

        bad_aggregation = final.loc[
            ((final['per_diff_ann'] > 0.001) | 
            (final['per_diff_ann'] < -0.001) | 
            (final['bss_ann_kwh'].notna() & (final['scout_kwh'].isna())) | 
            (final['bss_ann_kwh'].isna() & (final['scout_kwh'] != 0)) |
            (final['per_diff_hr'] > 0.001) | 
            (final['per_diff_hr'] < -0.001) |
            (final['bss_hr_kwh'].notna() & (final['scout_kwh'].isna())) | 
            (final['bss_hr_kwh'].isna() & (final['scout_kwh'] != 0)))]
        n_bad = len(bad_aggregation.index)

        # Detect hourly-only NULLs: annual is present but hourly is missing — indicates a
        # per-year/sector county_hourly table was generated AFTER combine_countydata ran,
        # leaving long_county_hourly stale. Fix: drop long_county_hourly_{t}_{disag_id}
        # in Athena and re-run --combine_county.
        hr_null_only = final.loc[
            final['bss_ann_kwh'].notna() & final['bss_hr_kwh'].isna() & final['scout_kwh'].notna()
        ]
        if not hr_null_only.empty:
            stale = hr_null_only.groupby(['turnover','sector','year']).size().reset_index(name='n')
            print(f"  NOTE: {len(hr_null_only)} rows have annual data but NULL hourly — "
                  f"long_county_hourly combined table may be stale for:")
            for _, row in stale.iterrows():
                print(f"    turnover={row['turnover']} sector={row['sector']} year={row['year']} ({row['n']} rows)")
            print(f"  Fix: DROP TABLE long_county_hourly_<turnover>_{disag_id} in Athena, then re-run --combine_county")

        if n_bad > 0:
            print(f"FAILED: {n_bad} re-aggregations are off by more than 0.1% in {sql_file}. Check {out_csv} for details.")
            print(bad_aggregation.head())
        else:
            print(f"PASSED: all re-aggregations are within 0.1% of Scout results in {sql_file}.")


    # test energy reaggregates to Scout results at the measure level
    sql_file = meas_sql_file
    out_csv = f"./diagnostics/{sql_file.split('.')[0]}.csv"
    dfs = [results[(sql_file, t)].sort_values(by=["turnover"], ascending=[True]) for t in turnovers]

    final = pd.concat(dfs, ignore_index=True).drop_duplicates()

    if os.path.exists(out_csv):
        os.remove(out_csv)
    final.to_csv(out_csv, index=False)
    print(f"Saved {out_csv}")

    bad_aggregation = final.loc[
        ((final['per_diff_ann'] > 0.001) | 
        (final['per_diff_ann'] < -0.001) | 
        (final['bss_ann_kwh'].notna() & (final['scout_kwh'].isna())) | 
        (final['bss_ann_kwh'].isna() & (final['scout_kwh'] != 0)))]
    n_bad = len(bad_aggregation.index)
    if n_bad > 0:
        print(f"WARNING: {n_bad} re-aggregations are off by more than 0.1% in {sql_file}. Check {out_csv} for details.")
        print(bad_aggregation.head())
    else:
        print(f"PASSED: all re-aggregations are within 0.1% of Scout results in {sql_file}.")

# ----------------------------
# CLI & main entry
# ----------------------------

def _git_info():
    """Return (commit, dirty) for the repo, or (None, None) if git is unavailable."""
    import subprocess
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                                    capture_output=True, text=True, check=True).stdout.strip())
        return commit, dirty
    except Exception:
        return None, None


def write_run_manifest(s3_client, cfg: Config, steps):
    """Append a record of this run to s3://{BUCKET_NAME}/{DISAG_ID}/run_manifest.json.

    The manifest records which database/bucket, inputs, scenarios, and code version
    produced the tables for a DISAG_ID, so that information doesn't depend on what is
    currently set in Config. Failures here only print a warning and never stop a run.
    """
    key = f"{cfg.DISAG_ID}/run_manifest.json"
    try:
        try:
            obj = s3_client.get_object(Bucket=cfg.BUCKET_NAME, Key=key)
            manifest = json.loads(obj["Body"].read())
        except s3_client.exceptions.NoSuchKey:
            manifest = {"disag_id": cfg.DISAG_ID, "runs": []}

        commit, dirty = _git_info()
        manifest["runs"].append({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "steps": steps,
            "database": cfg.DATABASE_NAME,
            "bucket": cfg.BUCKET_NAME,
            "dest_bucket": cfg.DEST_BUCKET,
            "publish_version": cfg.PUBLISH_VERSION,
            "version_id": cfg.VERSION_ID,
            "disag_id": cfg.DISAG_ID,
            "scout_in_json": cfg.SCOUT_IN_JSON,
            "scout_run_date": cfg.SCOUT_RUN_DATE,
            "turnovers": cfg.TURNOVERS,
            "calib_turnover": cfg.CALIB_TURNOVER,
            "years": cfg.YEARS,
            "n_states": len(cfg.US_STATES),
            "weather": cfg.WEATHER,
            "git_commit": commit,
            "git_dirty": dirty,
        })
        s3_client.put_object(Bucket=cfg.BUCKET_NAME, Key=key,
                             Body=json.dumps(manifest, indent=2).encode("utf-8"),
                             ContentType="application/json")
        print(f"Run recorded in s3://{cfg.BUCKET_NAME}/{key}")
    except Exception as exc:
        print(f"WARNING: could not write run manifest s3://{cfg.BUCKET_NAME}/{key}: {exc}")


def main(opts):
    cfg = Config()
    print(f"Athena database: {cfg.DATABASE_NAME} | bucket: {cfg.BUCKET_NAME} | DISAG_ID: {cfg.DISAG_ID}")
    if opts.max_workers:
        cfg.ATHENA_MAX_WORKERS = opts.max_workers
    if opts.turnovers:
        cfg.TURNOVERS = list(dict.fromkeys(opts.turnovers))
        print(f"Limited to scenarios: {', '.join(cfg.TURNOVERS)}")

    if opts.create_json:
        convert_csv_folder_to_json("csv_raw", cfg.JSON_PATH)

    # calculate disaggregation multipliers
    if opts.gen_mults:
        s3, athena = get_boto3_clients()
        s3_create_table_from_tsv(s3, athena, cfg.MEAS_MAP_PATH, cfg)
        s3_create_tables_from_csvdir(s3, athena, cfg)
        gen_multipliers(s3, athena, cfg, force=opts.force, sectors=opts.sectors)
        test_multipliers(s3, athena, cfg)

    # process and upload Scout results
    if opts.gen_scoutdata:
        s3, athena = get_boto3_clients()
        gen_scoutdata(s3, athena, cfg)
        run_r_script("annual_graphs.R")

    # disaggregate to county hourly; one table per sector, year, scenario combination
    if opts.gen_county:
        s3, athena = get_boto3_clients()
        gen_countydata(s3, athena, cfg, force=opts.force, sectors=opts.sectors)

    # annual disaggregation + diagnostics only (fast; run this first to sanity-check
    # before kicking off the slow --gen_county_hourly run)
    if opts.gen_county_annual:
        s3, athena = get_boto3_clients()
        gen_countydata_annual(s3, athena, cfg, force=opts.force, sectors=opts.sectors)

    # hourly disaggregation only (assumes annual tables already exist)
    if opts.gen_county_hourly:
        s3, athena = get_boto3_clients()
        gen_countydata_hourly(s3, athena, cfg, force=opts.force, sectors=opts.sectors)

    # calculate calibration multipliers
    if opts.calibrate:
        s3, athena = get_boto3_clients()
        TURNOVERS_backup = cfg.TURNOVERS
        YEARS_backup = cfg.YEARS
        # v2 aeo.json only reports 2026-2050 (even years); aeo_cal.json has 2020-2050
        cfg.TURNOVERS = [cfg.CALIB_TURNOVER]

        # Calibration multipliers are calculated from 2020-2024 subset
        cfg.YEARS = [str(i) for i in range(2020, 2025)]
        
        gen_scoutdata(s3, athena, cfg)
        # might need to run --gen_mults to generate disaggregation multipliers if mapping changed
        gen_countydata(s3, athena, cfg)
        combine_countydata(s3, athena, cfg)
        
        # Calibration multipliers are calculated from historical subset (2020-2024 only)
        get_csv_for_calibration(s3, athena, cfg)
        calc_calibration_multipliers(cfg)
        run_r_script("calibration graphs.R")
        cfg.TURNOVERS = TURNOVERS_backup
        cfg.YEARS = YEARS_backup

    # combine tables from gen_county into one long table per scenario
    if opts.combine_county:
        s3, athena = get_boto3_clients()
        combine_countydata(s3, athena, cfg, force=opts.force)
        test_county(s3, athena, cfg)

    # download required csvs, create county and hourly graphs
    if opts.gen_hourlyviz:
        s3, athena = get_boto3_clients()
        get_csvs_for_R(s3, athena, cfg)
        # run_r_script("county and hourly graphs.R")


    if opts.convert_wide:
        s3, athena = get_boto3_clients()
        convert_countyhourly_long_to_wide(s3, athena, cfg, force=opts.force)
        convert_scout_long_to_wide(s3, athena, cfg, force=opts.force)

    if opts.gen_countyall:
        s3, athena = get_boto3_clients()
        gen_scoutdata(s3, athena, cfg)
        run_r_script("annual_graphs.R")
        # if mapping changed (line measure_map.tsv), need to run --gen_mults to generate disaggregation multipliers
        gen_countydata(s3, athena, cfg, force=opts.force, sectors=opts.sectors)
        combine_countydata(s3, athena, cfg, force=opts.force)
        test_county(s3, athena, cfg)
        get_csvs_for_R(s3, athena, cfg)
        run_r_script("county and hourly graphs.R")

    if opts.bssbucket_insert:
        s3, athena = get_boto3_clients()
        bssbucket_insert(s3, athena, cfg, force=opts.force)

    if opts.iefbucket_parquetmerge:
        s3, athena = get_boto3_clients()
        s3_bucket = "bss-ief-bucket"
        # Insert and merge (IEF)
        bssiefbucket_insert(athena, cfg)
        bssiefbucket_parquetmerge(s3, cfg)

    if opts.bssbucket_parquetmerge:
        s3, athena = get_boto3_clients()
        # Insert and merge (BSS)
        bssbucket_insert(s3, athena, cfg, force=opts.force)
        bssbucket_parquetmerge(s3, cfg)
        merge_and_replace_folders(s3, 'bss-workflow', f"{cfg.PUBLISH_VERSION}/annual_results/")
        bssbucket_parquet_scout(s3, athena, cfg)

    if opts.run_test:
        s3, athena = get_boto3_clients()
        test_county(s3, athena, cfg)
        test_multipliers(s3, athena, cfg)

    if opts.county_partition_mults:
        _, athena = get_boto3_clients()
        county_partition_multipliers(athena, cfg)

    if opts.gen_state_monthly_cal:
        s3, athena = get_boto3_clients()
        generate_state_monthly_for_cal(s3, athena, cfg)

    # record which steps ran with which settings (skipped for the local-only --create_json)
    steps = [name for name, val in vars(opts).items()
             if val is True and name not in ("force", "create_json")]
    if steps:
        if opts.force:
            steps.append("force")
        s3, _ = get_boto3_clients()
        write_run_manifest(s3, cfg, steps)


if __name__ == "__main__":
    start_time = time.time()

    parser = ArgumentParser()
    parser.add_argument("--create_json", action="store_true", help="Create json/input.json from CSV files in csv_raw/")
    parser.add_argument("--gen_scoutdata", action="store_true", help="Process and upload Scout data")
    parser.add_argument("--gen_mults", action="store_true", help="Generate disaggregation multipliers from BuildStock")
    parser.add_argument("--sectors", nargs="+", choices=["res", "com"], default=["res", "com"],
                         help="Limit --gen_mults/--gen_county/--gen_county_annual/--gen_county_hourly/--gen_countyall "
                              "to the given sector(s) (default: both). Useful for re-running just the sector that failed.")
    parser.add_argument("--turnovers", nargs="+", choices=Config.ALL_TURNOVERS, default=None, metavar="SCENARIO",
                         help="Limit the run to the given scenario(s) (default: all in Config.TURNOVERS), e.g. to re-run one "
                              "corrected scenario. --convert_wide still builds the wide Scout annual tables from all "
                              "scenarios; --calibrate ignores this option.")
    parser.add_argument("--gen_county", action="store_true", help="Generate county data (annual + diagnostics, then hourly)")
    parser.add_argument("--gen_county_annual", action="store_true", help="Generate county annual data and run disaggregation diagnostics (fast; run before --gen_county_hourly)")
    parser.add_argument("--gen_county_hourly", action="store_true", help="Generate county hourly data (assumes annual tables already exist; slow)")
    parser.add_argument("--force", action="store_true", help="Drop and clean S3 before regenerating (use with --gen_mults, --gen_county, --gen_county_annual, --gen_county_hourly, --combine_county, --convert_wide, --bssbucket_insert, --bssbucket_parquetmerge, or --gen_countyall)")
    parser.add_argument("--calibrate", action="store_true", help="Generate calibration multipliers and apply to existing county hourly tables")
    parser.add_argument("--combine_county", action="store_true", help="Combine county hourly tables")
    parser.add_argument("--gen_hourlyviz", action="store_true", help="Generate hourly visualizations")
    parser.add_argument("--convert_wide", action="store_true", help="Convert to wide format for publication")
    parser.add_argument("--gen_countyall", action="store_true", help="Process Scout data and disaggregate")
    parser.add_argument("--gen_state_monthly_cal", action="store_true", help="Generate State Monthly Calibration Data")
    parser.add_argument("--bssbucket_insert", action="store_true", help="Populate into bss-workflow")
    parser.add_argument("--bssbucket_parquetmerge", action="store_true", help="Populate + merge parquet under bss bucket")
    parser.add_argument("--iefbucket_parquetmerge", action="store_true", help="Populate + merge parquet under ief bucket")
    parser.add_argument("--run_test", action="store_true", help="Run diagnostics")
    parser.add_argument("--county_partition_mults", action="store_true", help="Partition multipliers by county")
    
    parser.add_argument("--max_workers", type=int, default=None, help="Max concurrent Athena queries (default: Config.ATHENA_MAX_WORKERS)")
    opts = parser.parse_args()
    main(opts)

    hours, rem = divmod(time.time() - start_time, 3600)
    minutes, seconds = divmod(rem, 60)
    print("--- Overall Runtime: %s (HH:MM:SS.mm) ---" %
          "{:0>2}:{:0>2}:{:05.2f}".format(int(hours), int(minutes), seconds))
