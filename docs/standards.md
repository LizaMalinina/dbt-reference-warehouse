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
| N05 | A test has severity `warn` if and only if its name starts with `warn_`. This holds for singular and for generic tests; a generic test gets the name with `name:`. |
| L01 | Only staging models select from a source or a snapshot. |
| L02 | A staging model reads exactly one source table or snapshot and nothing else: no model, no seed. |
| L03 | Facts are built from intermediate models, not directly from staging. |
| L04 | Nothing selects from a mart: not an intermediate model, and not another mart. |
| M01 | Staging and intermediate models are views; marts are tables or incremental. |
| D01 | Every model has a description. |
| D02 | Every mart column has a description and a data type. |
| D03 | Every fact description states its grain as `Grain: one row per ...`. |
| C01 | Every mart enforces a model contract. |
| K01 | Every mart names its primary key column in `meta.primary_key`, and that column has `unique` and `not_null` tests that fail the build on one failing row: severity `error`, the default threshold, no `where` and no `limit`. |
| K02 | Every foreign key of a mart has `not_null` and `relationships` tests that fail the build (as for K01; a `relationships` test may carry a `where`, see "Left to review"). A column is a foreign key when its name ends in `_key`, when it has the name of another mart's primary key (`report_id` in the revenue facts), or when it carries a `relationships` test. |
| V01 | Every mart column named `*_code` or `*_status` is bound to a list of values by a test with severity `error`: `accepted_values`, `relationships` to the table that holds the list, or `unique` (alone or in `unique_combination_of_columns`) when the column is itself the list, as a natural key is. |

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
- every source declares a freshness rule

Deviations from the package defaults:

| Deviation | Where | Reason |
|---|---|---|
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
  on every foreign key of a mart (K01, K02)
- a test that fixes the values of every code and status column (V01)
- singular tests for business rules in `tests/singular/`; a test whose name
  starts with `warn_` has severity `warn` and reports a known data quality
  problem without failing the build, and no other test may warn (N05)
- unit tests for the point-in-time join in `int_annual_reports`, the merging of
  company versions, the unknown member in the two revenue models and the
  incremental branch of `fct_annual_reports`

## Left to review

No tool checks these. A reviewer does.

- A staging model only renames and types: no `where`, no expressions beyond
  casts. The graph shows a join (L02), not a filter.
- A grain statement is true, and a description is useful.
- `accepted_values` on columns that hold one of a few values but are not
  named `*_code` or `*_status` (a group, a type, a role, a category name).
  V01 only sees the two suffixes.
- The column named in `meta.primary_key` is the key the model is meant to
  have. K01 checks that it is declared and tested, not that it is the right
  column.
- A foreign key that has none of the three marks K02 looks for: a name that
  does not end in `_key`, is not another mart's primary key, and has no
  `relationships` test.
- A `relationships` test points at the right table. K02 checks that the test
  exists.
- A `where` on a `relationships` or `accepted_values` test leaves out only
  the rows it should, such as the unknown member. The checker accepts a
  filter on these two tests and cannot tell a narrow one from `1 = 0`.

## Where the checks run

| Stage | What runs |
|---|---|
| Before commit (`pre-commit install`) | whitespace and YAML hygiene, sqlfluff on changed SQL, custom standards check. The hooks install the dbt packages themselves if they are missing, so they work on a fresh clone. |
| Pull request (`.github/workflows/ci.yml`) | the same hooks on all files (`pre-commit run --all-files`), then `python run.py check`, then `python run.py build`, then `python run.py docs` |

See [standards-breach-demo.md](standards-breach-demo.md) for what a breach
looks like.
