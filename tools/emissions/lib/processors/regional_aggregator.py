"""
Configuration for aggregated Dutch regional datasets (provinces, RES regions).

Used by emissions_processing_pipeline_dutch_regional_datasets.ipynb.

Provinces (PV) and RES regions (ES) in ETSource are aggregations of
municipalities. They go through the same processing chain as the municipal
datasets, using the pooled ER source rows of their member municipalities.
The municipality → province / RES region assignment comes from the CBS
"Gebieden in Nederland" overview (see
pipelines/config/CBS Gebieden in Nederland 2023 - ETM version.csv), which is
converted to a plain configuration CSV in tools/emissions/input.

This module provides the configuration side: creating/loading the
municipality → group assignment and scanning the PV/ES dataset folders in
ETSource.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

#: CBS source columns → configuration CSV columns
CBS_COLUMN_RENAMES = {
    "Codes en namen van gemeenten|Code": "gm_code",
    "Codes en namen van gemeenten|Naam": "gm_name",
    "Lokaliseringen van gemeenten|Provincies|Code": "province_code",
    "Lokaliseringen van gemeenten|Provincies|Naam": "province_name",
    "Lokaliseringen van gemeenten|Regionale Energiestrategie regio’s|Code": "res_code",
    "Lokaliseringen van gemeenten|Regionale Energiestrategie regio’s|Naam": "res_name",
}

#: Pattern for aggregated dataset folders in ETSource: PV20_groningen, ES01_groningen
#: (excludes e.g. ES_spain and the PV27_2022_noord_holland year variant)
GROUP_DATASET_RE = re.compile(r"^(?P<code>(PV|ES)\d{2})_(?P<name>[a-z].*)$")


def create_aggregation_config_csv(cbs_csv_path: Path, out_csv_path: Path) -> int:
    """
    Create the municipal aggregation configuration CSV from the CBS overview.

    Args:
        cbs_csv_path: Path to the CBS "Gebieden in Nederland" CSV
        out_csv_path: Output CSV path (config_dutch_regional_aggregations.csv)

    Returns:
        Number of municipality rows written
    """
    cbs = pd.read_csv(cbs_csv_path)
    missing = [c for c in CBS_COLUMN_RENAMES if c not in cbs.columns]
    if missing:
        raise ValueError(f"CBS file misses expected columns: {missing}")

    config = cbs.rename(columns=CBS_COLUMN_RENAMES)[list(CBS_COLUMN_RENAMES.values())]
    for col in config.columns:
        config[col] = config[col].astype(str).str.strip()

    config = config.sort_values("gm_code").reset_index(drop=True)
    config.to_csv(out_csv_path, index=False)
    return len(config)


def load_aggregation_config(csv_path: Path) -> pd.DataFrame:
    """
    Load the aggregation configuration CSV.

    Raises when a municipality occurs more than once (each municipality must
    belong to exactly one province and one RES region).

    Returns:
        DataFrame with columns gm_code, gm_name, province_code, province_name,
        res_code, res_name
    """
    config = pd.read_csv(csv_path)
    if not config["gm_code"].is_unique:
        dups = config[config["gm_code"].duplicated(keep=False)]
        raise ValueError(f"Duplicate municipalities in aggregation config:\n{dups.to_string()}")
    return config


def scan_group_datasets(etsource_datasets_dir: Path, prefix: str) -> tuple[pd.DataFrame, list[str]]:
    """
    Scan ETSource for aggregated dataset folders (provinces or RES regions).

    Folders must match e.g. PV20_groningen / ES01_groningen. Non-matching
    folders with the same prefix (e.g. ES_spain, PV27_2022_noord_holland) are
    skipped with a warning; year variants are handled as special cases in the
    pipeline.

    Args:
        etsource_datasets_dir: Path to etsource/datasets
        prefix: "PV" (provinces) or "ES" (RES regions)

    Returns:
        Tuple of (DataFrame with columns dataset, code, name; warning lines)
    """
    rows: list[dict] = []
    warns: list[str] = []
    for p in sorted(etsource_datasets_dir.iterdir()):
        if not p.is_dir() or not p.name.startswith(prefix):
            continue
        match = GROUP_DATASET_RE.match(p.name)
        if match is None or not match.group("code").startswith(prefix):
            warns.append(f"Skipping non-standard {prefix} dataset folder: {p.name}")
            continue
        rows.append({"dataset": p.name, "code": match.group("code"), "name": match.group("name")})

    df = pd.DataFrame(rows, columns=["dataset", "code", "name"])
    if not df.empty and not df["code"].is_unique:
        dups = df[df["code"].duplicated(keep=False)]
        raise ValueError(f"Duplicate {prefix} codes in ETSource:\n{dups.to_string()}")
    return df, warns
