# Microsoft Fabric Warehouse target (untested)

**Status: this target has never been connected to a Fabric Warehouse.** No
model, seed, snapshot or test has been run on it.

What has been checked: with `dbt-fabric` 1.12.0 installed,
`dbt parse --target fabric` succeeds, and the parsed manifest shows the
Fabric-specific contract type (`dim_company.is_current` becomes `bit`). Parsing
proves the project and its packages load under the adapter. It does not prove
that any SQL runs.

## Setup

```
pip install -r requirements.txt -r requirements-fabric.txt
```

Set these environment variables (read by the `fabric` output in
`profiles.yml`): `FABRIC_SQL_ENDPOINT`, `FABRIC_WAREHOUSE`,
`FABRIC_TENANT_ID`, `FABRIC_CLIENT_ID`, `FABRIC_CLIENT_SECRET`. The profile uses
service principal authentication; `dbt-fabric` supports Microsoft Entra ID
methods only. Check the `driver` line of the profile against the adapter
version you install: the 1.12 README says the adapter bundles its own driver.

`python run.py build` does not work on this target, because its loading step is
DuckDB-only. Run the steps yourself:

1. Land `data/raw/*.csv` as text columns in a `raw` schema (pipeline or
   `COPY INTO`), and add two columns to every row: `_loaded_at` (the load
   time) and `_source_file` (the file name). For the Type 2 history, append
   each file in `data/raw/company_states/` in date order to
   `raw.company_states` and run `dbt snapshot --target fabric` after each one.
2. `dbt deps`
3. `dbt build --target fabric --exclude resource_type:snapshot package:dbt_project_evaluator dbt_project_evaluator_exceptions`

## What was written with Fabric in mind

| Area | DuckDB | Fabric (not run) |
|---|---|---|
| `dd.mm.yyyy` dates | `strptime` | `convert(date, x, 104)` via `parse_dmy_date` |
| Boolean columns | `boolean` | `bit` via `to_boolean`; conditions via `is_true` |
| Contract type of `is_current` | `boolean` | `bit`, chosen in the YAML by `target.type` |
| Quarter of a date | `quarter()` | `datepart(quarter, x)` via `quarter_of_year` |
| Text columns in contracts | `varchar(n)` (length ignored) | `varchar(n)`; a bare `varchar` would be one character |
| Casts | `cast(x as type)` | same; sqlfluff rejects `::` |
| Date spine | own model `int_date_spine` | avoids CTEs nested inside a CTE |
| Flags in marts | text values such as `Audited` / `Not audited` | same; avoids `bit` in most marts |
| Intermediate models | views | views; ephemeral is unsupported by `dbt-fabric` |

## Expected differences and risks

Listed from the Fabric and `dbt-fabric` documentation, not from a run.

1. **Raw loading.** `macros/load_raw_table.sql` raises an error on any target
   other than DuckDB. Landing is outside this project on Fabric.
2. **Snapshot timestamps.** `as_of_date` is landed as text, so
   `dbt_valid_from` and `dbt_valid_to` are text in the snapshot and cast to
   `date` in staging. This works on DuckDB; the snapshot materialisation of
   `dbt-fabric` has not been exercised with a text `updated_at`.
3. **Hash keys.** `dbt_utils.generate_surrogate_key` returns a 32-character
   MD5 string on DuckDB. `dbt-fabric` ships its own implementations of the
   hashing macros; the returned type and length need checking against the
   `varchar(32)` contracts.
4. **Contracts.** According to the `dbt-fabric` documentation only `not_null`
   is checked on Fabric and primary or foreign keys are not enforced. The
   data tests still run, so key integrity is tested, not constrained.
5. **Text and collation.** Fabric has no `nvarchar`. Estonian characters
   (õ, ä, ö, ü, š, ž) in names and seeds rely on a UTF-8 collation of the
   warehouse, and `accepted_values` tests on values such as `OÜ` depend on it.
6. **Functions assumed to exist with the same meaning in T-SQL:** `year`,
   `month`, `day`, `substring`, `replace`, `coalesce`, `abs`, `row_number`,
   `lead`, `full outer join`. `dbt.datediff` and `dbt.date_trunc` are
   dispatched by the adapter.
7. **Nested CTEs.** The `dbt-fabric` documentation says nested CTEs are not
   supported in model materialisations. Models here use sequential CTEs only,
   but dbt wraps test queries and unit test fixtures in its own SQL; the unit
   test in `models/intermediate/_intermediate__models.yml` is the most likely
   thing to need adjusting.
8. **Seeds.** Column types are inferred by dbt; `division_code` is forced to
   `varchar(2)` to keep leading zeros. Other seed columns may need explicit
   types on Fabric.
9. **dbt-project-evaluator.** Version 1.4.1 parses under `dbt-fabric` but has
   not been run there. Project structure does not depend on the platform, so
   running it on the DuckDB target in CI is sufficient.
10. **Lint dialect.** `.sqlfluff` uses the DuckDB dialect. A team developing
    against Fabric should lint with `dialect = tsql`.
11. **dbt version.** `dbt-fabric` 1.12 requires dbt Core 1.12 and Python 3.11
    to 3.13. At the time of writing the dbt Core v2 upgrade guide does not list
    a Fabric adapter.

## Suggested first run

Run `dbt debug --target fabric`, then seeds, then one staging model, then the
snapshot, and fix forward from the first error. Record what had to change in
this file and remove the "untested" label only when `dbt build` passes.
