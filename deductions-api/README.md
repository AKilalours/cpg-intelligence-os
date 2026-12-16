# Deductions API (Rails + Snowflake)

A small Rails service that answers the questions a deductions analyst asks every week,
from either a local SQLite copy or Snowflake, with the same SQL and the same answers.

```mermaid
flowchart LR
  S["public-snapshot/<br/>312 recorded claims"] -->|bin/export-snapshot| C["data/*.csv<br/>(cents, ISO dates)"]
  C -->|deductions:load_local| L[(SQLite)]
  C -->|snowflake:load<br/>load, check, swap| W[(Snowflake<br/>CPG.DEDUCTIONS)]
  L --> R["DeductionReport<br/>one SQL, two dialects"]
  W -->|SQL API, key pair,<br/>read-only role| R
  R --> A["/api/v1/deductions/*"]
```

> **About the data.** The 312 claims are generated: deductions simulated on real Walmart (M5) store
> sales, using KeHE's published deduction codes. They are not real retailer remittances. The data
> ends on 2016-05-22, so every age and deadline is measured on that date, not today's.

## Endpoints

| GET `/api/v1/deductions/...` | Answers |
|---|---|
| `meta` | Where the data comes from, its date, claim count and total |
| `summary` | Totals, recoverable amount, claims still inside the dispute window, split by verdict |
| `aging` | Claims by days open and by days left to dispute (every bucket listed, even when empty) |
| `breakdown?by=store` | The same totals grouped by `store`, `code`, `code_family`, `verdict`, `rule` or `partner` |
| `repeat_offenders?min_claims=3&limit=10` | Store and deduction-code pairs that keep taking unsupported claims, most recoverable first |

Money is returned as exact decimal strings, as in the main app. Bad parameters get a 400 that lists
what is allowed; a warehouse failure gets a 503 with no connection details.

```json
GET /api/v1/deductions/repeat_offenders?limit=1
{"min_claims":3,"offenders":[{"store":"TX_1","code":"WG","claims":5,"amount":"1554.34",
 "recoverable":"402.41","first_claim":"2014-10-30","last_claim":"2016-04-30"}]}
```

## Run it

Needs Ruby 3.3 or newer.

```bash
cd deductions-api
bin/setup            # installs gems, creates SQLite, loads data/*.csv, starts the server on :3000
bin/ci               # the same checks GitHub runs: data, style, security scan, tests
```

## Snowflake

`WAREHOUSE=snowflake` switches every endpoint to Snowflake. Nothing secret is in the repo:

| Setting | Default |
|---|---|
| `SNOWFLAKE_ACCOUNT` | required, your account identifier such as `MYORG-MYACCOUNT` |
| `SNOWFLAKE_PRIVATE_KEY_PATH` | `~/.config/cpg-deductions/snowflake_key.p8` (outside the repo) |
| `SNOWFLAKE_USER` / `SNOWFLAKE_WAREHOUSE` / `SNOWFLAKE_DATABASE` / `SNOWFLAKE_SCHEMA` | `CPG_SERVICE` / `CPG_XS` / `CPG` / `DEDUCTIONS` |
| `SNOWFLAKE_ROLE` / `SNOWFLAKE_LOADER_ROLE` | `CPG_READER` (API) / `CPG_LOADER` (load only) |

1. `bin/rails snowflake:setup_sql` prints [`snowflake/setup.sql`](snowflake/setup.sql) with your public key
   filled in. Run it once as ACCOUNTADMIN: an extra-small warehouse that sleeps after 60 seconds, a
   5-credit spending cap, a loader role, a read-only role, and a service user that signs in only by key pair.
2. `bin/rails snowflake:ping` checks that both roles can sign in.
3. `bin/rails snowflake:load` loads into `DEDUCTIONS_LOAD`, checks the count and totals, and only then
   swaps it with `DEDUCTIONS` in one step. A failed load leaves the old table untouched.
4. `bin/rails snowflake:parity` asks every report of both warehouses and fails unless all answers match.

The service talks to Snowflake through its SQL API over HTTPS with a signed token, so there is no
database driver to install. The API signs in as `CPG_READER`, which can only read.

If the Snowflake account is suspended (a trial ends after 30 days), the service keeps working on the
local copy, which is the default and what CI tests.

## How it is checked

- Every report is compared with answers worked out in plain Ruby from the CSV, with no SQL.
- Days to deadline match the main app's own recorded answer for all 312 claims.
- The Snowflake dialect runs through a stand-in that answers the way the SQL API does (upper-case
  columns, every value as text), showing that only date handling differs between the two warehouses.
- The Snowflake client is tested against recorded replies: sign-in token, waiting on slow queries,
  extra result pages, refused sign-in, SQL errors.
- `bin/export-snapshot --check` fails CI if the recorded snapshot changes and the CSV is not rebuilt.
- What CI cannot check: that a real Snowflake account accepts this SQL. `snowflake:parity` does that.
