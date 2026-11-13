"""
Emissieregistratie → CRT mapping for Dutch regional datasets.

Used by emissions_processing_pipeline_dutch_regional_datasets.ipynb.

Maps ER source rows (Emissieoorzaak + gas) to CRT categories using the
CRT ↔ Emissieregistratie mapping, builds per-municipality intermediate
emissions (kton CO2-eq), and applies the mobile machinery reallocation.

Note on data shape: unlike CRT inventory data (country pipeline), the
ER-mapped data is *disjoint per CRT code* — a parent code and its children
hold different emission causes, so there are no hierarchical (sub)totals.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import (
    ER_CO2_GAS,
    ER_INTERMEDIATE_COLUMNS,
    KG_TO_KTON,
    MOBILE_MACHINERY_CRT_CODES,
    MOBILE_MACHINERY_CHILD_CODE,
    UNIT_KTON_CO2_EQ,
)


def map_er_to_crt(
    er_df: pd.DataFrame, mapping_df: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Map ER source rows to CRT categories and aggregate to intermediate format.

    Source rows are merged with the mapping on (Emissieoorzaak, Stof). Rows
    without a mapping entry are returned separately (skipped) so callers can
    validate totals; they are not part of the intermediate result.

    Args:
        er_df: ER source data (columns per ER_REQUIRED_COLUMNS)
        mapping_df: CRT ↔ ER mapping (crt_code, er_emissieoorzaak, er_gasnaam)

    Returns:
        Tuple of (intermediate_all, skipped):
        - intermediate_all: aggregated per (Code_gebied, crt_code,
          er_emissieoorzaak, year) with co2/other_ghg/total_ghg in kton CO2-eq
        - skipped: unmapped source rows (with kton and is_co2 helper columns)
    """
    er = er_df.copy()
    er["kton"] = er["Emissie"] * KG_TO_KTON
    er["is_co2"] = er["Stof"] == ER_CO2_GAS

    merged = er.merge(
        mapping_df,
        left_on=["Emissieoorzaak", "Stof"],
        right_on=["er_emissieoorzaak", "er_gasnaam"],
        how="left",
        indicator=True,
    )
    if len(merged) != len(er):
        raise ValueError("Merge changed row count — duplicate mapping pairs?")

    mapped = merged[merged["_merge"] == "both"]
    skipped = merged[merged["_merge"] == "left_only"]

    mapped = mapped.assign(
        co2=np.where(mapped["is_co2"], mapped["kton"], 0.0),
        other_ghg=np.where(~mapped["is_co2"], mapped["kton"], 0.0),
    )
    intermediate_all = mapped.groupby(
        ["Code_gebied", "crt_code", "er_emissieoorzaak", "Jaar"], as_index=False
    )[["co2", "other_ghg"]].sum()
    intermediate_all["total_ghg"] = intermediate_all["co2"] + intermediate_all["other_ghg"]
    intermediate_all["unit"] = UNIT_KTON_CO2_EQ
    intermediate_all = intermediate_all.rename(columns={"Jaar": "year"})

    return intermediate_all, skipped


def dataset_intermediate(
    intermediate_all: pd.DataFrame, geo_codes: list[str], years: list[int]
) -> pd.DataFrame | None:
    """
    Build the intermediate emissions for one dataset.

    A dataset is one municipality (single geo code) or an aggregated area
    such as a province or RES region (the geo codes of all member
    municipalities). Emissions are summed over the member municipalities per
    (crt_code, er_emissieoorzaak, year), so aggregated datasets go through
    exactly the same processing chain as municipalities.

    Args:
        intermediate_all: Output of map_er_to_crt
        geo_codes: 4-digit CBS codes of the dataset's (member) municipalities
        years: Years to include (base year + the dataset's analysis year)

    Returns:
        Sorted DataFrame with ER_INTERMEDIATE_COLUMNS, or None when the
        dataset has no mapped emissions
    """
    subset = intermediate_all[
        intermediate_all["Code_gebied"].isin(set(geo_codes))
        & intermediate_all["year"].isin(years)
    ]
    if subset.empty:
        return None

    aggregated = subset.groupby(
        ["crt_code", "er_emissieoorzaak", "year"], as_index=False
    )[["co2", "other_ghg", "total_ghg"]].sum()
    aggregated["unit"] = UNIT_KTON_CO2_EQ

    return (
        aggregated[ER_INTERMEDIATE_COLUMNS]
        .sort_values(["crt_code", "er_emissieoorzaak", "year"])
        .reset_index(drop=True)
    )


def build_dataset_intermediates(
    er_source: pd.DataFrame,
    mapping_df: pd.DataFrame,
    members_by_dataset: dict[str, list[str]],
    years_by_dataset: dict[str, list[int]],
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DataFrame, list[str]]:
    """
    Map the source to CRT once and build the intermediate emissions per dataset.

    Args:
        er_source: ER source data
        mapping_df: CRT ↔ ER mapping
        members_by_dataset: Member municipality geo codes per dataset
        years_by_dataset: Years per dataset

    Returns:
        Tuple of (intermediate emissions per dataset, source rows of the
        selected municipalities, skipped (unmapped) rows, warning lines for
        datasets without mapped emissions)
    """
    all_geo_codes = set().union(*members_by_dataset.values())
    er_run = er_source[er_source["Code_gebied"].isin(all_geo_codes)]
    intermediate_all, skipped = map_er_to_crt(er_run, mapping_df)

    intermediate_by_dataset: dict[str, pd.DataFrame] = {}
    warns: list[str] = []
    for dataset, geo_codes in members_by_dataset.items():
        subset = dataset_intermediate(intermediate_all, geo_codes, years_by_dataset[dataset])
        if subset is None:
            warns.append(f"{dataset}: no mapped emissions — skipped")
            continue
        intermediate_by_dataset[dataset] = subset

    return intermediate_by_dataset, er_run, skipped, warns


def map_datasets_to_etm(
    reallocated_by_dataset: dict[str, pd.DataFrame],
    years_by_dataset: dict[str, list[int]],
    etm_mapper,
    base_year: int,
) -> tuple[dict[str, dict[int, pd.DataFrame]], list[str]]:
    """
    Map the intermediate emissions of all datasets to ETM sectors.

    Applies the same approach as the country pipeline per dataset and year:
    ETMMapper with include_parents=True (ER-mapped CRT values are disjoint)
    and is_nl_dataset=True, LULUCF splitting, and GHG filtering — for the
    base year all CO2 is kept (filter_ghg with always_include_co2=True), for
    the analysis year the regular filter applies (filter_ghg).

    Args:
        reallocated_by_dataset: (Reallocated) intermediate emissions per dataset
        years_by_dataset: Years per dataset
        etm_mapper: processors.ETMMapper instance
        base_year: Base year (1990)

    Returns:
        Tuple of (long-format results per dataset and year, warning lines for
        dataset-years without data)
    """
    mapped_by_dataset: dict[str, dict[int, pd.DataFrame]] = {}
    warns: list[str] = []

    for dataset, df in reallocated_by_dataset.items():
        year_data: dict[int, pd.DataFrame] = {}
        for year in years_by_dataset[dataset]:
            agg = (
                df[df["year"] == year]
                .groupby("crt_code", as_index=False)[["co2", "other_ghg"]]
                .sum()
            )
            if agg.empty:
                warns.append(f"{dataset} {year}: no data")
                continue
            agg_df = etm_mapper.map_crt_to_etm(agg, dataset, include_parents=True, is_nl_dataset=True)
            agg_df = etm_mapper.split_lulucf(agg_df)
            if year == base_year:
                year_data[year] = etm_mapper.filter_ghg(agg_df, always_include_co2=True)
            else:
                year_data[year] = etm_mapper.filter_ghg(agg_df)
        mapped_by_dataset[dataset] = year_data

    return mapped_by_dataset, warns


def inject_national_bunkers(
    mapped_by_dataset: dict[str, dict[int, pd.DataFrame]],
    years_by_dataset: dict[str, list[int]],
    default_source: Path,
    source_overrides: dict[str, Path],
    base_year: int,
    etm_sector: str = "Bunkers",
) -> tuple[dict[str, Path], list[str]]:
    """
    Overwrite the international-bunkers rows with values from a national dataset.

    International bunker emissions (aviation and navigation) are not present in
    the regional Emissieregistratie source data, so the mapped ``etm_sector``
    rows come out as 0 for every regional dataset. This step fills them in by
    **directly copying** (no scaling, no per-region split) the ``etm_sector``
    rows of a national NL ``emissions.csv``: every regional dataset — municipality,
    province and RES region — carries the full national bunker total.

    - ``default_source`` is used for all datasets, except
    - ``source_overrides[dataset]`` for datasets that need a different national
      file (e.g. ``PV27_2022_noord_holland`` uses the nl2019 output).

    The national base year is copied onto the dataset's base year and the
    national analysis year onto the dataset's analysis year, regardless of
    whether the two analysis years match (direct copy, no year scaling).

    Args:
        mapped_by_dataset: ETM-mapped emissions per dataset and year, **modified
            in place**; each DataFrame has columns etm_sector, etm_subsector,
            use, ghg, unit, value.
        years_by_dataset: Years per dataset (base year first, analysis year last).
        default_source: National emissions.csv used for most datasets.
        source_overrides: Per-dataset override of the national emissions.csv.
        base_year: Base year (1990).
        etm_sector: ETM sector to overwrite (default "Bunkers").

    Returns:
        Tuple of (national source file used per dataset, warning lines).
    """
    warns: list[str] = []
    # Cache the source Bunkers rows per file: {path: {year: DataFrame}}.
    bunkers_cache: dict[Path, dict[int, pd.DataFrame] | None] = {}

    def load_bunkers(path: Path) -> dict[int, pd.DataFrame] | None:
        if path in bunkers_cache:
            return bunkers_cache[path]
        if not path.exists():
            bunkers_cache[path] = None
            return None
        source = pd.read_csv(path)
        bunkers = source[source["etm_sector"] == etm_sector]
        by_year = {
            int(year): grp.drop(columns=["year"]).reset_index(drop=True)
            for year, grp in bunkers.groupby("year")
        }
        bunkers_cache[path] = by_year
        return by_year

    source_by_dataset: dict[str, Path] = {}

    for dataset, year_data in mapped_by_dataset.items():
        if not year_data:
            continue
        source = source_overrides.get(dataset, default_source)
        source_by_dataset[dataset] = source

        by_year = load_bunkers(source)
        if by_year is None:
            warns.append(f"{dataset}: national bunkers source not found: {source}")
            continue
        if not by_year:
            warns.append(f"{dataset}: no '{etm_sector}' rows in {source.name}")
            continue

        # Map the national years onto the dataset years: national base year → the
        # dataset's base year, national analysis year → the dataset's analysis year.
        nl_years = sorted(by_year)
        nl_base = base_year if base_year in by_year else nl_years[0]
        nl_analysis_years = [y for y in nl_years if y != nl_base]
        nl_analysis = max(nl_analysis_years) if nl_analysis_years else nl_base

        for year in list(year_data):
            nl_year = nl_base if year == base_year else nl_analysis
            replacement = by_year.get(nl_year)
            if replacement is None:
                warns.append(
                    f"{dataset} {year}: no '{etm_sector}' rows for source year "
                    f"{nl_year} in {source.name}"
                )
                continue
            df = year_data[year]
            kept = df[df["etm_sector"] != etm_sector]
            year_data[year] = pd.concat(
                [kept, replacement.reindex(columns=df.columns)], ignore_index=True
            )

    return source_by_dataset, warns


def reallocate_mobile_machinery(
    intermediate_by_dataset: dict[str, pd.DataFrame], years: list[int]
) -> tuple[dict[str, pd.DataFrame], dict[int, float], set[str]]:
    """
    Reallocate off-road mobile machinery emissions to road transport (1.A.3.b).

    Same purpose as processors.reallocate_nl_mobile_machinery in the country
    pipeline (consistency with the NL national dataset), but implemented as a
    simple relabel: the ER-mapped data is disjoint per CRT code, so no
    ancestor subtraction is needed.

    Args:
        intermediate_by_dataset: Intermediate emissions per dataset
        years: Years to report moved totals for

    Returns:
        Tuple of (reallocated dict, moved kton per year, reallocated codes found)
    """
    mobile_codes = set(MOBILE_MACHINERY_CRT_CODES)
    reallocated: dict[str, pd.DataFrame] = {}
    moved = {year: 0.0 for year in years}
    codes_found: set[str] = set()

    for dataset, df in intermediate_by_dataset.items():
        df = df.copy()
        mask = df["crt_code"].isin(mobile_codes)
        if mask.any():
            codes_found.update(df.loc[mask, "crt_code"].unique())
            for year in years:
                moved[year] += df.loc[mask & (df["year"] == year), "total_ghg"].sum()
            df.loc[mask, "crt_code"] = MOBILE_MACHINERY_CHILD_CODE
        reallocated[dataset] = df

    return reallocated, moved, codes_found
