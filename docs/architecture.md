# Architecture

Two common ways of describing a data platform apply to this project. They
describe the same code from different angles: the medallion view says how
refined the data is, the ports-and-adapters view says what can be replaced
without touching the models.

## Medallion view

| Medallion layer | Here | What it holds | Rule |
|---|---|---|---|
| Bronze | schema `raw`, loaded from `data/raw` | data as delivered: text columns, the publisher's column names | never transformed; `company_states` is replaced on every delivery |
| Silver | `snapshots`, `staging`, `intermediate` | history kept by the snapshot; typed and renamed columns; business rules, point-in-time joins and de-duplication | staging does not join or filter; all logic is in intermediate |
| Gold | `marts` | the star schema: facts and conformed dimensions with enforced contracts | no logic beyond selecting columns; every key tested |

The medallion names are not used in folder or schema names, because the dbt
layer names (staging, intermediate, marts) say more about what a model may do,
and those are the names the standards check.

## Ports-and-adapters view

The models are the core. They depend on a small number of declared interfaces
(ports) and never on a specific engine or delivery mechanism. Everything
specific sits in an adapter that can be swapped.

| Port (what the core relies on) | Declared in | Adapter in this repository | What a different platform swaps in |
|---|---|---|---|
| Shape of the landed data | `models/staging/business_register/_business_register__sources.yml` | `macros/load_raw_table.sql` (DuckDB `read_csv`), driven by `run.py` | a pipeline, `COPY INTO` or a replication tool that fills the same `raw` tables |
| Getting data out of the source system | the files in `data/raw` | `scripts/fetch_data.py` | a scheduled extract or an API client |
| Engine capabilities the SQL needs | macro signatures in `macros/cross_db.sql` (`parse_dmy_date`, `to_boolean`, `is_true`, `quarter_of_year`) and dbt's own `dbt.datediff`, `dbt.date_trunc`, `dbt.type_*` | the `default__` implementations (run on DuckDB) | the `fabric__` implementations (written, not run) |
| Connection and credentials | profile name `reference_warehouse` | target `dev` in `profiles.yml` | target `fabric`, or any other output |
| What consumers may rely on | model contracts in `models/marts/_marts__models.yml` | DuckDB tables in schema `marts` | the same contracts on another engine |
| Orchestration | the order: land, snapshot, build | `run.py` | a scheduler running the same three steps |

The same ports are what column lineage walks: it starts at the mart contracts,
follows the compiled SQL of the core, and stops at the source definitions and
seeds (`scripts/column_lineage.py`).

What keeps the core clean, and which tool enforces it:

- No model outside staging reads a source (custom check L01, dbt-project-evaluator).
- No `::` casts in models (sqlfluff CV11), no engine-specific date parsing or
  boolean handling outside `macros/cross_db.sql` (by convention; not enforced
  by a tool).
- Marts expose only declared, typed columns (contracts).

Known leaks, stated rather than hidden:

- `year()`, `month()`, `day()`, `substring()` and `replace()` are called
  directly in models. They exist with the same meaning in DuckDB and T-SQL but
  not in every engine.
- `.sqlfluff` lints with the DuckDB dialect.
- `run.py` only knows the DuckDB landing adapter.
- The contract type of `is_current` is chosen by `target.type` inside the YAML,
  and one unit test expects a literal MD5 value.
- Bronze keeps no history: `raw.company_states` is replaced per delivery and
  carries no load timestamp or file name, so the snapshot in silver is the only
  history. A production landing zone would append deliveries with load
  metadata and give the snapshot a view of the latest one.
- Dimension logic sits in two layers: `dim_company` passes through an
  intermediate model that owns its key and unknown member, while
  `dim_activity` and `dim_destination` derive theirs in marts, and the key
  formula is repeated in the intermediate models that feed the facts.
