# dbt reference warehouse

A small, complete data warehouse built with dbt: staging, intermediate and
marts layers, a Kimball star schema with a Type 2 dimension, and modelling
standards that are checked by tools in CI instead of described in a wiki.

It runs locally on DuckDB with no setup. The data is real open data of the
Estonian e-Business Register: annual reports of a sample of 2,374 companies
for fiscal years 2019 to 2025.

## Run it

Python 3.11 or newer is required.

```
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python run.py build
```

`python run.py build` installs the dbt packages, lands `data/raw` in
`warehouse.duckdb`, replays eight company deliveries through the snapshot,
checks source freshness and runs every seed, model, snapshot and test, then
runs the incremental fact a second time. It takes about a minute and a half;
the main run ends with `PASS=248 WARN=1 ERROR=0`. The one warning is intended,
see [Known limits](#known-limits).

A second `python run.py build` takes about a third of the time: a delivery
that is landed and in the snapshot is skipped. A delivery is done when the
snapshot has seen it, not when it was landed, so a build that stopped between
the two steps is picked up by the next one. Add `--fresh` to delete the
database and start over.

Other commands:

| Command | What it does |
|---|---|
| `python run.py check` | sqlfluff, dbt-project-evaluator, the custom standards checks, their own tests, and the column lineage check |
| `python run.py lineage` | compiles the models and rewrites `target/column_lineage.json`, `docs/data-dictionary.md` and the ODCS contract in `contracts/` |
| `python run.py docs` | generates the dbt docs site in `target/` (`dbt docs serve` to browse) |
| `pre-commit install` | runs lint and standards checks before each commit |

## Model

```mermaid
erDiagram
    dim_company ||--o{ fct_annual_reports : company_key
    dim_report_profile ||--o{ fct_annual_reports : report_profile_key
    dim_date ||--o{ fct_annual_reports : "period_end_date_key, submitted_date_key"
    dim_company ||--o{ fct_revenue_by_activity : company_key
    dim_activity ||--o{ fct_revenue_by_activity : activity_key
    dim_date ||--o{ fct_revenue_by_activity : period_end_date_key
    dim_company ||--o{ fct_revenue_by_destination : company_key
    dim_destination ||--o{ fct_revenue_by_destination : destination_key
    dim_date ||--o{ fct_revenue_by_destination : period_end_date_key

    dim_company {
        varchar company_key PK
        varchar registry_code
        varchar company_name
        varchar status_name
        varchar municipality_name
        varchar county_name
        varchar size_category_name
        date valid_from
        date valid_to
        boolean is_current
    }
    dim_activity {
        varchar activity_key PK
        varchar classification_version
        varchar activity_code
        varchar section_name
    }
    dim_destination {
        varchar destination_key PK
        varchar destination_code
        varchar destination_group
    }
    dim_report_profile {
        varchar report_profile_key PK
        varchar consolidation_status
        varchar audit_status
        varchar reporting_size_category_name
    }
    dim_date {
        integer date_key PK
        date date_day
    }
    fct_annual_reports {
        bigint report_id PK
        integer fiscal_period_days
        integer days_to_submit
    }
    fct_revenue_by_activity {
        varchar revenue_by_activity_key PK
        bigint report_id
        bigint revenue_eur
    }
    fct_revenue_by_destination {
        varchar revenue_by_destination_key PK
        bigint report_id
        bigint revenue_eur
    }
```

| Table | Grain | Rows |
|---|---|---|
| `fct_annual_reports` (incremental) | one row per filed annual report | 10,344 |
| `fct_revenue_by_activity` | one row per annual report and activity code | 10,610 |
| `fct_revenue_by_destination` | one row per annual report and destination | 5,741 |
| `dim_company` (Type 2) | one row per company and version, plus the unknown company | 4,196 |
| `dim_activity` | one row per classification version and activity code, plus the unknown activity | 2,122 |
| `dim_destination` | one row per country or remainder group, plus the unknown destination | 93 |
| `dim_report_profile` (junk dimension) | one row per combination of report attributes | 13 |
| `dim_date` | one row per day from 2018 to 2027; the range is fixed in `dbt_project.yml` | 3,652 |

`dim_company`, `dim_date` and `report_id` are shared by all three facts.

### Layers

```
data/raw/*.csv ──load──> raw.*  (text columns, publisher's Estonian names)
                          │
   snapshots/   snap_business_register__company_states   (Type 2 history)
                          │
   models/staging/        stg_business_register__*        rename and type only
                          │
   models/intermediate/   int_company_versions            labels, validity intervals, surrogate key
                          int_activities, int_destinations  surrogate key and unknown member
                          int_annual_reports              point-in-time join to the company version
                          int_report_revenue_by_*         keys, de-duplication
                          int_date_spine
                          │
   models/marts/          dim_* and fct_*                 tables with enforced contracts
```

### The Type 2 dimension

The landing table `raw.company_states` keeps every delivery: rows are appended
with the time they were landed (`_loaded_at`) and the file they came from
(`_source_file`), and are never changed. The snapshot reads one delivery: the
one the build names, or the latest. Run for each one in date order, it
compares that delivery with what it recorded before and
writes a new version when name, legal form, status,
municipality, county or size category changed (in this extract only the last
four ever do, see Known limits). `int_company_versions` turns the snapshot into
dimension rows with a half-open interval (`valid_from` inclusive, `valid_to`
exclusive) and a surrogate key. Facts join to the version that was valid on the
last day of the fiscal period, so a report for 2021 is attributed to the size
category and county the company had at the end of 2021, not today's.

Versions that become identical after cleaning are merged. 1,397 of the 2,374
companies have more than one version.

### Missing dimension members and incremental loading

Every dimension except `dim_date` and the junk dimension has an "unknown" row
with the key from `macros/unknown_member_key.sql`. Each of these dimensions
gets its surrogate key and its unknown row from one intermediate model
(`int_company_versions`, `int_activities`, `int_destinations`); the mart only
selects, and the models that feed the facts join to the same intermediate
model, so a key formula exists in one place. They use left joins and fall back
to the unknown key, so a report whose company, activity code or destination is
missing is kept instead of being dropped by an inner join. Three `warn_`
tests report such rows without failing the build. In this extract no fact row
uses the unknown company or activity; unit tests on `int_annual_reports` and
the two `int_report_revenue_by_*` models cover the case.

`fct_annual_reports` is built incrementally. A run loads every report that is
not in the table yet, whenever it was filed, and loads again every report
whose keys or measures differ from what the table holds: a report corrected at
the source, or one loaded before its company was known. A filing date is not
used as a watermark, because a report can arrive with an earlier date than one
already loaded. A unit test covers the incremental branch, a singular test
compares the fact with the reports column by column, and `run.py build` runs
the model twice; the second run adds no rows.

The two revenue facts carry `report_profile_key` and `fiscal_year` of their
report, so that consolidated and unconsolidated reports can be kept apart
without joining one fact to another.

## Column lineage and data dictionary

`scripts/column_lineage.py` traces every column back to the source and seed
columns it is computed from. It parses the compiled SQL of each model, follows
the column through CTEs, joins and unions to the relations the model selects
from, and repeats that for every model in dependency order. It queries no
database and infers nothing from names. A column it cannot trace is reported as
unresolved. It is written in Python and uses the `sqlglot` SQL parser.

Each column gets a kind: copied, renamed, derived, constant (a literal; the
value is shown), generated (computed without reading any column's value, such
as the days of the date dimension or `count(*)`) or unresolved. A literal that
reaches a column unchanged through a union, such as the row of the unknown
member, is listed next to the source columns. A literal inside a computation
(a `case` or `coalesce`) is part of that computation and is not listed.

Run `python run.py lineage` first: the two commands read the compiled
project, and the last step of a build compiles one model only.

```
python scripts/column_lineage.py --upstream fct_annual_reports.days_to_submit
fct_annual_reports.days_to_submit: derived
  directly from int_annual_reports.days_to_submit
  source column  business_register.annual_reports.esitatud_kpv
  source column  business_register.annual_reports.period_end

python scripts/column_lineage.py --impact business_register.annual_reports.registrikood
2 column(s) are computed from business_register.annual_reports.registrikood:
  int_annual_reports.registry_code
  stg_business_register__annual_reports.registry_code
1 model(s) use it to join, filter, group or order their rows (this is not lineage):
  int_annual_reports: join on stg_business_register__annual_reports.registry_code
```

`--impact` answers two different questions and keeps them apart. Which columns
are computed from this one is lineage. Which models use it to decide their
rows (a join key, a filter, a group by) is not lineage, but dropping or
changing the column breaks those models all the same; the column is followed
through renames first, so a join on a renamed copy counts. Columns of models
that could not be traced are listed separately as possibly affected.

The lineage is written in three forms:

| Output | For |
|---|---|
| `target/column_lineage.json` | tools: every model and column with its kind, direct parents, source columns and constants |
| [docs/data-dictionary.md](docs/data-dictionary.md) | people: every mart column with its type, description and what it is made from |
| [contracts/reference_warehouse.odcs.yaml](contracts/reference_warehouse.odcs.yaml) | consumers and catalogues: a data contract in the Open Data Contract Standard |

`python run.py check` fails when the dictionary or the contract is out of date
or when a mart column cannot be traced, so neither can drift from the SQL.

### Data contract (ODCS)

`scripts/odcs_contract.py` writes one contract for the marts in the
[Open Data Contract Standard](https://github.com/bitol-io/open-data-contract-standard),
version 3.2.0, and validates it against the JSON schema of the standard (a copy
is in `scripts/odcs/`). Everything in it is taken from the project:

| In the contract | Taken from |
|---|---|
| tables, columns, types, descriptions, grain | the dbt model contracts and descriptions |
| `primaryKey`, `required`, `unique` | `meta.primary_key` of the model, `unique` and `not_null` tests |
| `quality` rules | `not_null`, `unique` and `accepted_values` tests with severity error |
| `relationships` | `relationships` tests between marts |
| `transformSourceObjects`, `transformDescription`, and the custom properties `lineageKind`, `sourceColumns`, `constantValues` | the column lineage |

Not in the contract, because the project does not state them: owners, service
levels, servers and prices. Singular tests are not translated into rules.

What it does not do: columns that only decide which rows are joined or kept
(join keys, filters) are not part of a column's lineage, and the columns a
snapshot adds are traced from its configuration, not from SQL.

It never reports a guess as a fact. If a model's SQL cannot be analysed, its
columns are marked unresolved and the note lists the relations the model
selects from, as places to verify by hand; they are not listed as sources.
Also unresolved rather than guessed: two output columns with one name, a
column read only from the model's own table, and a column the parent does not
have. The scripts refuse to run on a manifest in which some models have no
compiled SQL. The output is deterministic: the same manifest always gives the
same files.

Tested on DuckDB only. Adapter names are mapped to SQL dialects for SQL Server,
Synapse and Fabric, but no manifest from those platforms, or from Snowflake,
has been run through it.

## Data

| | |
|---|---|
| Source | Estonian e-Business Register open data, https://avaandmed.ariregister.rik.ee/en/downloading-open-data |
| Publisher | Centre of Registers and Information Systems (RIK) |
| Licence | Creative Commons Attribution 4.0 (CC BY 4.0), as linked from the download page |
| Downloaded | 2026-12-20; annual report files with data up to 2026-11-30 |
| Fetch script | [`scripts/fetch_data.py`](scripts/fetch_data.py) (standard library only; downloads about 270 MB) |
| Extract | [`data/raw/`](data/raw), 3.3 MB; file list and row counts in `data/raw/extract_manifest.json` |

The extract keeps companies whose registry code modulo 120 equals 7 and whose
legal form is OÜ, AS, TÜ, UÜ or TÜH. Sole proprietors, street addresses,
contact details, officers and shareholders are not extracted. Company names
are real and public.

Section names in `seeds/seed_nace_divisions.csv` are those used by Statistics
Estonia tables ER005 and ER006 (https://andmed.stat.ee). The other seeds are
translations and mappings maintained by hand.

To refresh the extract: `python scripts/fetch_data.py`. The names of the three
annual report files contain a date and must be updated in the script when the
publisher issues a new cut.

## Standards and how they are enforced

The full list is in [docs/standards.md](docs/standards.md). In short:

| Standard | Enforced by |
|---|---|
| `stg_`, `int_`, `dim_`, `fct_` prefixes matching the folder | `scripts/check_standards.py` (N01 to N03), dbt-project-evaluator |
| Only staging reads sources; no mart selects from a source | `scripts/check_standards.py` (L01, L02), dbt-project-evaluator |
| Every model documented; every mart column described and typed | `scripts/check_standards.py` (D01, D02), dbt-project-evaluator |
| Every fact states its grain | `scripts/check_standards.py` (D03) |
| Marts have enforced contracts and are tables | `scripts/check_standards.py` (C01, M01), dbt at build time |
| Dependencies point one way; nothing reads a mart | `scripts/check_standards.py` (L04) |
| Every mart declares its primary key; `unique` + `not_null` on it, `not_null` + `relationships` on foreign keys, all at severity error | `scripts/check_standards.py` (K01, K02), dbt-project-evaluator |
| Code and status columns are bound to a list of values by a test | `scripts/check_standards.py` (V01) |
| Only tests named `warn_` may warn | `scripts/check_standards.py` (N05) |
| SQL style, including no `::` casts | sqlfluff (`.sqlfluff`) |
| Every mart column traces to source columns; the data dictionary is current | `scripts/column_lineage.py --check` |
| The ODCS contract is valid against the standard's schema and current | `scripts/odcs_contract.py --check` |
| Completeness, conformance, reconciliation, business rules | singular tests in `tests/singular/`, five unit tests |

Where they run:

- **Locally:** `python run.py check`, or automatically with `pre-commit install`.
- **On every pull request:** `.github/workflows/ci.yml` runs the pre-commit
  hooks on all files, then `python run.py check`, `python run.py build` and
  `python run.py docs` on Ubuntu; any breach fails the job.

[docs/standards-breach-demo.md](docs/standards-breach-demo.md) shows a breach
(branch `demo/standards-breach`) and the failure output it produces.

## Licence

The code is under the MIT licence, see [LICENSE](LICENSE). The data in
`data/raw` is not covered by it: it is open data of the Estonian e-Business
Register under CC BY 4.0, see [Data](#data).

## Other documents

- [docs/architecture.md](docs/architecture.md): the layers as a medallion architecture and as ports and adapters.
- [docs/adr/0001-platform-choice.md](docs/adr/0001-platform-choice.md): choosing between Fabric, Snowflake, Databricks and PostgreSQL.
- [docs/fabric-target.md](docs/fabric-target.md): the untested Microsoft Fabric Warehouse target and what is expected to differ.

## Known limits

- **The Type 2 history is rebuilt, not observed.** The register publishes only
  the current state of a company. The eight deliveries in
  `data/raw/company_states/` were rebuilt by the fetch script for each 31
  December from 2019 to 2025 and for the download date, from records with real
  dates: the status history, and the address and size category stated in each
  year's annual report. In production the snapshot would run after each real
  delivery.
- **Names and legal forms have no history.** Past names are not in the open
  data, so every version of a company shows its current name.
- **Yearly grain of change.** A change is dated to the delivery that first
  showed it. Two changes within one year appear as one, and a report with a
  fiscal year ending mid-year joins to the version from the previous year end.
- **Survivorship.** Companies deleted from the register before the download
  date are not in the general data file and therefore not in the extract.
- **Unknown locations.** 557 company versions have municipality and county
  `Unknown`, because no annual report had stated an address by then.
- **One intended warning.** For 189 reports the revenue by destination and the
  revenue by activity differ by more than one euro in the published data.
  `warn_destination_revenue_differs_from_activity_revenue` reports this
  without failing the build.
- **A report deleted at the source stays in the fact.** The incremental
  load adds and corrects rows; it does not remove them. The build fails on
  it (`assert_every_staged_report_is_in_the_fact`), and
  `dbt build --full-refresh` removes the row.
- **As-of counts.** A company's first version is valid from 1900-01-01, so a
  count of companies as of a date must also filter on `first_registered_on`.
- **Freshness only warns.** Every landed row has a load time in UTC and
  `dbt source freshness` runs in the build, with a warning after seven days
  and no error threshold. A fresh build lands the files itself, so the check
  passes; a repeat build more than a week later warns for `company_states`,
  whose deliveries are not landed again. The check becomes meaningful when a
  schedule lands the data.
- **A delivery that arrives out of date order is not handled.** The snapshot
  reads the delivery with the latest as-of date, so an older file landed later
  is kept in the landing table and ignored by the snapshot.
- **EU membership** in `dim_destination` is as of 2026 and not time-dependent.
- **Fabric target is untested** (#5); only `dbt parse` has been run against
  the adapter. See [docs/fabric-target.md](docs/fabric-target.md).
- **Tool versions.** Pinned to dbt Core 1.12 and dbt-project-evaluator 1.4.1,
  because evaluator 2.x requires dbt Core v2 (#6).
