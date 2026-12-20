# Demonstration: a standards breach and the CI failure it causes

The branch `demo/standards-breach` adds one file to the project and nothing
else. It is kept as an example and must not be merged.

```sql
-- models/marts/company_report_counts.sql
SELECT registrikood, COUNT(*) AS reports, MAX(aruandeaasta::int) latest_year
FROM {{ source('business_register', 'annual_reports') }}
GROUP BY 1
```

What is wrong with it:

- a mart without the `dim_` or `fct_` prefix
- it selects directly from a source, skipping staging
- no description, no declared columns, no contract, no tests
- upper-case keywords, a `::` cast, an implicit alias and `group by 1`

## How to reproduce

```
git switch demo/standards-breach
python run.py check
python run.py build
```

These are the two commands the CI workflow runs (`.github/workflows/ci.yml`),
so a pull request from this branch fails both the "Standards" and the "Build
and test" steps. The output below was captured locally on Windows with those
commands. The workflow itself has not been run on GitHub, because this
repository has not been pushed.

## `python run.py check` (exit code 1)

Progress lines of passing dbt nodes and the `Got 1 result` / `compiled code at` detail lines are removed; nothing else is edited.

```
== SQL lint (sqlfluff)
=== [dbt templater] Sorting Nodes...
=== [dbt templater] Compiling dbt project...
=== [dbt templater] Project Compiled.
== [models\marts\company_report_counts.sql] FAIL
L:   1 | P:   1 | CP01 | Keywords must be lower case. [capitalisation.keywords]
L:   1 | P:   1 | LT09 | Select targets should be on a new line unless there is
                       | only one select target. [layout.select_targets]
L:   1 | P:  22 | CP03 | Function names must be lower case.
                       | [capitalisation.functions]
L:   1 | P:  31 | CP01 | Keywords must be lower case. [capitalisation.keywords]
L:   1 | P:  43 | CP03 | Function names must be lower case.
                       | [capitalisation.functions]
L:   1 | P:  47 | CV11 | Used type casting style is different from the preferred
                       | type casting style. [convention.casting_style]
L:   1 | P:  66 | AL02 | Implicit/explicit aliasing of columns. [aliasing.column]
L:   2 | P:   1 | CP01 | Keywords must be lower case. [capitalisation.keywords]
L:   3 | P:   1 | AM06 | Inconsistent column references in 'GROUP BY/ORDER BY'
                       | clauses. [ambiguous.column_references]
L:   3 | P:   1 | CP01 | Keywords must be lower case. [capitalisation.keywords]
L:   3 | P:   7 | CP01 | Keywords must be lower case. [capitalisation.keywords]
All Finished!

== Project structure (dbt-project-evaluator)
13:25:11  Running with dbt=1.12.8
13:25:12  Registered adapter: duckdb=1.12.0
13:25:13  Found 65 models, 201 data tests, 6 seeds, 1 snapshot, 5 sources, 746 macros, 1 unit test
13:25:13  Concurrency: 4 threads (target='dev')
13:25:19  31 of 76 FAIL 1 is_empty_fct_model_naming_conventions_ ......................... [FAIL 1 in 0.12s]
13:25:19  32 of 76 FAIL 1 valid_documentation_coverage ................................... [FAIL 1 in 0.08s]
13:25:19  38 of 76 FAIL 1 is_empty_fct_undocumented_models_ .............................. [FAIL 1 in 0.08s]
13:25:20  64 of 76 FAIL 1 is_empty_fct_marts_or_intermediate_dependent_on_source_ ........ [FAIL 1 in 0.06s]
13:25:21  70 of 76 FAIL 1 is_empty_fct_source_fanout_ .................................... [FAIL 1 in 0.09s]
13:25:21  75 of 76 FAIL 1 is_empty_fct_missing_primary_key_tests_ ........................ [FAIL 1 in 0.08s]
13:25:21  76 of 76 FAIL 1 valid_test_coverage ............................................ [FAIL 1 in 0.07s]
13:25:21  Finished running 1 seed, 43 table models, 28 data tests, 4 view models in 0 hours 0 minutes and 7.55 seconds (7.55s).
13:25:21  Completed with 7 errors, 0 partial successes, and 0 warnings:
13:25:21  [ERROR]: in test is_empty_fct_model_naming_conventions_ (models\marts\structure\structure.yml)
13:25:21  [ERROR]: in test valid_documentation_coverage (models\marts\documentation\documentation.yml)
13:25:21  [ERROR]: in test is_empty_fct_undocumented_models_ (models\marts\documentation\documentation.yml)
13:25:21  [ERROR]: in test is_empty_fct_marts_or_intermediate_dependent_on_source_ (models\marts\dag\dag.yml)
13:25:21  [ERROR]: in test is_empty_fct_source_fanout_ (models\marts\dag\dag.yml)
13:25:21  [ERROR]: in test is_empty_fct_missing_primary_key_tests_ (models\marts\tests\testing.yml)
13:25:21  [ERROR]: in test valid_test_coverage (models\marts\tests\testing.yml)
13:25:21  Done. PASS=69 WARN=0 ERROR=7 SKIP=0 NO-OP=0 REUSED=0 TOTAL=76

== Naming, layering and documentation rules (scripts/check_standards.py)
4 standards breach(es) in 18 models:
  N02 company_report_counts: models in marts/ must be named dim_* or fct_*
  L01 company_report_counts: marts models must not select from a source (business_register.annual_reports); read a staging model instead
  D01 company_report_counts: model has no description
  K01 company_report_counts: no columns declared, so no primary key is tested

== Summary
  FAIL  sqlfluff lint
  FAIL  dbt-project-evaluator
  FAIL  custom standards
```

## `python run.py build` (exit code 1)

End of the output. The contract on `models/marts` stops the model from being
built at all.

```
13:26:30  Completed with 1 error, 0 partial successes, and 1 warning:
13:26:30  [ERROR]: in model company_report_counts (models\marts\company_report_counts.sql)
13:26:30    Compilation Error in model company_report_counts (models\marts\company_report_counts.sql)
  This model has an enforced contract, and its 'columns' specification is missing
13:26:30  [WARNING]: in test warn_destination_revenue_differs_from_activity_revenue (tests\singular\warn_destination_revenue_differs_from_activity_revenue.sql)
13:26:30  [WARNING]: Got 189 results, configured to warn if != 0
13:26:30  Done. PASS=192 WARN=1 ERROR=1 SKIP=0 NO-OP=0 REUSED=0 TOTAL=194
FAILED: dbt build --exclude resource_type:snapshot package:dbt_project_evaluator dbt_project_evaluator_exceptions
```

## What each tool caught

| Breach | sqlfluff | dbt-project-evaluator | custom check | dbt build |
|---|---|---|---|---|
| Missing `dim_` / `fct_` prefix | | `fct_model_naming_conventions` | N02 | |
| Mart selects from a source | | `fct_marts_or_intermediate_dependent_on_source`, `fct_source_fanout` | L01 | |
| No description | | `fct_undocumented_models`, documentation coverage | D01 | |
| No primary key test | | `fct_missing_primary_key_tests`, test coverage | K01 | |
| No column contract | | | | contract error |
| SQL style | CP01, CP03, CV11, AL02, AM06, LT09 | | | |
