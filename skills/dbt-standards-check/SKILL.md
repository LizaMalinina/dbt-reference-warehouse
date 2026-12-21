---
name: dbt-standards-check
description: Check a dbt project against layering, naming, documentation and key-testing standards with a deterministic script, and explain each breach. Use when the user asks to review or audit a dbt project's structure, enforce staging / intermediate / marts conventions, add standards checks to CI or pre-commit, or asks why a model breaks a modelling rule. Not for SQL style (use sqlfluff) or for data quality tests.
---

# dbt standards check

Runs `scripts/check_standards.py` from the dbt-reference-warehouse repository
against a dbt project's `manifest.json`. The script uses the Python standard
library only and never connects to a database. It is deterministic: the same
manifest gives the same result, so it can gate a pull request.

## Steps

1. **Produce a manifest** in the project to check: `dbt parse` (no connection
   needed) or any `dbt build`. The file is `target/manifest.json`.

2. **Run the check.**

   ```
   python scripts/check_standards.py --manifest path/to/target/manifest.json
   ```

   Exit status 1 means at least one breach. Each line starts with a rule id.
   To adopt the rules gradually, or for a project that follows only some of
   them, limit the run: `--rules N,L01,L02`.

3. **Explain each breach** with the rule and the smallest fix, not a rewrite.

## Rules

| Id | Rule | Typical fix |
|---|---|---|
| N01 | models live in `models/staging`, `models/intermediate` or `models/marts` | move the file |
| N02 | name prefix matches the layer: `stg_`, `int_`, `dim_` / `fct_` | rename the model |
| N03 | staging models are named `stg_<source>__<entity>` | rename |
| N04 | mart column names are snake_case | alias the column |
| N05 | a test has severity warn if and only if its name starts with `warn_` | rename the test (`name:` on a generic test) or make it fail the build |
| L01 | only staging models select from a source or snapshot | add a staging model and `ref()` it |
| L02 | a staging model reads exactly one source table or snapshot and nothing else | move the join to an intermediate model |
| L03 | facts are built from intermediate models, not directly from staging | add an intermediate model |
| L04 | nothing selects from a mart | share the logic in an intermediate model |
| M01 | staging and intermediate are views, marts are tables or incremental | change the materialisation |
| D01 | every model has a description | describe it |
| D02 | every mart column has a description and a data type | fill in the YAML |
| D03 | every fact description states its grain as `Grain: one row per ...` | state it |
| C01 | every mart enforces a contract | `contract: {enforced: true}` |
| K01 | every mart names its primary key in `meta.primary_key`, and that column has `unique` and `not_null` tests at severity error | declare the key, add the tests |
| K02 | every foreign key of a mart (named `*_key`, named like another mart's primary key, or carrying a `relationships` test) has `not_null` and `relationships` tests at severity error | add the tests |
| V01 | every mart column named `*_code` or `*_status` has an `accepted_values` or `relationships` test at severity error, or a `unique` test if it is itself the list | add the test |

## Adding it to a project

- **pre-commit:** a local hook that runs the script with `--parse`.
- **CI:** run it after `dbt parse` on every pull request and fail on a breach.
- **Exceptions:** the script has none on purpose. If a rule does not fit a
  project, exclude it with `--rules` and write down why.

## Limits to state to the user

- Rules are structural. They cannot tell whether a description is useful or a
  grain statement is true.
- K01 checks that a primary key is declared and tested, not that it is the
  right column. K02 and V01 find columns by name or by an existing test, so a
  foreign key or a code column with an unusual name is not seen.
- When changing a rule, run `scripts/test_check_standards.py`: it breaks a
  compliant manifest one rule at a time and expects exactly that rule to fire.
