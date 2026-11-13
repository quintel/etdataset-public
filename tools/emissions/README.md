# Emissions

This folder contains emissions processing pipelines that generate the `emissions.csv` input files used in ETSource. Each pipeline lives in its own folder; the helper package (`lib/`) and configuration files (`input/`) are shared by both.

## Pipelines
- **[Country datasets](pipeline_country_datasets/README.md)** — emissions for the country datasets, based on UNFCCC data  (see `pipeline_country_datasets/`).
- **[Dutch regional datasets](pipeline_dutch_regional_datasets/README.md)** — emissions for Dutch municipalities, provinces and RES regions, based on Emissieregistratie data (see `pipeline_dutch_regional_datasets/`).

## Shared
- `lib/` — helper package (sources, processors, validators, writers).
- `input/` — configuration and mapping files used by both pipelines.
