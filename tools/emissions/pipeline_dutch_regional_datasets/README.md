# Emissions processing pipeline — Dutch regional datasets

The `emissions_processing_pipeline_dutch_regional_datasets.ipynb` converts GHG emissions data from [Emissieregistratie](https://www.emissieregistratie.nl) (ER) into emissions output CSVs for all Dutch municipalities, provinces and RES regions.

## Processing steps
The pipeline converts the raw ER source file to the final emission CSVs required for the datasets. The pipeline can be run for all regional datasets or for specific datasets defined by the user, which can be set in the configuration step 0.

The pipeline is structured in the following steps:

0. **Configuration**. Package and helper imports and path configuration. Specified here whether the pipeline runs for all datasets (default) or for specific datasets.
1. **Configuration inputs**. Configuration of ER to CRT code mapping and configuration of regional datasets.
2. **Source data**. Convert the ER source file to CSV, validation and raw source file export per dataset.
3. **Map ER categories to CRT categories**. Map ER emission categories to CRT categories, based on mapping file `source_analyses/nl/regional/15_emissions/CRT_Emissieregistratie_mapping.xlsx`. Saves `intermediate_emissions.csv` files (includes the mobile machinery reallocation).
4. **Map CRT categories to ETM sectors**. Map CRT categories to ETM sectors via `crt_etm_mapping.csv` and fill in international transport from the national dataset.
5. **Export ETM output CSVs**. Export `emissions.csv` per dataset to the data folder. These files are used in ETSource.
6. **Final validation**. Structural checks, totals reconciliation, aggregation consistency (provinces / RES regions vs their member municipalities), and plausibility checks.

## Datasets and aggregation
The relevant municipal, provincial and RES region datasets are determined based on the active datasets on ETSource. The file `pipelines/config/CBS Gebieden in Nederland 2023 - ETM version.csv` is used to determine which municipilaties fall under the provinces and RES regions, which is processed as an input file `tools/emissions/input/config_dutch_regional_aggregations.csv`.

## Additional processing steps

### Mobile machinery reallocation
Off-road mobile machinery emissions are reallocated to road transport (`1.A.3.b.iii`), in line with how demand for mobile machinery is modelled in the ETM (consistent with the national dataset).

### International transport
All regional datasets obtain the national value for emissions from international transport. This is in line with how the demand for international transport is modelled for regional datasets, which is not scaled to regional datasets. The `Bunkers` sector in the `emisisons.csv` is filled by directly copying the `Bunkers` rows from the national dataset:

- **nl2023** (`data/nl/2023/15_emissions/emissions.csv`) for all datasets, except
- **nl2019** (`data/nl/2019/15_emissions/emissions.csv`) for `PV27_2022_noord_holland` which has nl2019 as parent dataset.

### Fishing
Fishing (`1.A.4.c.iii`) is excluded from the Dutch datasets, as the fishing sector is not modelled for these datasets.

### Special case: PV27_2022_noord_holland
The dataset PV27_2022_noord_holland uses **2022** as its start year as only exception. Specific validation of this dataset is handled separately in step 6.4.

## Other notes
- Since LULUCF is not included in the Emissieregistratie method "Lucht", all regional Dutch datasets have no LULUCF emissions.
- The Emissieoorzaken from Emissieregistratie do not distinguish between non-biogenic and biogenic emissions, but some Emissieoorzaken are clearly biogenic emissions (e.g. "Vuurhaarden consumenten, hoofdverwarming woningen"). These emissions schould be excluded from emissions.csv in the future.
- A future improvement would be to implement this emission data pipeline into the municipal data pipeline in `pipelines`.
- The two mapping files `config_dutch_municipal_datasets.csv` and `config_dutch_regional_aggregations.csv` can be easily combined into one mapping file in a future effort.
