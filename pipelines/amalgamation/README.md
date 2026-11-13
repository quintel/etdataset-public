# Amalgamate regions

Combine municipal ETLocal datasets into regions (RES regions, provinces, or any other group of
municipalities) and get a single ETLocal data migration for all regions in a run.

The amalgamator in ETLocal (`Amalgamator::Combiner`) does the combining, so every key is
combined using its own combination method, just like with `rails dataset:combine`. The only
difference is the output: one migration with a subdirectory per region, instead of one migration
per region. Every region keeps its own commit message listing the areas it was combined from.

The generated migration is an ordinary file in `db/migrate`. This way, no ETLocal code has to change.
In the future, we might want to consider making this a separate functionality in ETLocal, so this is 
perhaps a temporary workaround.

For an existing region, `data.csv` only contains the keys whose value changes. This way, the migration
a reviewer can easily see what the update is about. Also, in case someone (accidentally) edits 
a dataset value on production after you downloaded the database, the dataset migration cannot 
overwrite values that were edited in production (although we typically don't edit databases without migration anymore).
A region in which nothing changes is left out of the migration. A new region contains all keys.

## Files

| file | what it is |
|---|---|
| `../Amalgamate regions.ipynb` | writes the mapping CSVs for RES regions and provinces (from the CBS table) and for new regions |
| `mappings/*.csv` | which municipality goes into which region |
| `amalgamate_regions.rb` | run in ETLocal: combines, reports what changes, writes the migration |

A mapping CSV has one row per municipality per region:

```
source_geo_id,target_geo_id,target_name,target_parent
GM0014,PV20,Groningen,nl2023
GM0037,PV20,Groningen,nl2023
```

`target_name` and `target_parent` are only used for regions that don't exist yet. Existing regions
keep their current name and parent in ETLocal (the script prints a note when the mapping spells
them differently, e.g. `Fryslân` versus `Fryslan`).

## Steps

All commands from the ETLocal directory.

1. **Database.** First import a fresh production dump from ETLocal's tmp folder (`bundle exec bin/import-db tmp`). 
   Make sure to put the database file there first. Then run any municipal data migrations that are not in production yet (`bin/rails db:migrate`). The regions
   are combined from whatever municipal data is in your local database.
2. **Mapping.** Use `mappings/res_regions_2023.csv` and/or `mappings/provinces_2023.csv`, or make
   a new one in the notebook (section "A new region").
3. **Dry run.** Check what will change using the dry-run feature:
   ```bash
   bin/rails runner ../etdataset/pipelines/amalgamation/amalgamate_regions.rb \
     mapping=../etdataset/pipelines/amalgamation/mappings/res_regions_2023.csv,../etdataset/pipelines/amalgamation/mappings/provinces_2023.csv \
     slug=update_road_fuel_demand_regions year=2023 dry_run=true
   ```
   The script lists every region (`update` or `NEW`) and, per key, in how many existing regions
   the value changes. All changes are in `tmp/amalgamation_<slug>_diff.csv`. Only the keys you
   expect should show up. If other keys pop up, then that refers to (most likely) new municipal data 
   that was never passed on to the regions , and it would be included now.
4. **Write the migration.** Same command without `dry_run=true`. Add
   `message='...'` to put a second paragraph in every commit message, for example why the regions
   were updated.
5. **Migrate and check.** `bin/rails db:migrate`, then look at a few regions in the browser.
6. **Commit** in ETLocal: the migration `.rb`, its directory, and the version line in
   `db/schema.rb`.

The whole thing should take at most a few minutes, e.g. 1.5 minutes for all 42 RES regions and provinces.

## Arguments

| argument | |
|---|---|
| `mapping` | one or more mapping CSVs, comma separated |
| `slug` | name of the migration, lowercase with underscores; must not exist yet |
| `year` | every source dataset must have at least this `analysis_year` |
| `message` | optional extra paragraph for every commit message |
| `only` | optional: comma separated target geo-ids to restrict the run to |
| `dry_run` | `true` to only print the plan and write the diff report |

## Checks

The script stops before writing anything when:
- a mapping file has other columns, or empty cells
- a region has more than one name or parent, or lists a municipality twice
- a municipality has no dataset (it would silently drop out of the sum)
- a municipality has an `analysis_year` before `year`
- a migration with the same slug already exists

The migration runs all regions in one transaction: if one region fails, nothing is updated.

## New regions

For a new region, choose the `geo_id` together with the developers: it ends up in ETLocal,
ETSource and scenario URLs, and its prefix decides under which group ETLocal lists the dataset.
Creating the dataset in ETLocal is only the first step; the region also has to be exported to
ETSource before it can be used in the model.
