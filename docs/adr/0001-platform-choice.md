# ADR 0001: Choosing a warehouse platform for a mid-size organisation

- Status: proposed
- Date: 2026-12-20
- Facts checked against vendor documentation on 2026-12-20; sources at the end.
  List prices are deliberately not quoted: they vary by region and edition, and
  the Snowflake price per credit could not be retrieved from an official page.

## Context

"Mid-size" here means: tens to a few hundred gigabytes of structured data, one
to five data engineers, reporting and self-service BI as the main workload,
occasional data science, and no dedicated platform team. The transformation
layer is dbt in every option, so the models in this repository are the
portable part and the platform is the replaceable part.

## Criteria

1. Fit with the tools and skills the organisation already has.
2. Cost model: what is billed, whether it stops when idle, how predictable it is.
3. Operational effort for a small team.
4. Workload shape: SQL and BI only, or also Spark, ML and streaming.
5. Governance: row and column security, catalogue, sharing.
6. dbt support and portability.

## Options

| | Microsoft Fabric | Snowflake | Databricks | PostgreSQL |
|---|---|---|---|---|
| Billing | Capacity (F SKUs, capacity units), per second, can be paused; OneLake storage billed separately and continues while paused [1][2][3] | Credits per warehouse size, per second with a 60-second minimum; storage separate; auto-suspend on by default [4][5] | DBUs; classic and pro warehouses also incur cloud VM cost; auto-stop [6] | No licence fee; you pay for the server or managed instance while it runs [7] |
| Idle cost | Capacity bills until paused; pausing stops every workload on it [2] | Suspends per warehouse [5] | Serverless starts in seconds, classic in about four minutes [8] | Runs until you stop the server |
| Storage format | Delta tables in OneLake [9] | Proprietary micro-partitions; Iceberg tables optional [10][11] | Delta Lake in your own object storage [12] | Row-oriented heap by default [13] |
| SQL dialect limits that affect dbt | No `nvarchar`, `datetime`, recursive queries or materialised views; constraints not enforced; nested CTEs in preview [14][15] | Only `not null` enforced [16] | `not null` and `check` enforced [16] | All constraint types enforced [16] |
| dbt adapter | `dbt-fabric`, maintained by Microsoft; Entra ID authentication only; ephemeral models unsupported [17][18] | `dbt-snowflake` [19] | `dbt-databricks` [20] | `dbt-postgres`, maintained by dbt Labs [21] |
| Governance | Row- and column-level security, dynamic masking [22] | Row access and masking policies need Enterprise edition [23] | Unity Catalog: privileges, lineage, audit, sharing [24] | Row- and column-level security built in; no data catalogue or sharing service of its own [7] |
| BI | Power BI Direct Lake reads the tables without import; below F64 each viewer needs a Pro licence [1][25] | Any BI tool | Any BI tool | Any BI tool |

## When each one wins

- **PostgreSQL** wins when the data is small (the judgement used here: under
  roughly 100 GB of facts), the team already runs it, and nobody needs
  elastic compute. It has the lowest cost floor and the strictest constraint
  enforcement. It stops winning when analytical scans over a row store become
  slow, or when concurrency from BI grows.
- **Microsoft Fabric** wins when the organisation is already on Microsoft 365
  and Power BI, wants one bill and one security model, and its SQL skills are
  T-SQL. It stops winning below F64 if there are many report viewers (per-user
  licences), or when the team needs SQL features on the unsupported list.
- **Snowflake** wins when the workload is SQL-first, the team is small and
  wants the least to operate, usage is bursty, or data must be shared with
  other organisations or across clouds. It stops winning when cost governance
  is weak (every warehouse is a meter) or when governance features require an
  edition the budget does not cover.
- **Databricks** wins when data engineering in Spark, machine learning or
  streaming matter as much as BI, or when the organisation wants its data in
  open formats in its own storage. It stops winning for a BI-only team that
  would not use the rest of the platform.

## Decision

There is no single answer; the decision rule is:

1. Under ~100 GB, a team that knows PostgreSQL, no ML: **PostgreSQL**.
2. Microsoft estate with Power BI as the reporting tool: **Fabric**.
3. Otherwise SQL and BI only: **Snowflake**.
4. Significant Spark, ML or streaming work: **Databricks**.

Whatever is chosen, keep transformations in dbt with enforced contracts and
portable SQL (this repository lints out `::` casts and isolates dialect
differences in macros), so that a later move is a re-platforming of the
landing zone and not a rewrite.

## Consequences and things to revisit

- dbt Core v2 was released in 2026. When checked, its upgrade guide did not
  mention a Fabric or PostgreSQL adapter, so those platforms stay on dbt Core
  1.x for now [26]. Check this before standardising on v2-only
  packages (dbt-project-evaluator 2.x requires v2).
- Re-check the Fabric T-SQL limits and the F64 licensing threshold before a
  purchase; both have changed repeatedly.
- Get a priced estimate from each vendor's calculator for the actual region
  and workload before deciding; this record compares cost models, not amounts.

## Sources

1. https://learn.microsoft.com/en-us/fabric/enterprise/licenses
2. https://learn.microsoft.com/en-us/fabric/enterprise/pause-resume
3. https://learn.microsoft.com/en-us/fabric/onelake/onelake-consumption
4. https://docs.snowflake.com/en/user-guide/cost-understanding-overall
5. https://docs.snowflake.com/en/user-guide/warehouses-overview
6. https://docs.databricks.com/aws/en/compute/sql-warehouse/create
7. https://www.postgresql.org/about/
8. https://docs.databricks.com/aws/en/compute/sql-warehouse/warehouse-types
9. https://learn.microsoft.com/en-us/fabric/data-warehouse/data-warehousing
10. https://docs.snowflake.com/en/user-guide/intro-key-concepts
11. https://docs.snowflake.com/en/user-guide/tables-iceberg
12. https://docs.databricks.com/aws/en/delta/
13. https://www.postgresql.org/docs/current/tableam.html
14. https://learn.microsoft.com/en-us/fabric/data-warehouse/data-types
15. https://learn.microsoft.com/en-us/fabric/data-warehouse/tsql-surface-area
16. https://docs.getdbt.com/reference/resource-properties/constraints
17. https://docs.getdbt.com/docs/core/connect-data-platform/fabric-setup
18. https://docs.getdbt.com/reference/resource-configs/fabric-configs
19. https://docs.getdbt.com/docs/core/connect-data-platform/snowflake-setup
20. https://docs.getdbt.com/docs/core/connect-data-platform/databricks-setup
21. https://docs.getdbt.com/docs/core/connect-data-platform/postgres-setup
22. https://learn.microsoft.com/en-us/fabric/data-warehouse/security
23. https://docs.snowflake.com/en/user-guide/intro-editions
24. https://docs.databricks.com/aws/en/data-governance/unity-catalog/
25. https://learn.microsoft.com/en-us/fabric/fundamentals/direct-lake-overview
26. https://docs.getdbt.com/docs/dbt-versions/core-upgrade/upgrading-to-v2
