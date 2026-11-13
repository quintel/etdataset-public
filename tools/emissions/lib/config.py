"""
Configuration and constants for emissions processing pipeline.

Centralizes dataset loading, routing, and all pipeline constants.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

# ── GWP Constants ─────────────────────────────────────────────────────────────
# IPCC AR5 GWP100 values
GWP_AR5_CH4 = 28
GWP_AR5_N2O = 265

# Conversion factor for Gg to kg
GG_TO_KG = 10**6

# ── Category Depth Filter ─────────────────────────────────────────────────────
# Keep sectors up to and including the 4-dot level (e.g. 1.A.2.g.vii).
# Anything deeper (e.g. 1.B.1.a.i.1 = 5 dots) is dropped.
MAX_CATEGORY_DEPTH = 4

# ── Output Column Names ───────────────────────────────────────────────────────
COL_OUT_CODE = "crt_code"
COL_OUT_CATEGORY = "crt_category"
COL_OUT_UNIT = "unit"
COL_OUT_CO2 = "co2"
COL_OUT_OTHER = "other_ghg"
COL_OUT_TOTAL = "total_ghg"

# ── Verification / Validation Constants ───────────────────────────────────────
REQUIRED_CODES = {
    "1",
    "2",
    "3",
    "4",
    "5",
}  # top-level CRT sectors every file must contain

# ── Mobile Machinery Reallocation ─────────────────────────────────────────────
# NL mobile machinery reallocation codes
# Maps each CRT source code to the ancestor codes
MOBILE_MACHINERY_CRT_CODES = {
    "1.A.2.g.vii": [
        "1.A.2.g",
        "1.A.2",
    ],  # Manufacturing industries — Off-road vehicles and other machinery
    "1.A.4.a.ii": [
        "1.A.4.a",
        "1.A.4",
    ],  # Commercial/institutional — Off-road vehicles and other machinery
    "1.A.4.b.ii": [
        "1.A.4.b",
        "1.A.4",
    ],  # Residential — Off-road vehicles and other machinery
    "1.A.4.c.ii": [
        "1.A.4.c",
        "1.A.4",
    ],  # Agriculture — Off-road vehicles and other machinery
    "1.A.5.b": ["1.A.5"],  # Other — Mobile
}

# CRT codes where mobile machinery should be reallocated to
MOBILE_MACHINERY_REALLOCATION_CODE = "1.A.3.b"
MOBILE_MACHINERY_CHILD_CODE = "1.A.3.b.iii"

# CRT code fishing
FISHING_CRT_CODE = "1.A.4.c.iii"

# ── Validation Constants ──────────────────────────────────────────────────────
# Minimum rows expected per output file
VALIDATION_MIN_ROWS = 10

# Sectors excluded from the negative-value check (LULUCF and Waste)
EXCLUDED_NEGATIVE_SECTORS = ("4", "5")

# Floating-point arithmetic can produce -0.0 values that are semantically zero.
# Threshold used so these are not flagged; values above this threshold are treated as zero/non-negative.
NEGATIVE_THRESHOLD = -0.01  # Gg CO2

# Sub-sector mismatch tolerance;
# Used for validation of sub-sectors sums vs parent sector totals.
SUBSECTOR_MISMATCH_TOLERANCE = 0.001

# Flag if analysis year / 1990 for CRT 1 CO2 ratio exceeds this value
MAX_YEAR_RATIO = 3.0

# ── Regex Patterns ────────────────────────────────────────────────────────────
# Pattern for standard CRT category codes (start with sector digit 1–5)
CRT_CODE_RE = re.compile(r"^[1-5]")

# ── International Bunker Fixes ────────────────────────────────────────────────
# CRT codes for international bunker categories (UNFCCC API returns these without prefixes)
INTERNATIONAL_CRT_CODE_FIXES = {
    "International Bunkers": "1.D.1",
    "International Aviation": "1.D.1.a",
    "International Navigation": "1.D.1.b",
}

# ── Dutch Regional Datasets (Emissieregistratie) ──────────────────────────────
# Constants below are specific to the Dutch regional (municipal) pipeline:
# emissions_processing_pipeline_dutch_regional_datasets.ipynb

# Unit conversion: ER source values are in kg CO2-eq, outputs in kton CO2-eq
KG_TO_KTON = 1e-6

# Output unit label (matches ETMMapper output)
UNIT_KTON_CO2_EQ = "kton CO2-eq"

# ER source file conventions
ER_SOURCE_UNIT = "kg CO2-eq"
ER_CO2_GAS = "Koolstofdioxide"
ER_REQUIRED_COLUMNS = ["Stof", "Code_gebied", "Gebied", "Emissieoorzaak", "Jaar", "Emissie", "Eenheid"]

# Columns of the per-municipality intermediate_emissions.csv
ER_INTERMEDIATE_COLUMNS = ["crt_code", "er_emissieoorzaak", "year", "co2", "other_ghg", "total_ghg", "unit"]

# Tolerance for totals validations (kton CO2-eq)
ER_TOTALS_TOLERANCE_KTON = 0.001

# CRT codes that are deliberately not mapped to ETM sectors
# (out_of_scope: e.g. North Sea shipping on the NCP)
ER_EXPECTED_DROPPED_CODES = {"out_of_scope"}

# ── Output Paths ──────────────────────────────────────────────────────────────
# Single definition of the emissions output layout, shared by writers and notebooks.

EMISSIONS_SUBDIR = "15_emissions"
FINAL_FILENAME = "emissions.csv"


def emissions_dir(data_dir: Path, dataset: str, analysis_year: int) -> Path:
    """Return data/{dataset}/{analysis_year}/15_emissions for a dataset."""
    return data_dir / folder_name(dataset) / str(analysis_year) / EMISSIONS_SUBDIR


def final_path(data_dir: Path, dataset: str, analysis_year: int) -> Path:
    """Return the emissions.csv path for a dataset."""
    return emissions_dir(data_dir, dataset, analysis_year) / FINAL_FILENAME

# ── Dataset Loading ───────────────────────────────────────────────────────────


def load_datasets(config_path: Path) -> pd.DataFrame:
    """
    Load dataset configuration CSV.

    Args:
        config_path: Path to config_country_datasets.csv

    Returns:
        DataFrame with columns: dataset, name, analysis_year, unfccc_code
    """
    df = pd.read_csv(config_path)
    df.columns = df.columns.str.strip()
    df["analysis_year"] = df["analysis_year"].astype(int)
    return df


def load_dutch_municipal_datasets(
    etsource_datasets_dir: Path, config_path: Path, analysis_year: int
) -> tuple[pd.DataFrame, bool]:
    """
    Load the Dutch municipal dataset configuration.

    Used by the Dutch regional pipeline. When the ETSource repository is
    available, the configuration is rebuilt from all dataset folders starting
    with 'GM' and saved to config_path (so the pipeline can also run from the
    committed CSV without an ETSource checkout). The 4-digit CBS municipality
    code in the dataset name (GM0014_groningen → 0014) links a dataset to
    Code_gebied in the ER source data.

    Args:
        etsource_datasets_dir: Path to etsource/datasets
        config_path: Path to config_dutch_municipal_datasets.csv
        analysis_year: Analysis year to record in the configuration

    Returns:
        Tuple of (DataFrame with columns dataset, geo_code, name,
        analysis_year; bool whether the config was refreshed from ETSource)
    """
    if etsource_datasets_dir.exists():
        gm_dirs = sorted(
            p.name for p in etsource_datasets_dir.iterdir() if p.is_dir() and p.name.startswith("GM")
        )
        df = pd.DataFrame({"dataset": gm_dirs})
        df["geo_code"] = df["dataset"].str[2:6]
        df["name"] = df["dataset"].str[7:]
        df["analysis_year"] = analysis_year
        df.to_csv(config_path, index=False)
        refreshed = True
    else:
        df = pd.read_csv(config_path, dtype={"geo_code": str})
        refreshed = False

    if not df["geo_code"].is_unique:
        dups = df[df["geo_code"].duplicated(keep=False)]
        raise ValueError(f"Duplicate geo codes in municipal config:\n{dups.to_string()}")

    return df, refreshed


def build_processing_overview(
    municipal_config: pd.DataFrame,
    province_datasets: pd.DataFrame,
    res_datasets: pd.DataFrame,
    agg_config: pd.DataFrame,
    special_cases: list[dict],
    analysis_year: int,
    run_datasets: list | None = None,
) -> pd.DataFrame:
    """
    Build the processing overview for the Dutch regional pipeline.

    Combines municipalities, provinces, RES regions and special cases into
    one table with, per dataset: its kind, code, analysis year and the CBS
    codes of its (member) municipalities. All pipeline steps loop over this
    table, so every dataset goes through the same chain.

    Args:
        municipal_config: Municipal datasets (dataset, geo_code)
        province_datasets: Scanned PV datasets (dataset, code, name)
        res_datasets: Scanned ES datasets (dataset, code, name)
        agg_config: Municipality → province / RES region assignment
        special_cases: Aggregated datasets with a different analysis year,
            e.g. [{"dataset": ..., "code_column": ..., "code": ..., "analysis_year": ...}]
        analysis_year: Default analysis year
        run_datasets: Optional selection of dataset names and/or codes

    Returns:
        DataFrame with columns dataset, kind, code, analysis_year, geo_codes
    """
    records = []
    for row in municipal_config.itertuples():
        records.append({
            "dataset": row.dataset, "kind": "municipality", "code": "GM" + str(row.geo_code),
            "analysis_year": analysis_year, "geo_codes": [str(row.geo_code)],
        })

    for group_datasets, code_column, kind in [
        (province_datasets, "province_code", "province"),
        (res_datasets, "res_code", "res_region"),
    ]:
        for row in group_datasets.itertuples():
            members = agg_config.loc[agg_config[code_column] == row.code, "gm_code"].str[2:].tolist()
            records.append({
                "dataset": row.dataset, "kind": kind, "code": row.code,
                "analysis_year": analysis_year, "geo_codes": members,
            })

    for case in special_cases:
        members = agg_config.loc[agg_config[case["code_column"]] == case["code"], "gm_code"].str[2:].tolist()
        records.append({
            "dataset": case["dataset"], "kind": "special", "code": case["code"],
            "analysis_year": case["analysis_year"], "geo_codes": members,
        })

    processing_df = pd.DataFrame(records)

    if run_datasets is not None:
        selected = processing_df["dataset"].isin(run_datasets) | processing_df["code"].isin(run_datasets)
        processing_df = processing_df[selected].reset_index(drop=True)
        if processing_df.empty:
            raise ValueError("No datasets selected — check RUN_DATASETS")

    return processing_df


def processing_lookups(
    processing_df: pd.DataFrame, base_year: int
) -> tuple[dict, dict, list[int]]:
    """
    Derive the lookups used throughout the Dutch regional pipeline.

    Args:
        processing_df: Output of build_processing_overview
        base_year: Base year (1990)

    Returns:
        Tuple of (members_by_dataset, years_by_dataset, all years to process)
    """
    members_by_dataset = dict(zip(processing_df["dataset"], processing_df["geo_codes"]))
    years_by_dataset = {
        row.dataset: [base_year, int(row.analysis_year)] for row in processing_df.itertuples()
    }
    years_all = sorted({base_year} | set(processing_df["analysis_year"].astype(int)))
    return members_by_dataset, years_by_dataset, years_all


def folder_name(dataset: str) -> str:
    """Return the data folder for a dataset (NL variants share the 'nl' folder)."""
    return "nl" if dataset.startswith("nl") else dataset
