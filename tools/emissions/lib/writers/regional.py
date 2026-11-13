"""
File writer for the Dutch regional datasets pipeline.

Used by emissions_processing_pipeline_dutch_regional_datasets.ipynb.

Writes the per-dataset files (input_emissions.csv, intermediate_emissions
before/after the mobile machinery reallocation) to
data/{dataset}/{analysis_year}/15_emissions/. The final emissions.csv is
written by writers.FinalWriter, which uses the same folder convention.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..config import emissions_dir, final_path

INPUT_FILENAME = "input_emissions.csv"
INTERMEDIATE_FILENAME = "intermediate_emissions.csv"
INTERMEDIATE_BEFORE_FILENAME = "intermediate_emissions_before_mobile_machinery_reallocation.csv"


class RegionalWriter:
    """Write per-dataset files for the Dutch regional pipeline."""

    def __init__(self, output_dir: Path, years_by_dataset: dict[str, list[int]]):
        """
        Initialize writer.

        Args:
            output_dir: Base output directory (data/)
            years_by_dataset: Years per dataset; the last year is the
                analysis year that determines the dataset's folder
        """
        self.output_dir = output_dir
        self.years_by_dataset = years_by_dataset

    def emissions_dir(self, dataset: str) -> Path:
        """Return data/{dataset}/{analysis_year}/15_emissions for a dataset in this run."""
        return emissions_dir(self.output_dir, dataset, self.years_by_dataset[dataset][-1])

    def final_path(self, dataset: str) -> Path:
        """Return the emissions.csv path for a dataset in this run."""
        return final_path(self.output_dir, dataset, self.years_by_dataset[dataset][-1])

    def write(self, df: pd.DataFrame, dataset: str, filename: str) -> Path:
        """Write a DataFrame to the dataset's 15_emissions folder."""
        out_dir = self.emissions_dir(dataset)
        out_dir.mkdir(parents=True, exist_ok=True)
        fpath = out_dir / filename
        df.to_csv(fpath, index=False)
        return fpath

    def write_inputs(
        self, er_source: pd.DataFrame, members_by_dataset: dict[str, list[str]]
    ) -> tuple[list[Path], list[str]]:
        """
        Write input_emissions.csv per dataset: the raw source rows of its
        (member) municipalities, restricted to the dataset's years.

        Returns:
            Tuple of (saved paths, warning lines for datasets without rows)
        """
        saved: list[Path] = []
        warns: list[str] = []
        for dataset, geo_codes in members_by_dataset.items():
            subset = er_source[
                er_source["Code_gebied"].isin(set(geo_codes))
                & er_source["Jaar"].isin(self.years_by_dataset[dataset])
            ]
            if subset.empty:
                warns.append(f"{dataset}: no source rows — skipped")
                continue
            saved.append(self.write(subset, dataset, INPUT_FILENAME))
        return saved, warns

    def write_intermediates(
        self, intermediate_by_dataset: dict[str, pd.DataFrame], before_reallocation: bool
    ) -> list[Path]:
        """
        Write the intermediate emissions per dataset.

        Args:
            intermediate_by_dataset: Intermediate emissions per dataset
            before_reallocation: True → *_before_mobile_machinery_reallocation.csv,
                False → intermediate_emissions.csv

        Returns:
            Saved paths
        """
        filename = INTERMEDIATE_BEFORE_FILENAME if before_reallocation else INTERMEDIATE_FILENAME
        saved: list[Path] = []
        for dataset, df in intermediate_by_dataset.items():
            df = df.sort_values(["crt_code", "er_emissieoorzaak", "year"])
            saved.append(self.write(df, dataset, filename))
        return saved
