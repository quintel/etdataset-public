"""
Emissieregistratie (ER) data export handling.

Source handling for the **Dutch regional (municipal) datasets** pipeline
(emissions_processing_pipeline_dutch_regional_datasets.ipynb). The ER data
export is an Excel file with GHG emissions in kg CO2-eq per municipality,
emission cause (Emissieoorzaak) and gas (Stof), for the base year (1990)
and the analysis year.

Provides functions to:
- convert the relevant export sheet ("Emissies CO₂-Eq") to CSV
- load and sanity-check the exported CSV
- create and load the CRT ↔ Emissieregistratie mapping CSV
"""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pandas as pd

from ..config import ER_REQUIRED_COLUMNS, ER_SOURCE_UNIT


def normalize_sheet_name(name: str) -> str:
    """Normalize a sheet name for flexible matching (subscript ₂ → 2, case, spaces)."""
    return name.replace("₂", "2").strip().lower()


def convert_export_sheet_to_csv(
    xlsx_path: Path, sheet_name: str, csv_path: Path
) -> tuple[str, int]:
    """
    Convert one sheet of the ER data export Excel to CSV.

    The sheet name is matched flexibly because the actual sheet name uses a
    subscript character ("Emissies CO₂-Eq").

    Args:
        xlsx_path: Path to the ER data export Excel file
        sheet_name: Sheet to convert (e.g. "Emissies CO2-Eq")
        csv_path: Output CSV path

    Returns:
        Tuple of (actual sheet name, number of data rows written)
    """
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    target = normalize_sheet_name(sheet_name)
    matches = [s for s in wb.sheetnames if normalize_sheet_name(s) == target]
    if not matches:
        raise ValueError(f"Sheet '{sheet_name}' not found. Available sheets: {wb.sheetnames}")

    ws = wb[matches[0]]
    n_rows = 0
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for row in ws.iter_rows(values_only=True):
            writer.writerow(row)
            n_rows += 1
    wb.close()

    return matches[0], n_rows - 1


def load_export_csv(csv_path: Path, years: list[int]) -> tuple[pd.DataFrame, list[str]]:
    """
    Load the converted ER export CSV with basic sanity checks.

    Hard errors (raise): missing required columns, unexpected units,
    missing required years.
    Soft issues (returned as warnings): extra years (filtered out),
    non-municipal rows (filtered out).

    Args:
        csv_path: Path to the converted ER export CSV
        years: Required years (base year and analysis year)

    Returns:
        Tuple of (source DataFrame, list of warning messages)
    """
    warns: list[str] = []
    df = pd.read_csv(csv_path, dtype={"Code_gebied": str})

    missing_cols = [c for c in ER_REQUIRED_COLUMNS if c not in df.columns]
    if missing_cols:
        raise ValueError(f"Source file misses required columns: {missing_cols}")

    # Unit spelling varies between export vintages ("kg CO2-eq" vs "kg CO₂-eq"),
    # so normalize the subscript before checking.
    units = df["Eenheid"].unique()
    if {str(u).replace("₂", "2") for u in units} != {ER_SOURCE_UNIT}:
        raise ValueError(f"Unexpected units in source file: {units}")
    if set(units) != {ER_SOURCE_UNIT}:
        warns.append(f"Multiple unit spellings in source file (treated as equal): {sorted(units)}")

    source_years = set(df["Jaar"].unique())
    if not set(years).issubset(source_years):
        raise ValueError(f"Source file misses required years {years}; found {sorted(source_years)}")
    if source_years - set(years):
        warns.append(f"Source contains extra years {sorted(source_years - set(years))} — these are ignored")
        df = df[df["Jaar"].isin(years)]

    if "Gebiedsindeling" in df.columns:
        non_gemeente = df[df["Gebiedsindeling"] != "Gemeente"]
        if not non_gemeente.empty:
            warns.append(f"Dropping {len(non_gemeente)} rows with Gebiedsindeling ≠ 'Gemeente'")
            df = df[df["Gebiedsindeling"] == "Gemeente"]

    return df, warns


#: Source columns required for the CRT ↔ ER mapping, and their output names
_MAPPING_COLUMN_RENAMES = {
    "CRT code": "crt_code",
    "Emissieoorzaak": "er_emissieoorzaak",
    "Gasnaam": "er_gasnaam",
}


def create_crt_er_mapping_csv(xlsx_path: Path, csv_path: Path) -> tuple[str, int]:
    """
    Create the CRT ↔ Emissieregistratie mapping CSV from the mapping Excel.

    The sheet is detected by its columns: the first sheet containing
    "CRT code", "Emissieoorzaak" and "Gasnaam" is used (preferring "Mapping"
    when it qualifies). This keeps the pipeline working when the workbook
    layout changes, e.g. when the full mapping lives in "Compleet overzicht".
    Columns are renamed to (crt_code, er_emissieoorzaak, er_gasnaam).

    Args:
        xlsx_path: Path to CRT_Emissieregistratie_mapping.xlsx
        csv_path: Output CSV path

    Returns:
        Tuple of (sheet name used, number of mapping rows written)
    """
    required = list(_MAPPING_COLUMN_RENAMES)
    sheets = pd.read_excel(xlsx_path, sheet_name=None)

    candidates = [name for name, df in sheets.items() if set(required).issubset(df.columns)]
    if not candidates:
        raise ValueError(
            f"No sheet in {xlsx_path.name} contains the required columns {required}. "
            f"Available sheets: {list(sheets)}"
        )
    sheet = "Mapping" if "Mapping" in candidates else candidates[0]

    mapping = sheets[sheet].rename(columns=_MAPPING_COLUMN_RENAMES)
    expected_cols = list(_MAPPING_COLUMN_RENAMES.values())
    mapping = mapping[expected_cols].dropna(how="all")
    for col in expected_cols:
        mapping[col] = mapping[col].astype(str).str.strip()

    mapping.to_csv(csv_path, index=False)
    return sheet, len(mapping)


def load_crt_er_mapping(csv_path: Path) -> pd.DataFrame:
    """
    Load the CRT ↔ Emissieregistratie mapping CSV.

    Raises when a (er_emissieoorzaak, er_gasnaam) pair maps to more than one
    CRT code, since that would double-count emissions in the mapping step.

    Args:
        csv_path: Path to crt_emissieregistratie_mapping.csv

    Returns:
        Mapping DataFrame (crt_code, er_emissieoorzaak, er_gasnaam)
    """
    mapping = pd.read_csv(csv_path)
    mapping["crt_code"] = mapping["crt_code"].astype(str).str.strip()

    dup_pairs = mapping.duplicated(subset=["er_emissieoorzaak", "er_gasnaam"])
    if dup_pairs.any():
        raise ValueError(
            f"Mapping contains {dup_pairs.sum()} duplicate (er_emissieoorzaak, er_gasnaam) pairs:\n"
            f"{mapping[dup_pairs].to_string()}"
        )

    return mapping
