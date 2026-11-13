"""
Validators for the Dutch regional (municipal) emissions pipeline.

Used by emissions_processing_pipeline_dutch_regional_datasets.ipynb.

Provides coverage, consistency and plausibility checks specific to the
Emissieregistratie (ER) route:
- dataset coverage: source municipalities ↔ ETSource datasets
- mapping coverage: source (Emissieoorzaak, gas) pairs ↔ CRT mapping
- totals conservation: mapped + skipped == source totals
- dropped CRT codes in the ETM mapping step
- final output structure, 1990 CO2 consistency, source reconciliation,
  year-ratio plausibility, structure comparison with the national dataset
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import (
    ER_CO2_GAS,
    ER_EXPECTED_DROPPED_CODES,
    ER_TOTALS_TOLERANCE_KTON,
    FISHING_CRT_CODE,
    KG_TO_KTON,
    MAX_YEAR_RATIO,
    NEGATIVE_THRESHOLD,
    UNIT_KTON_CO2_EQ,
)

EXPECTED_FINAL_COLUMNS = ["etm_sector", "etm_subsector", "use", "ghg", "year", "unit", "value"]
FINAL_KEY_COLUMNS = ["etm_sector", "etm_subsector", "use", "ghg", "year"]
STRUCTURE_KEY_COLUMNS = ["etm_sector", "etm_subsector", "use", "ghg"]


def print_items(items: list[str], header: str | None = None, symbol: str = "⚠", max_print: int = 20) -> None:
    """Print a capped list of warning/info lines with an optional header."""
    if header:
        print(header)
    for item in items[:max_print]:
        print(f"  {symbol}  {item}")
    if len(items) > max_print:
        print(f"  ... and {len(items) - max_print} more")


def validate_dataset_coverage(
    er_df: pd.DataFrame, municipal_config: pd.DataFrame
) -> list[str]:
    """
    Check source municipalities ↔ ETSource datasets in both directions.

    Returns:
        List of warning messages (empty when everything matches)
    """
    src_areas = er_df[["Code_gebied", "Gebied"]].drop_duplicates()
    src_codes = set(src_areas["Code_gebied"])
    cfg_codes = set(municipal_config["geo_code"])
    src_names = dict(src_areas.values)

    warns: list[str] = []
    for geo_code in sorted(src_codes - cfg_codes):
        warns.append(f"Source municipality '{src_names[geo_code]}' ({geo_code}) has no ETSource dataset")
    for geo_code in sorted(cfg_codes - src_codes):
        dataset = municipal_config.loc[municipal_config["geo_code"] == geo_code, "dataset"].iloc[0]
        warns.append(f"ETSource dataset '{dataset}' not present in source file")
    return warns


def report_mapping_coverage(
    er_df: pd.DataFrame, mapping_df: pd.DataFrame
) -> tuple[list[str], list[str]]:
    """
    Check source (Emissieoorzaak, gas) pairs ↔ mapping pairs in both directions.

    Returns:
        Tuple of (warning lines: source pairs missing in mapping — these rows
        will be skipped, including their total skipped emissions; info lines:
        mapping pairs that do not occur in the source)
    """
    src_pairs = set(zip(er_df["Emissieoorzaak"], er_df["Stof"]))
    map_pairs = set(zip(mapping_df["er_emissieoorzaak"], mapping_df["er_gasnaam"]))

    unmapped_pairs = src_pairs - map_pairs
    unused_pairs = map_pairs - src_pairs

    warns: list[str] = []
    if unmapped_pairs:
        for oorzaak, gas in sorted(unmapped_pairs):
            warns.append(f"{oorzaak} | {gas}")
        pair_index = pd.MultiIndex.from_frame(er_df[["Emissieoorzaak", "Stof"]])
        unmapped_rows = er_df[pair_index.isin(unmapped_pairs)]
        skipped_kton = (unmapped_rows.groupby("Jaar")["Emissie"].sum() * KG_TO_KTON).round(2)
        warns.append(f"→ skipped emissions (all municipalities, kton CO2-eq): {skipped_kton.to_dict()}")

    notes = [f"{oorzaak} | {gas}" for oorzaak, gas in sorted(unused_pairs)]
    return warns, notes


def filter_relevant_rows(
    er_source: pd.DataFrame,
    members_by_dataset: dict[str, list[str]],
    years_by_dataset: dict[str, list[int]],
) -> pd.DataFrame:
    """
    Restrict the source to (municipality, year) combinations that are
    actually processed by the selected datasets.

    Used by the mapping-coverage check so that, for example, 2022 rows are
    only checked for the members of PV27_2022 — unmapped pairs that occur
    exclusively in unprocessed municipality-year combinations are not
    relevant and would only cause confusion.

    Returns:
        The relevant subset of er_source
    """
    relevant_pairs = {
        (geo_code, year)
        for dataset, geo_codes in members_by_dataset.items()
        for geo_code in geo_codes
        for year in years_by_dataset[dataset]
    }
    relevant_index = pd.MultiIndex.from_frame(er_source[["Code_gebied", "Jaar"]])
    return er_source[relevant_index.isin(relevant_pairs)]


def validate_dataset_totals(
    er_df: pd.DataFrame,
    skipped: pd.DataFrame,
    intermediate_by_dataset: dict[str, pd.DataFrame],
    members_by_dataset: dict[str, list[str]],
    years_by_dataset: dict[str, list[int]],
    tolerance: float = ER_TOTALS_TOLERANCE_KTON,
) -> list[str]:
    """
    Verify per dataset and year that mapped + skipped totals equal the source
    totals of the dataset's (member) municipalities (co2, other_ghg and total
    separately). Applies to municipal datasets as well as aggregated datasets
    (provinces / RES regions). Mismatches indicate a pipeline bug (rows lost
    or double-counted in the mapping, aggregation or reallocation step).

    Args:
        er_df: ER source rows for the selected municipalities
        skipped: Skipped (unmapped) rows from er_crt_mapper.map_er_to_crt
        intermediate_by_dataset: (Reallocated) intermediate emissions per dataset
        members_by_dataset: Member municipality geo codes per dataset
        years_by_dataset: Years per dataset (base year + analysis year)
        tolerance: Allowed absolute difference in kton CO2-eq

    Returns:
        List of warning messages (empty when all totals match)
    """
    er = er_df.copy()
    er["kton"] = er["Emissie"] * KG_TO_KTON
    er["is_co2"] = er["Stof"] == ER_CO2_GAS

    src_ref = er.assign(
        co2=np.where(er["is_co2"], er["kton"], 0.0),
        other_ghg=np.where(~er["is_co2"], er["kton"], 0.0),
    ).groupby(["Code_gebied", "Jaar"])[["co2", "other_ghg", "kton"]].sum()

    skipped_ref = skipped.assign(
        co2=np.where(skipped["is_co2"], skipped["kton"], 0.0),
        other_ghg=np.where(~skipped["is_co2"], skipped["kton"], 0.0),
    ).groupby(["Code_gebied", "Jaar"])[["co2", "other_ghg", "kton"]].sum()

    def _sum_over(ref: pd.DataFrame, geo_codes: list[str], year: int) -> pd.Series:
        subset = ref.loc[
            ref.index.get_level_values("Code_gebied").isin(set(geo_codes))
            & (ref.index.get_level_values("Jaar") == year)
        ]
        return subset.sum()

    warns: list[str] = []
    for dataset, df in intermediate_by_dataset.items():
        geo_codes = members_by_dataset[dataset]
        mapped_ref = df.groupby("year")[["co2", "other_ghg", "total_ghg"]].sum()

        for year in years_by_dataset[dataset]:
            src_row = _sum_over(src_ref, geo_codes, year)
            skip_row = _sum_over(skipped_ref, geo_codes, year)
            mapped_row = (
                mapped_ref.loc[year]
                if year in mapped_ref.index
                else pd.Series(0.0, index=["co2", "other_ghg", "total_ghg"])
            )

            checks = [
                ("co2", mapped_row["co2"] + skip_row["co2"], src_row["co2"]),
                ("other_ghg", mapped_row["other_ghg"] + skip_row["other_ghg"], src_row["other_ghg"]),
                ("total_ghg", mapped_row["total_ghg"] + skip_row["kton"], src_row["kton"]),
            ]
            for label, actual, expected in checks:
                if abs(actual - expected) > tolerance:
                    warns.append(
                        f"{dataset} {year} {label}: "
                        f"mapped+skipped {actual:.3f} ≠ source {expected:.3f} kton"
                    )
    return warns


def _simulate_industry_fix(codes: set[str]) -> dict[str, str]:
    """Replicate ETMMapper._fix_industry_categories: bare parent → fallback child when no children present."""
    fixes = {}
    for parent, fallback in [("2.B.8", "2.B.8.g"), ("2.B.10", "2.B.10.b")]:
        if parent in codes and not any(c.startswith(parent + ".") for c in codes):
            fixes[parent] = fallback
    return fixes


def find_dropped_codes(
    intermediate_by_dataset: dict[str, pd.DataFrame],
    crt_etm_mapping: pd.DataFrame,
    years: list[int],
    tolerance: float = ER_TOTALS_TOLERANCE_KTON,
) -> pd.DataFrame:
    """
    Find intermediate CRT codes that are not covered by the CRT → ETM mapping.

    Such codes are silently dropped by ETMMapper; the only expected dropped
    code is 'out_of_scope' (see ER_EXPECTED_DROPPED_CODES). The industry
    category fix and the NL fishing exclusion of ETMMapper are replicated so
    the result matches what the mapper actually drops.

    Args:
        intermediate_by_dataset: (Reallocated) intermediate emissions per dataset
        crt_etm_mapping: CRT → ETM mapping DataFrame
        years: Years to check
        tolerance: Minimum kton for a dropped code to be reported

    Returns:
        dropped_df with dataset/year/crt_code/co2/other_ghg/total_ghg
    """
    etm_codes = crt_etm_mapping["crt_code"].astype(str).tolist()
    fishing_codes = {FISHING_CRT_CODE, FISHING_CRT_CODE.rsplit(".", 1)[0]}

    def _covered(code: str) -> bool:
        return any(code == e or code.startswith(e + ".") for e in etm_codes)

    dropped_records: list[dict] = []

    for dataset, df in intermediate_by_dataset.items():
        for year in years:
            agg = (
                df[df["year"] == year]
                .groupby("crt_code", as_index=False)[["co2", "other_ghg", "total_ghg"]]
                .sum()
            )
            codes = set(agg["crt_code"])
            fixes = _simulate_industry_fix(codes)
            for r in agg.itertuples():
                code = fixes.get(r.crt_code, r.crt_code)
                is_dropped = (not _covered(code)) or (code in fishing_codes)
                if is_dropped and abs(r.total_ghg) > tolerance:
                    dropped_records.append(
                        {"dataset": dataset, "year": year, "crt_code": r.crt_code,
                         "co2": r.co2, "other_ghg": r.other_ghg, "total_ghg": r.total_ghg}
                    )

    return pd.DataFrame(dropped_records)


def report_dropped_codes(dropped_df: pd.DataFrame) -> tuple[pd.DataFrame | None, list[str]]:
    """
    Summarize dropped codes and list unexpected ones.

    Returns:
        Tuple of (summary per crt_code/year or None when nothing was dropped,
        warning lines for codes outside ER_EXPECTED_DROPPED_CODES)
    """
    if dropped_df.empty:
        return None, []

    summary = dropped_df.groupby(["crt_code", "year"])[["co2", "other_ghg", "total_ghg"]].sum().round(2)
    unexpected = dropped_df[~dropped_df["crt_code"].isin(ER_EXPECTED_DROPPED_CODES)]
    warns = [
        f"{r.dataset} {r.year} {r.crt_code}: {r.total_ghg:.2f} kton dropped"
        for r in unexpected.sort_values("total_ghg", ascending=False).itertuples()
    ]
    return summary, warns


def validate_final_outputs(
    final_paths: dict[str, Path], years_by_dataset: dict[str, list[int]]
) -> tuple[list[str], list[str]]:
    """
    Structural checks on the final emissions.csv files.

    Checks: file exists, expected columns, the dataset's expected years
    present, no NaN values, no negative values (warn), expected unit, and
    identical row structure (etm_sector, etm_subsector, use, ghg) across all
    datasets (year excluded, since analysis years can differ per dataset).

    Args:
        final_paths: Mapping of dataset name → emissions.csv path
        years_by_dataset: Expected years per dataset

    Returns:
        Tuple of (fails, warns) lists
    """
    fails: list[str] = []
    warns: list[str] = []
    reference_keys: set[tuple] | None = None
    reference_dataset: str | None = None

    for dataset, fpath in final_paths.items():
        if not fpath.exists():
            fails.append(f"{dataset}: emissions.csv missing")
            continue
        df = pd.read_csv(fpath)

        if list(df.columns) != EXPECTED_FINAL_COLUMNS:
            fails.append(f"{dataset}: unexpected columns {list(df.columns)}")
            continue
        expected_years = years_by_dataset[dataset]
        if set(df["year"].unique()) != set(expected_years):
            fails.append(f"{dataset}: years {sorted(df['year'].unique())} ≠ {sorted(expected_years)}")
        if df["value"].isna().any():
            fails.append(f"{dataset}: {df['value'].isna().sum()} NaN values")
        if (df["value"] < NEGATIVE_THRESHOLD).any():
            neg = df[df["value"] < NEGATIVE_THRESHOLD]
            warns.append(f"{dataset}: {len(neg)} negative values (min {neg['value'].min():.3f})")
        if (df["unit"] != UNIT_KTON_CO2_EQ).any():
            fails.append(f"{dataset}: unexpected unit values {df['unit'].unique()}")

        keys = set(map(tuple, df[STRUCTURE_KEY_COLUMNS].values))
        if reference_keys is None:
            reference_keys, reference_dataset = keys, dataset
        elif keys != reference_keys:
            warns.append(
                f"{dataset}: row structure differs from {reference_dataset} "
                f"(+{len(keys - reference_keys)}/-{len(reference_keys - keys)} keys)"
            )

    return fails, warns


def validate_final_vs_intermediate_totals(
    reallocated_by_dataset: dict[str, pd.DataFrame],
    final_paths: dict[str, Path],
    years_by_dataset: dict[str, list[int]],
    etm_mapper,
    ghg_config: pd.DataFrame,
    base_year: int,
    municipal_datasets: set[str] | None = None,
    bunkers_sector: str = "Bunkers",
    tolerance: float = 0.01,
) -> tuple[list[str], pd.DataFrame]:
    """
    Reconcile each dataset's emissions.csv totals against its intermediate totals.

    Independent verification of the ETM mapping + GHG filter (section 4): the
    in-scope intermediate emissions must reappear in emissions.csv, apart from the
    parts that are deliberately left out. The in-scope totals are obtained by
    running the intermediate data through ``ETMMapper.map_crt_to_etm`` +
    ``split_lulucf`` (which drops the ``out_of_scope`` codes just like the
    pipeline), *without* applying ``filter_ghg`` — the GHG filtering is instead
    reproduced here so it is checked independently:

    - **Bunkers** are copied directly from the national dataset (step 4.3), so they
      are excluded from the emissions.csv totals.
    - **other_ghg** of the sectors with ``include_other_ghg = False`` in the GHG
      config (Energy/CCUS, LULUCF/Removals and Other/Indirect emissions) is
      filtered out by ``filter_ghg`` in both years, so it is subtracted from the
      intermediate reference.

    Checks per dataset:

    - **base year**: both ``co2`` and ``other_ghg`` totals must match — for the
      base year all CO2 is kept, so the balance closes exactly.
    - **start year** (analysis year): only ``other_ghg`` must match. Part of the
      start-year CO2 is modelled dynamically by the ETM from energy flows, so not
      all source CO2 is carried into emissions.csv — CO2 is therefore not checked.

    Args:
        reallocated_by_dataset: Intermediate emissions per dataset (crt_code, year,
            co2, other_ghg), matching intermediate_emissions.csv on disk.
        final_paths: emissions.csv path per dataset.
        years_by_dataset: Years per dataset (base year first, start year last).
        etm_mapper: processors.ETMMapper, used for the in-scope mapped totals.
        ghg_config: config_etm_sector_include_ghg.csv, used to find the sectors
            whose other_ghg is filtered out.
        base_year: Base year (1990).
        municipal_datasets: Municipal dataset names; the summary is aggregated over
            these (provinces / RES regions would double-count the same source
            rows). When None the summary covers all datasets.
        bunkers_sector: etm_sector copied from the national dataset (default
            "Bunkers"), excluded from the emissions.csv totals.
        tolerance: Allowed absolute difference per total in kton CO2-eq.

    Returns:
        Tuple of (warning lines per mismatching dataset-year-gas, summary
        DataFrame per (year, ghg) with intermediate / emissions / difference).
    """
    # Sectors whose other_ghg is filtered out (include_other_ghg == False).
    cfg = ghg_config.copy()
    cfg["etm_subsector"] = cfg["etm_subsector"].fillna("")
    false_og_keys = set(
        cfg.loc[
            ~cfg["include_other_ghg"].astype(bool),
            ["etm_sector", "etm_subsector", "use"],
        ].itertuples(index=False, name=None)
    )

    warns: list[str] = []
    records: list[dict] = []

    for dataset, df in reallocated_by_dataset.items():
        fpath = final_paths.get(dataset)
        if fpath is None or not fpath.exists():
            continue
        emis = pd.read_csv(fpath)
        emis = emis[emis["etm_sector"] != bunkers_sector]

        for year in years_by_dataset[dataset]:
            agg = (
                df[df["year"] == year]
                .groupby("crt_code", as_index=False)[["co2", "other_ghg"]]
                .sum()
            )
            if agg.empty:
                continue

            # In-scope mapped totals (out_of_scope dropped, LULUCF split), before
            # GHG filtering.
            mapped = etm_mapper.map_crt_to_etm(agg, dataset, include_parents=True, is_nl_dataset=True)
            mapped = etm_mapper.split_lulucf(mapped).copy()
            mapped["etm_subsector"] = mapped["etm_subsector"].fillna("")

            keys = zip(mapped["etm_sector"], mapped["etm_subsector"], mapped["use"])
            is_false_og = [k in false_og_keys for k in keys]

            co2_ref = mapped["co2"].sum()
            og_ref = mapped["other_ghg"].sum() - mapped.loc[is_false_og, "other_ghg"].sum()

            emis_year = emis[emis["year"] == year]
            emis_co2 = emis_year.loc[emis_year["ghg"] == "co2", "value"].sum()
            emis_og = emis_year.loc[emis_year["ghg"] == "other_ghg", "value"].sum()

            # base year: co2 + other_ghg; start year: other_ghg only (CO2 partly
            # modelled dynamically by the ETM).
            checks = [("co2", co2_ref, emis_co2)] if year == base_year else []
            checks.append(("other_ghg", og_ref, emis_og))

            for ghg, ref, actual in checks:
                records.append(
                    {"dataset": dataset, "year": year, "ghg": ghg,
                     "intermediate": ref, "emissions": actual}
                )
                if abs(ref - actual) > tolerance:
                    warns.append(
                        f"{dataset} {year} {ghg}: emissions.csv {actual:.3f} ≠ intermediate {ref:.3f} kton "
                        f"(Δ {actual - ref:+.3f})"
                    )

    detail = pd.DataFrame(records)
    if detail.empty:
        return warns, detail

    summary_rows = (
        detail[detail["dataset"].isin(municipal_datasets)]
        if municipal_datasets is not None else detail
    )
    summary = summary_rows.groupby(["year", "ghg"])[["intermediate", "emissions"]].sum()
    summary["difference"] = (summary["intermediate"] - summary["emissions"]).round(3)
    summary = summary.round(3)

    return warns, summary


def validate_groups_vs_members(
    group_members: dict[str, list[str]],
    group_paths: dict[str, Path],
    gm_path_by_code: dict[str, Path],
    exclude_sectors: list[str] | None = None,
) -> tuple[int, list[str], dict[str, pd.DataFrame]]:
    """
    Verify that every group's emissions.csv equals the sum of its member
    municipalities' emissions.csv files (see compare_group_with_members).

    Args:
        group_members: Member GM codes (e.g. "GM0014") per group dataset
        group_paths: emissions.csv path per group dataset
        gm_path_by_code: emissions.csv path per municipal GM code
        exclude_sectors: etm_sectors to skip (e.g. Bunkers, which are copied
            directly from the national dataset — see compare_group_with_members)

    Returns:
        Tuple of (number of groups checked, warning lines, totals comparison
        per mismatching group)
    """
    checked = 0
    warns: list[str] = []
    details: dict[str, pd.DataFrame] = {}

    for dataset, member_codes in group_members.items():
        missing = [gm for gm in member_codes if gm not in gm_path_by_code or not gm_path_by_code[gm].exists()]
        if missing:
            warns.append(f"{dataset}: missing member emissions.csv for {missing} — skipped")
            continue

        totals, row_warns = compare_group_with_members(
            group_paths[dataset], [gm_path_by_code[gm] for gm in member_codes],
            exclude_sectors=exclude_sectors,
        )
        checked += 1
        if row_warns:
            warns.append(f"{dataset}: {len(row_warns)} mismatching rows vs member sum — " + "; ".join(row_warns[:3]))
            details[dataset] = totals

    return checked, warns, details


def year_ratio_flags(
    intermediate_by_dataset: dict[str, pd.DataFrame],
    base_year: int,
    max_ratio: float = MAX_YEAR_RATIO,
) -> tuple[list[str], list[str], list[str]]:
    """
    Flag datasets whose total mapped emissions changed by more than a factor
    max_ratio between the base year and their analysis year (informational —
    large changes can be legitimate). The analysis year is inferred per
    dataset (the non-base year in its intermediate data), since analysis
    years can differ per dataset.

    The flags are split by direction so a strong increase (e.g. a new
    industrial site) can be reviewed separately from a strong decrease (e.g. a
    closed power plant):

    - **increases**: start-year total more than ``max_ratio`` times the base
      year (ratio > max_ratio), sorted from the largest increase down.
    - **decreases**: start-year total less than ``1 / max_ratio`` of the base
      year (ratio < 1/max_ratio), sorted from the largest decrease (smallest
      ratio) up.
    - **other**: datasets without usable base/start-year totals (no analysis
      year, or a zero total in one of the years).

    Returns:
        Tuple of (increases, decreases, other) review-message lists.
    """
    scored_increases: list[tuple[float, str]] = []
    scored_decreases: list[tuple[float, str]] = []
    other: list[str] = []

    for dataset, df in intermediate_by_dataset.items():
        tot = df.groupby("year")["total_ghg"].sum()
        other_years = [y for y in tot.index if y != base_year]
        if not other_years:
            other.append(f"{dataset}: no analysis-year data found")
            continue
        analysis_year = max(other_years)
        base, analysis = tot.get(base_year, 0.0), tot.get(analysis_year, 0.0)
        if base <= 0 or analysis <= 0:
            other.append(
                f"{dataset}: zero total in one of the years ({base_year}: {base:.1f}, {analysis_year}: {analysis:.1f})"
            )
            continue
        ratio = analysis / base
        msg = (
            f"{dataset}: {analysis_year}/{base_year} ratio {ratio:.2f} "
            f"({base_year}: {base:.1f}, {analysis_year}: {analysis:.1f} kton)"
        )
        if ratio > max_ratio:
            scored_increases.append((ratio, msg))
        elif ratio < 1 / max_ratio:
            scored_decreases.append((ratio, msg))

    increases = [msg for _, msg in sorted(scored_increases, reverse=True)]
    decreases = [msg for _, msg in sorted(scored_decreases)]
    return increases, decreases, other


def validate_aggregation_coverage(
    agg_config: pd.DataFrame,
    municipal_config: pd.DataFrame,
    group_datasets: pd.DataFrame,
    code_column: str,
    group_label: str,
) -> list[str]:
    """
    Check the aggregation configuration against ETSource datasets.

    Verifies both directions:
    - municipalities: every municipal dataset occurs in the aggregation config
      and vice versa
    - groups (provinces / RES regions): every ETSource group dataset has a
      code in the aggregation config and vice versa

    Args:
        agg_config: Aggregation configuration (gm_code + group code columns)
        municipal_config: Municipal dataset configuration (dataset, geo_code)
        group_datasets: Scanned group datasets (dataset, code, name)
        code_column: Column in agg_config with the group code (province_code / res_code)
        group_label: Label for messages ("province" / "RES region")

    Returns:
        List of warning messages
    """
    warns: list[str] = []

    cfg_gm = set("GM" + municipal_config["geo_code"].astype(str))
    agg_gm = set(agg_config["gm_code"])
    for code in sorted(agg_gm - cfg_gm):
        name = agg_config.loc[agg_config["gm_code"] == code, "gm_name"].iloc[0]
        warns.append(f"Municipality '{name}' ({code}) in aggregation config has no ETSource dataset")
    for code in sorted(cfg_gm - agg_gm):
        warns.append(f"Municipal dataset {code} not present in aggregation config")

    agg_codes = set(agg_config[code_column])
    ds_codes = set(group_datasets["code"])
    for code in sorted(agg_codes - ds_codes):
        warns.append(f"{group_label} '{code}' in aggregation config has no ETSource dataset")
    for code in sorted(ds_codes - agg_codes):
        dataset = group_datasets.loc[group_datasets["code"] == code, "dataset"].iloc[0]
        warns.append(f"{group_label} dataset '{dataset}' not present in aggregation config")

    return warns


def compare_emission_totals(
    paths_a: list[Path],
    paths_b: list[Path],
    tolerance: float = 0.01,
    exclude_sectors: list[str] | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """
    Compare summed emissions of two sets of emissions.csv files per (year, ghg).

    Used to verify that aggregated datasets (provinces / RES regions) sum to
    the same national totals as the municipal datasets they are built from.

    Args:
        paths_a: First set of emissions.csv paths (e.g. all municipalities)
        paths_b: Second set of emissions.csv paths (e.g. all provinces)
        tolerance: Allowed absolute difference per (year, ghg) in kton CO2-eq
        exclude_sectors: etm_sectors to skip. Bunkers are copied directly from
            the national dataset into every regional dataset (step 4.3), so
            their totals scale with the number of datasets in each set and would
            not match — exclude them here.

    Returns:
        Tuple of (comparison DataFrame indexed by (year, ghg), warning lines)
    """

    def _totals(paths: list[Path]) -> pd.DataFrame:
        combined = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
        if exclude_sectors:
            combined = combined[~combined["etm_sector"].isin(exclude_sectors)]
        return combined.groupby(["year", "ghg"])["value"].sum()

    totals_a, totals_b = _totals(paths_a), _totals(paths_b)
    comparison = pd.DataFrame({"total_a": totals_a, "total_b": totals_b})
    comparison["difference"] = comparison["total_a"] - comparison["total_b"]

    warns = [
        f"{year} {ghg}: totals differ by {diff:.3f} kton"
        for (year, ghg), diff in comparison["difference"].items()
        if abs(diff) > tolerance
    ]
    return comparison.round(3), warns



def compare_group_with_members(
    group_path: Path,
    member_paths: list[Path],
    years: list[int] | None = None,
    tolerance: float = 0.01,
    exclude_sectors: list[str] | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """
    Compare a group's emissions.csv with the sum of its member municipalities'
    emissions.csv files, row by row and as totals.

    Since aggregated datasets (provinces / RES regions) are processed through
    the same chain as municipalities, every (etm_sector, etm_subsector, use,
    ghg, year) value of the group must equal the sum of its members (within
    rounding tolerance).

    Args:
        group_path: emissions.csv of the group dataset
        member_paths: emissions.csv paths of the member municipalities
        years: Optional years to restrict the comparison to (e.g. only the
            base year for a special-analysis-year dataset)
        tolerance: Allowed absolute difference per row in kton CO2-eq
        exclude_sectors: etm_sectors to skip in the comparison. Bunkers are
            filled in directly from the national dataset (step 4.3), so every
            dataset carries the full national value and is not an aggregate of
            its members — exclude them here to avoid spurious mismatches.

    Returns:
        Tuple of (totals comparison per (year, ghg), warning lines for
        mismatching or missing rows)
    """
    group = pd.read_csv(group_path)
    members = pd.concat([pd.read_csv(p) for p in member_paths], ignore_index=True)
    members = members.groupby(FINAL_KEY_COLUMNS, as_index=False)["value"].sum()

    if exclude_sectors:
        group = group[~group["etm_sector"].isin(exclude_sectors)]
        members = members[~members["etm_sector"].isin(exclude_sectors)]

    if years is not None:
        group = group[group["year"].isin(years)]
        members = members[members["year"].isin(years)]

    merged = group.merge(
        members, on=FINAL_KEY_COLUMNS, how="outer", suffixes=("_group", "_members"), indicator="merge_side"
    )
    merged[["value_group", "value_members"]] = merged[["value_group", "value_members"]].fillna(0.0)

    warns: list[str] = []
    for r in merged.itertuples():
        row_key = (r.etm_sector, r.etm_subsector, r.use, r.ghg, r.year)
        if r.merge_side != "both":
            side = "group" if r.merge_side == "left_only" else "member sum"
            warns.append(f"{row_key}: row only present in {side}")
        elif abs(r.value_group - r.value_members) > tolerance:
            warns.append(
                f"{row_key}: group {r.value_group:.5f} ≠ member sum {r.value_members:.5f} kton "
                f"(Δ {r.value_group - r.value_members:+.5f})"
            )

    totals = (
        merged.groupby(["year", "ghg"])[["value_group", "value_members"]].sum().round(3)
    )
    totals["difference"] = (totals["value_group"] - totals["value_members"]).round(3)
    return totals, warns


def compare_group_base_year(
    special_path: Path, regular_path: Path, base_year: int, tolerance: float = 0.01
) -> list[str]:
    """
    Verify that the base-year values of a special-analysis-year aggregated
    dataset (e.g. PV27_2022) equal those of the regular dataset (e.g. PV27).

    The base-year source data is identical for both, so any difference beyond
    rounding indicates an error in the special-case processing.

    Args:
        special_path: emissions.csv of the special-year dataset
        regular_path: emissions.csv of the regular dataset
        base_year: Base year to compare (1990)
        tolerance: Allowed absolute difference in kton CO2-eq

    Returns:
        List of warning messages (empty when the base years match)
    """
    key = ["etm_sector", "etm_subsector", "use", "ghg"]
    special = pd.read_csv(special_path)
    regular = pd.read_csv(regular_path)
    special = special[special["year"] == base_year]
    regular = regular[regular["year"] == base_year]

    merged = special.merge(
        regular, on=key, how="outer", suffixes=("_special", "_regular"), indicator="merge_side"
    )

    warns: list[str] = []
    for r in merged.itertuples():
        row_key = (r.etm_sector, r.etm_subsector, r.use, r.ghg)
        if r.merge_side != "both":
            side = "special" if r.merge_side == "left_only" else "regular"
            warns.append(f"{row_key}: {base_year} row only present in {side} dataset")
        elif abs(r.value_special - r.value_regular) > tolerance:
            warns.append(
                f"{row_key}: {base_year} value {r.value_special:.5f} ≠ {r.value_regular:.5f} kton "
                f"(Δ {r.value_special - r.value_regular:+.5f})"
            )
    return warns


def compare_group_analysis_years(
    special_path: Path,
    special_year: int,
    regular_path: Path,
    regular_year: int,
    rel_threshold: float = 0.25,
    abs_threshold: float = 1.0,
) -> tuple[pd.DataFrame, list[str]]:
    """
    Plausibility comparison between two analysis years of the same area
    (e.g. PV27 with 2022 vs 2023). For adjacent years, large jumps within the
    same (etm_sector, etm_subsector, use, ghg) can indicate an error.

    Rows are flagged when the values differ by more than abs_threshold kton
    *and* more than rel_threshold relative — informational, since real changes
    (plant closures, new sites) also occur.

    Args:
        special_path: emissions.csv of the special-year dataset
        special_year: Analysis year of the special dataset
        regular_path: emissions.csv of the regular dataset
        regular_year: Analysis year of the regular dataset
        rel_threshold: Minimum relative difference to flag
        abs_threshold: Minimum absolute difference (kton CO2-eq) to flag

    Returns:
        Tuple of (flagged rows as DataFrame sorted by absolute difference,
        flag lines for printing)
    """
    key = ["etm_sector", "etm_subsector", "use", "ghg"]
    col_a, col_b = f"value_{special_year}", f"value_{regular_year}"

    special = pd.read_csv(special_path)
    special = special[special["year"] == special_year][key + ["value"]].rename(columns={"value": col_a})
    regular = pd.read_csv(regular_path)
    regular = regular[regular["year"] == regular_year][key + ["value"]].rename(columns={"value": col_b})

    merged = special.merge(regular, on=key, how="outer").fillna(0.0)
    abs_diff = (merged[col_a] - merged[col_b]).abs()
    rel_diff = abs_diff / merged[col_b].abs().clip(lower=1e-9)

    mask = (abs_diff > abs_threshold) & (rel_diff > rel_threshold)
    flagged = merged[mask].copy()
    flagged["abs_diff"] = abs_diff[mask].round(3)
    flagged["pct_diff"] = (rel_diff[mask] * 100).round(1)
    flagged = flagged.sort_values("abs_diff", ascending=False).reset_index(drop=True)

    flags = [
        f"{(r.etm_sector, r.etm_subsector, r.use, r.ghg)}: "
        f"{special_year}={getattr(r, col_a):.2f} vs {regular_year}={getattr(r, col_b):.2f} kton"
        for r in flagged.itertuples()
    ]
    return flagged, flags


def compare_structure_with_national(
    municipal_path: Path, national_path: Path
) -> tuple[list[tuple], list[tuple]] | None:
    """
    Compare the (etm_sector, etm_subsector, use, ghg) row structure of a
    municipal emissions.csv with the national NL output (informational).

    Returns:
        Tuple of (keys only in national output, keys only in municipal output),
        or None when the national file does not exist
    """
    if not national_path.exists():
        return None
    key_cols = ["etm_sector", "etm_subsector", "use", "ghg"]
    nl_keys = set(map(tuple, pd.read_csv(national_path)[key_cols].values))
    gm_keys = set(map(tuple, pd.read_csv(municipal_path)[key_cols].values))
    return sorted(nl_keys - gm_keys), sorted(gm_keys - nl_keys)
