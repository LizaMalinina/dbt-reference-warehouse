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

The CI workflow (`.github/workflows/ci.yml`) runs these two commands, after
the pre-commit hooks and before the documentation step, so a pull request
from this branch fails the "Pre-commit hooks", "Standards" and "Build and
test" steps. Pull request #1 is that branch, and its CI run on GitHub fails.

The output below was captured locally on Windows on 21 December 2026, with
the one file above added to the project as it was that day. Counts of models
and tests grow as the project grows; the breaches and the tools that report
them stay the same.

## `python run.py check` (exit code 1)

Progress lines of passing dbt nodes, the `Got 1 result` and `compiled code at`
detail lines and dbt's macro call stack are removed; nothing else is edited.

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
07:59:47  Running with dbt=1.12.8
07:59:48  Registered adapter: duckdb=1.12.0
07:59:49  Found 69 models, 1 snapshot, 247 data tests, 6 seeds, 5 sources, 753 macros, 5 unit tests
07:59:49  Concurrency: 4 threads (target='dev')
07:59:55  31 of 78 FAIL 1 valid_documentation_coverage ................................... [FAIL 1 in 0.13s]
07:59:55  33 of 78 FAIL 1 is_empty_fct_model_naming_conventions_ ......................... [FAIL 1 in 0.06s]
07:59:55  36 of 78 FAIL 1 is_empty_fct_undocumented_models_ .............................. [FAIL 1 in 0.06s]
07:59:56  66 of 78 FAIL 1 is_empty_fct_marts_or_intermediate_dependent_on_source_ ........ [FAIL 1 in 0.08s]
07:59:56  72 of 78 FAIL 1 is_empty_fct_source_fanout_ .................................... [FAIL 1 in 0.07s]
07:59:56  77 of 78 FAIL 1 is_empty_fct_missing_primary_key_tests_ ........................ [FAIL 1 in 0.09s]
07:59:56  78 of 78 FAIL 1 valid_test_coverage ............................................ [FAIL 1 in 0.06s]
07:59:57  Finished running 1 seed, 44 table models, 29 data tests, 4 view models in 0 hours 0 minutes and 7.58 seconds (7.58s).
07:59:57  Completed with 7 errors, 0 partial successes, and 0 warnings:
07:59:57  [ERROR]: in test valid_documentation_coverage (models\marts\documentation\documentation.yml)
07:59:57  [ERROR]: in test is_empty_fct_model_naming_conventions_ (models\marts\structure\structure.yml)
07:59:57  [ERROR]: in test is_empty_fct_undocumented_models_ (models\marts\documentation\documentation.yml)
07:59:57  [ERROR]: in test is_empty_fct_marts_or_intermediate_dependent_on_source_ (models\marts\dag\dag.yml)
07:59:57  [ERROR]: in test is_empty_fct_source_fanout_ (models\marts\dag\dag.yml)
07:59:57  [ERROR]: in test is_empty_fct_missing_primary_key_tests_ (models\marts\tests\testing.yml)
07:59:57  [ERROR]: in test valid_test_coverage (models\marts\tests\testing.yml)
07:59:57  Done. PASS=71 WARN=0 ERROR=7 SKIP=0 NO-OP=0 REUSED=0 TOTAL=78

== Naming, layering and documentation rules (scripts/check_standards.py)
4 standards breach(es) in 21 models:
  N02 company_report_counts: models in marts/ must be named dim_* or fct_*
  L01 company_report_counts: marts models must not select from a source or snapshot (business_register.annual_reports); read a staging model instead
  D01 company_report_counts: model has no description
  K01 company_report_counts: marts must name their primary key column in meta.primary_key

== Tests of the standards checker, the lineage script and the contract generator (pytest)
.................................................F...................... [ 76%]
......................                                                   [100%]
================================== FAILURES ===================================
____________ test_the_project_itself_passes_when_a_manifest_exists ____________

    def test_the_project_itself_passes_when_a_manifest_exists():
        """Against the real manifest of this repository, if a dbt command has produced one."""
        import json
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / "target" / "manifest.json"
        if not path.exists():
            pytest.skip("no target/manifest.json: run `dbt parse` first")
        count, breaches = check(json.loads(path.read_text(encoding="utf-8")))
>       assert count >= 18 and breaches == []
E       AssertionError: assert (21 >= 18 and ['N02 company....primary_key'] == []
E
E         Left contains 4 more items, first extra item: 'N02 company_report_counts: models in marts/ must be named dim_* or fct_*'
E         Use -v to get more diff)

scripts\test_check_standards.py:345: AssertionError
=========================== short test summary info ===========================
FAILED scripts/test_check_standards.py::test_the_project_itself_passes_when_a_manifest_exists
1 failed, 93 passed in 2.72s

== Compile the models (dbt compile)

== Column lineage and data dictionary (scripts/column_lineage.py --check)
docs/data-dictionary.md is out of date: run `python run.py lineage` and commit the result

== Summary
  FAIL  sqlfluff lint
  FAIL  dbt-project-evaluator
  FAIL  custom standards
  FAIL  checker self-tests
  FAIL  column lineage
```

The last step fails because the new model is not in the committed data
dictionary: a model cannot be added without documenting where its columns
come from.

## `python run.py build` (exit code 1)

End of the output of the main run. The contract on `models/marts` stops the
model from being built at all.

```
08:00:33  Completed with 1 error, 0 partial successes, and 1 warning:
08:00:33  [ERROR]: in model company_report_counts (models\marts\company_report_counts.sql)
08:00:33    Compilation Error in model company_report_counts (models\marts\company_report_counts.sql)
  This model has an enforced contract, and its 'columns' specification is missing
08:00:33  [WARNING]: in test warn_destination_revenue_differs_from_activity_revenue (tests\singular\warn_destination_revenue_differs_from_activity_revenue.sql)
08:00:33  [WARNING]: Got 189 results, configured to warn if != 0
08:00:33  Done. PASS=248 WARN=1 ERROR=1 SKIP=0 NO-OP=0 REUSED=0 TOTAL=250
FAILED: dbt build --exclude package:dbt_project_evaluator dbt_project_evaluator_exceptions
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
