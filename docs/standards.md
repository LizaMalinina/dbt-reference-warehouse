# Modelling standards

Every rule in the tables under "Rules and where they are enforced" is checked
by a tool. `python run.py check` runs all of them; CI runs the same command on
every pull request and fails on any breach. What tools cannot check is listed
separately under "Left to review".

## Layers

| Layer | Folder | Prefix | Materialised as | May read from |
|---|---|---|---|---|
| Staging | `models/staging/<source>/` | `stg_<source>__<entity>` | view | exactly one source table or snapshot, nothing else |
| Intermediate | `models/intermediate/` | `int_` | view | staging, intermediate, seeds |
| Marts | `models/marts/` | `dim_`, `fct_` | table or incremental, with enforced contract | intermediate, seeds; dimensions may read staging |

Staging renames and types columns and does nothing else. Joins, filters,
de-duplication and derived values belong in intermediate models. The checker
enforces the part of this that shows in the dependency graph (L02); the rest
is under "Left to review".

## Rules and where they are enforced

### Custom checks (`scripts/check_standards.py`)

| Id | Rule |
|---|---|
| N01 | Every model lives in `models/staging`, `models/intermediate` or `models/marts`. |
| N02 | The model name prefix matches its layer (`stg_`, `int_`, `dim_` / `fct_`). |
| N03 | Staging models are named `stg_<source>__<entity>`. |
| N04 | Mart column names are snake_case. |
| L01 | Only staging models select from a source or a snapshot. |
| L02 | A staging model reads exactly one source table or snapshot and nothing else: no model, no seed. |
| L03 | Facts are built from intermediate models, not directly from staging. |
| L04 | Nothing selects from a mart: not an intermediate model, and not another mart. |
| M01 | Staging and intermediate models are views; marts are tables or incremental. |
| D01 | Every model has a description. |
| D02 | Every mart column has a description and a data type. |
| D03 | Every fact description states its grain as `Grain: one row per ...`. |
| C01 | Every mart enforces a model contract. |
| K01 | The first column of a mart is its primary key and has `unique` and `not_null` tests with severity `error`. |
| K02 | Every other `*_key` column of a fact has `not_null` and `relationships` tests with severity `error`. |

The checker has its own tests: `scripts/test_check_standards.py` breaks a
compliant manifest one rule at a time and asserts that exactly that rule
fires, and that every rule in the table above has such a case.

The checker also works on other projects: `--manifest path/to/manifest.json`
checks any dbt project's manifest, and `--rules N,L01,L02` limits the check to
some rules or rule groups.

### Column lineage (`scripts/column_lineage.py --check`)

| Id | Rule |
|---|---|
| T01 | Every mart column can be traced, through the compiled SQL of all models in between, to source or seed columns, or is a constant or generated value. A mart whose columns cannot be read at all fails too. |
| T02 | `docs/data-dictionary.md` equals what the script generates from the current SQL and descriptions. |
| T03 | `contracts/reference_warehouse.odcs.yaml` is valid against the ODCS 3.2.0 JSON schema and equals what `scripts/odcs_contract.py` generates today. |

### dbt-project-evaluator

The package's own rules run as dbt tests with severity `error`. The ones this
project relies on most:

- model naming conventions and model directories
- no mart or intermediate model depends on a source
- no staging model depends on another staging model, or on a mart
- no source feeds more than one model (source fanout)
- every model has a primary key test
- every model and every source table is documented
- test coverage and documentation coverage are 100 %
- no hard-coded table references

Deviations from the package defaults:

| Deviation | Where | Reason |
|---|---|---|
| `fct_sources_without_freshness` disabled | `dbt_project.yml` | The sources are static open data files with no load timestamp. Enable it once a source is loaded on a schedule. |
| `int_date_spine` excluded from `fct_root_models` | `seeds/dbt_project_evaluator_exceptions.csv` | Generated from a date spine; it has no upstream model by design. |
| `stg_business_register__report_revenue_by_country` excluded from `fct_missing_primary_key_tests` | same file | The source repeats a destination within a report, so there is no unique key at staging level. Uniqueness is established and tested in `int_report_revenue_by_destination`. |

An exception needs a row in the exceptions seed with a written reason, so it
shows up in code review.

### SQL style (sqlfluff, `.sqlfluff`)

- dbt templater, DuckDB dialect, lines up to 110 characters
- lower-case keywords, functions, identifiers and types
- explicit `as` for table and column aliases
- explicit column names in `group by` and `order by`
- `cast(x as type)` only; the `::` shorthand is rejected because it does not
  exist in T-SQL
- excluded: AM04 (`select *` from a CTE is the house style for import and final
  CTEs) and ST06 (column order follows meaning, not complexity)

### Tests required by the rules above

- `unique` and `not_null` on every primary key, `not_null` and `relationships`
  on every fact foreign key (K01, K02)
- `accepted_values` on code and status columns
- singular tests for business rules in `tests/singular/`; a test whose name
  starts with `warn_` has severity `warn` and reports a known data quality
  problem without failing the build
- unit tests for the point-in-time join in `int_annual_reports`, the merging of
  company versions, and the unknown member in the two revenue models

## Left to review

No tool checks these. A reviewer does.

- A staging model only renames and types: no `where`, no expressions beyond
  casts. The graph shows a join (L02), not a filter.
- A grain statement is true, and a description is useful.
- `accepted_values` on code and status columns.
- A test whose name starts with `warn_` is the only kind allowed to warn.
- K01 trusts that the first declared column is the primary key, and K02 only
  sees columns named `*_key`.

## Where the checks run

| Stage | What runs |
|---|---|
| Before commit (`pre-commit install`) | whitespace and YAML hygiene, sqlfluff on changed SQL, custom standards check |
| Pull request (`.github/workflows/ci.yml`) | `python run.py check`, then `python run.py build`, then `python run.py docs` |

See [standards-breach-demo.md](standards-breach-demo.md) for what a breach
looks like.
