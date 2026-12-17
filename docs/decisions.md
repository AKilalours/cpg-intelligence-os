# Engineering decisions (Phase 1)

Short records of choices a reviewer might question, and why.

## 1. Postgres is the single source of truth
Finance, Sales, and Ops must see the same number. One relational store with
foreign keys makes "the same number" enforceable instead of a convention.

## 2. Ledger safety is enforced by the database, not by prompts
The `cpgos_agent` role can read everything and write only evidence, cases,
and audit events. A prompt-injected agent still cannot change an invoice or
deduction amount, because Postgres refuses the write
(`tests/test_db.py::test_agent_role_cannot_change_ledger`).

## 3. Exact decimal money, banker's rounding, no lost cents
Floats are rejected at the type level. Splitting a payment across invoices
uses the largest-remainder method so parts always sum to the original.

## 4. Raw and resolved values are stored separately
`remittance_line.raw_invoice_ref` is what the payer wrote (often wrong).
`cash_application` is what the system decided, with method, confidence, and
an explanation. Mixing them would make wrong matches unrecoverable.

## 5. External identifiers are not trusted
`partner_external_id` and `product_identifier` record how each link was made
(`exact`, `rule`, `model`, `human`) and with what confidence.

## 6. Data contracts with quarantine and batch rejection
Bad rows are kept with reasons. A batch with an abnormal failure rate is
rejected as a whole, because that pattern usually means the source format
changed. The rejection is still recorded, with its quarantine evidence.

## 7. Real data, honestly labeled
`dataset_version.data_origin` is one of `real`, `real_template_generated`,
`real_anchored_generated`, or `test_fixture`. Results are reported per origin.
No public dataset links real remittances and deductions to real invoices, so
those events will be generated on top of real documents, real sales, and
published deduction rules, and labeled `real_anchored_generated`.

## 8. M5 pre-launch zeros are dropped, promo flags are not invented
Days before an item's first listed price mean "not on the shelf", not "zero
demand". M5 has no promotion field, so `promo_flag` stays NULL until a derived
flag is added with `promo_flag_source = 'derived_price_drop'` (a DB check
forbids a flag without a source).

## 9. Append-only audit and calculations
History cannot be edited. A wrong calculation gets a new row that supersedes
it, so a reviewer can always see what the system believed at the time.

## 10. Migrations cannot be rewritten silently
Each applied migration's SHA-256 is recorded; editing one after it ran stops
the runner. Plain SQL files instead of an ORM migration tool keep the schema
readable in review.

# Phase 1b: product shell

## 11. The API is read-only by construction
Every request runs inside `SET TRANSACTION READ ONLY`, so even a buggy query
cannot write (`tests/test_api.py::test_api_connection_is_read_only`). Writes
will go through separate, explicitly permissioned endpoints when they exist.

## 12. Money never becomes a float, end to end
The API serializes Decimal as a string ("514.80"). The UI formats that string
by regrouping digits as text, never parsing it into a JavaScript number.
The only exception is chart drawing, where values are used for pixel positions
and never displayed.

## 13. No placeholder metrics
Every figure on screen is computed from database rows at request time. With
no data loaded, the UI shows zeros and the exact command to load data, rather
than sample numbers. Modules that do not exist yet say which phase builds them.

## 14. Fixtures never count as real data
Test fixtures share dataset keys with the real data they imitate. The API
excludes `test_fixture` rows when reporting loaded versions; a test enforces it
after an early build showed fixture loads as "3 versions loaded" for M5.

# Phase 1c: real-scale M5

## 15. Daily data in Parquet, weekly totals in Postgres
Real M5 is 46.9M daily rows after pre-launch filtering. Postgres is the system
of record for the ledger, not an analytics store. Daily rows go to Parquet
(partitioned by store, read with DuckDB for forecasting); Postgres gets weekly
totals (6.7M rows) for the app. Both come from one validated pass, and the
totals are checked to agree (66,927,173 units in both).

## 16. Memory is bounded by design, then measured
Two out-of-memory failures on real data shaped the loader:
1. DuckDB TEMP tables are memory-resident; work tables are now ordinary tables
   in a disk-backed scratch file, so they spill.
2. Scanning the 1,946-column wide file inside DuckDB exceeded 1 GB. The wide
   file is now reshaped in Python one line at a time, so memory holds one line.
Measured: 1.07 to 1.21 GB peak per store load with a 1 GB DuckDB limit,
flat across all 10 stores.

## 17. Read each source exactly once
A subset load once dropped about a third of its series: the sales file was a
view read twice, and with parallel reads the two reads returned different rows.
The file is now read once, and the loader enforces an invariant (every series
read appears in the output with every day) that fails the run if violated.

## 18. Large-file checks are SQL, and must agree with the Python contract
Row-by-row Python validation is too slow for 47M rows. The same rules are
expressed as SQL; a test damages a fixture four ways and asserts both
validators quarantine exactly the same rows for the same reasons.

## 19. Partial loads are labeled partial
Every ingestion run records its scope (`{"partial": true, "stores": [...]}`),
and the UI shows it. A one-store load can never pass for a full load.

## 20. Test output can never reach real data folders
A test once wrote fixture Parquet into data/processed/m5, where forecasting
would later read it as real data. Output paths now include the data origin,
the loader refuses to write fixtures under the real folder, and every test run
redirects that folder to a temporary one.

## 21. A source copy is verified, not trusted
M5 is downloaded from a GitHub-hosted copy of the Kaggle release. That copy is
reformatted (no `d` or `id` columns), so the loader supports both layouts and
derives day labels only after verifying the calendar dates are consecutive.
Row counts match the official release; cell values were not cross-checked
against Kaggle's own files, and the registry says so.

## 22. LLM tiers for Phase 2 (decided, not yet built)
Document extraction will cascade: rules and OCR, then a local open model via
Ollama, then Claude Sonnet 5.5 only for low-confidence fields and unseen
layouts. All models sit behind one interface so the Evaluation Lab, not
preference, decides what each tier uses.

# Setup reliability

## 23. One entry point, one interpreter, self-diagnosing
The first real setup on a Mac failed twice: Docker's engine (Colima) was
stopped, and because setup steps were chained with `&&`, the virtual
environment was never created. The next commands then ran with conda's base
Python, which lacked psycopg, and crashed with an import traceback.

Root cause: setup depended on five manual steps run in order, with the right
Python, Docker already running, and a variable exported in the same terminal.

Fix: a Makefile is the single entry point and always uses `.venv/bin/python`;
`make db` starts Colima or Docker Desktop if needed, checks the port is free,
and waits until Postgres is ready; the database address lives in `.env`
(created by `make setup`, real environment variables still win); scripts check
their packages before importing them and print the interpreter and the fix;
`make doctor` checks every prerequisite. A test runs a script under a Python
missing psycopg and asserts a plain message with the fix, not a traceback.

## 24. Load in partitions by default; never leave a run "running"
The first full single-pass M5 load on a Mac showed no progress after 9
minutes. Store-by-store loading was the configuration actually verified
(about 40 s and 1.1 GB per store), so it is now the default: memory is
bounded by one store, not the whole dataset, and a re-run skips stores
already loaded from the same file (matched by SHA-256 and granularity).

While fixing this, two gaps were closed: an interrupted load (Ctrl+C, crash)
left its run marked "running" forever, and two loads could run at once.
Interrupts now mark the run failed with a reason; a per-dataset advisory lock
allows one load at a time, and because of that lock the next load can safely
mark any leftover "running" record as interrupted. Each has a test.

## 25. Exact dependency versions, tested on the oldest and newest Python
DuckDB 2.0.0 (Python 3.11+ only) removed the `x -> ...` lambda syntax the
loader used. Development ran on Python 3.10, which can only install DuckDB
1.5.6, so the break was invisible locally while CI and the Mac (Python 3.12)
failed: a "works on my machine" bug caused by unpinned dependencies plus
testing on a different Python than users run.

Fixes: the SQL uses `lambda x: ...` (verified to need DuckDB 1.3+: 1.2.2
rejects it, 1.3.0 accepts it); `requirements.lock` pins exact versions with
per-Python markers (DuckDB 1.5.6 on 3.10, 2.0.0 on 3.11+) and is what
`make setup` and CI install; CI runs the suite on Python 3.10 and 3.12; a
weekly CI job installs the newest releases so the next break shows up as a
warning before it reaches anyone. One real M5 store was re-loaded on DuckDB
2.0.0 and matched the earlier verified counts exactly.

## 26. Dedicated ports, and refuse a busy port instead of drifting
Opening the UI at localhost:3000 showed Grafana: another program already held
port 3000, and Next.js silently moved to 3001. Defaults are now 3100 (UI) and
8100 (API), configurable in `.env`; `make web` and `make api` refuse to start
on a busy port and name the program holding it; `make doctor` reports both.

## 27. No known-vulnerable dependencies ship; audits run in CI
`npm install` reported 1 critical and 1 high advisory: Next.js 14.2.35 had 25
published advisories (including unauthenticated remote code execution in
image optimization) with no fix on the 14.x line, plus a vulnerable PostCSS
it bundled. Actual exposure was low (local development only, and none of the
affected features were used), but shipping known-critical CVEs is not
acceptable. Upgraded to Next.js 16.4.3 (Node 20.9+); the only code change was
reading page `searchParams` asynchronously. Verified: 0 npm vulnerabilities,
0 known Python vulnerabilities (pip-audit on requirements.lock), type check,
build, and all six pages served with real data. CI now fails on high or
critical advisories, Dependabot opens weekly update PRs, and `make doctor`
checks the Node version.

## 28. The project declares its Node version, and checks it first
After the Next.js 16 upgrade, `make web` on the Mac ran `npm install` under
Node 18.20.8 (end of life since April 2025) and then failed inside Next.js.
Root cause: the upgrade raised the Node requirement without checking the
machine it runs on, and `make web` never checked Node before installing.

Fix: `web/.nvmrc` pins Node 22 (the version the build was verified on);
`scripts/serve.sh` checks Node before `npm install` and, when nvm is
installed, switches to the pinned version automatically (installing it once);
otherwise it stops with the exact fix. CI reads the same `.nvmrc`, so CI,
the sandbox, and the Mac run the same Node. Tests simulate Node 18 with and
without nvm and assert that npm is never run on an unsupported Node.

## 29. Make never depends on a file's executable bit
`make web` failed with "Permission denied": an in-place edit (`sed -i`) made
during a test-of-the-test dropped `serve.sh`'s executable bit, and the commit
recorded the downgrade (100755 to 100644). The Makefile now runs every script
as `bash scripts/...`, so the bit no longer matters; a test asserts that, plus
that every script is still tracked as executable, and the commit step refuses
any 100755 to 100644 change.

## 30. Local servers listen on this machine only; React 19
`next dev` printed `Network: http://192.168.1.168:3100`: by default it listens
on every network interface, so anyone on the same Wi-Fi could open the app.
The UI now binds to 127.0.0.1 (verified: the only listening address is
127.0.0.1:3100), matching the API. A test guards both. Also upgraded React 18
to 19.3.1, which Next.js 16 deprecated and Next.js 17 removes; verified with
0 vulnerabilities, type check, build, and all six pages serving real data.

## 31. Aggregate at load time, not on every page view
With full M5 loaded, Planning took 7-8 s and Overview about 1.2 s on the Mac.
Measured cause (sandbox, 6.7M weekly rows): picking daily vs weekly scanned
the whole table (788 ms, run twice per Planning view), the top-series list
summed all rows (1,817 ms), and Overview counted all rows (228 ms). A
per-series summary (`sales_series_stats`, 30,490 rows) is now refreshed once
per load batch (1.2 s, concurrently, so readers are never blocked), and the
API reads it: 9.2 ms, 1.8 ms, and 4.1 ms; the endpoints respond in 9-13 ms.
Summary totals equal a live recount (6,719,161 rows, 66,927,173 units), and a
test asserts the summary always matches the raw rows.

## 32. Short payments go to a person, always
On a remittance, "paid part of invoice A" and "typed A but meant a smaller
invoice B" look identical. Posting short payments automatically produced
wrong postings in the first version. They now go to review with the
referenced invoice as the suggestion. Cost: 47 lines a person confirms.
Benefit: 0 wrong automatic postings in 875 (95% CI up to 0.4%), against 5 for
the baseline. Finance teams review short payments anyway, because a short
payment usually hides a deduction.

## 33. Never typo-correct a reference that exists
Invoice numbers are sequential, so a real number is one edit away from its
neighbours. Fuzzy matching now runs only when the reference names no invoice
at all. A reference to an already-paid invoice goes to review as a possible
duplicate payment.

## 34. Deduction verdicts come from records, in claim order
Every verdict cites records (promotion and retailer POS, receipt, shipment,
invoiced value) and the arithmetic, stored as an append-only assessment and
calculation. Claims are processed oldest first and each one uses up the
support it is granted, so a duplicate is found because the allowance is
already spent, not by comparing claim text.

## 35. POS proof of performance is its own table
Walmart weeks start on Saturday; the world's weeks are ISO weeks (Monday).
Putting ISO-week rows into `sales_observation` beside the M5 Walmart-week rows
would double count units in every weekly series, so retailer POS for
scan-back checks lives in `retailer_pos_week`.

## 36. Deadlines use the world's clock
The financial world ends on 2016-05-22. "Due in 14 days" measured from today
would always be zero, so the API measures deadlines from `world_clock`.

## 37. Evaluation is stored, not computed on page load
`make eval-recon` replays both engines from a clean ledger as the engine role,
scores them against `eval.*`, and stores the result in `eval.report` with the
code version and world. The UI reads the stored report, so opening a page can
never run an engine or recompute against the answer key.

## 38. One normaliser for answers and predictions
FATURA stores "Invoice Date: 04-May-2007" as the answer. Comparing raw strings
would mark "2007-05-04" wrong. Gold and every extractor's output go through
the same typed normaliser (dates, exact decimals, currency codes, ids), and
it refuses ambiguous input (03/04/2008) instead of guessing.

## 39. FATURA's official unseen split is used once
Its dev and test lists are the same 10 layouts. Tuning on dev and reporting
test would report a tuned score as unseen. They form one holdout scored once;
calibration uses 8 of the 40 training layouts, held out from fitting.

## 40. Layout answers never sit where the engine can read them
`source_document.layout_cluster` is readable by the engine role. The true
layout id is kept in `eval.doc_meta`, so the layout router is scored, not told.

## 41. Do not score checks a dataset cannot support
FATURA's totals do not add up (8 of 5,597) and its dates are random. The
arithmetic check is evaluated on data where totals are real, and FATURA's
results say so, instead of penalising correct reads.

## 42. The router escalates rather than guesses, and is built not to need to
A wrong layout means reading a new supplier's invoice with another layout's
field positions, which produces confident wrong values. Every router setting
is ranked first by misrouted new invoices. Router 1.0.0 was safe but
escalated 23% of scanned known invoices; 2.0.0 compares only each layout's
stable cells with a one-cell slide and recognises 99.4% of them, still with
0 misrouted out of 4,000 new held-out invoices.

## 43. Image libraries are locked dependencies
Pillow and NumPy were available in one environment by accident. They are now
declared and pinned; the lock script starts from the existing lock so adding
a package moves no other version.

## 44. Additions approved after researching Confido (October 2026)
Sources: Confido's Series B announcement (agent-driven workflows that surface
only decisions needing a person), its foodservice product (line-level claim
matching, double-dip detection, partial disputes with backups, mappings
learned once), and its Senior ML/AI job post (intermittent demand at scale,
rolling-origin backtests, best-fit selection, leakage and train/serve skew).
Added, without removing or reordering anything in the plan:
1. Reviewer actions in the UI, every action audited (Phase 2b, 3)
2. Dispute packet with attached evidence (Phase 3)
3. Double-dip detection across agreements (Phase 2a extension)
4. Mapping memory: one human fix applies forward and becomes a test (Phase 2b)
5. Upload an invoice and see each field, its box, and its confidence (Phase 2b)
6. Intermittent-demand forecasting with best-fit per series (Phase 5)
7. Train/serve skew and drift monitors (Phase 4)
8. A public demo running on recorded model calls (Phase 6)
And the known weaknesses are owned: router scan robustness (fixed in 2.0.0),
deduction checks earning their score from documents (Phase 3), short pays
auto-posted when a same-check deduction explains them (Phase 2a extension),
major dependency upgrades as a tested step.

## 45. Rules are learned, not typed in
The label vocabulary and field areas come from the fit layouts' training
answers by code. A hand-written label list would encode what the author saw
across all layouts, including the holdout, and silently inflate the
new-layout score.

## 46. Freeze, then score once
Rules were debugged on fit-layout dev invoices until the remaining errors
were OCR misreads, then frozen and scored once on the holdout. The 284 wrong
answers on new layouts are left for confidence and the model tiers rather
than patched, because patching them would turn the holdout into training data.

## 47. OCR output is versioned by engine
OCR results are cached and stored with the Tesseract version, page mode, and
scale. Two machines with different Tesseract versions produce two clearly
labelled results instead of one silently mixed one.

## 48. A model must show where it read a value
The local model read 96% of fields but invented totals and confused roles.
Every model value is grounded on the page by OCR, in its field's own labelled
line, or discarded.

## 49. Two readers must agree before a value skips review
Agreement between independent readers was right on every one of 1,529
fields; disagreement went the other way. The rule accepts agreement, asks a
third reader otherwise, and sends the rest to a person with all candidates.

## 50. Absence must be verified, and presence needs two witnesses
1.0 accepted "no reader found it" as proof of absence (10 wrong on
calibration). 1.1 requires that no label for the field is printed. Holdout
showed two more holes, both from depending on OCR alone: a line OCR dropped
and a field without a label. 1.2 blocks "absent" when two model readers read
the same value and asks the third reader for unlabelled fields.

## 51. Paid calls have a hard cap and a ledger
Every Claude call is checked against a dollar cap using its worst case
before it is sent, and its real cost is logged. The first live run sent an
outdated parameter; it cost nothing, and runs now stop after 3 identical
rejections and never report a failed third reader as a result.

## 52. A holdout is scored once per rule
Round-1 holdout results were seen while redesigning, so the redesigned rule
was scored on round 2. Rule 1.2, designed after seeing round 2, will be
scored on round 3.

## 53. Evidence for tests must be independent of the rules being tested
The first deduction checker read evidence generated by the same rules that
created the claims and scored 100%. Evidence is now damaged realistically
and independently; "needs evidence" is a verdict of its own, and the checker
never approved an invalid claim on the report region (0 of 39 under evidence 2.0).

## 54. Test damage is an overlay keyed by business keys, never an edit of the records
Evidence 1.0 altered the system of record and chose records by database id
order, so two machines with the same seed damaged different records and got
different scores. 2.0 hides or mis-keys records through an overlay the engine
reads as `observed.*`, decides each record by a hash of its business key, and
prints world and damage fingerprints so any two runs can be compared. A
repair command restored the altered records, verified against a rebuilt world.

## 55. Generated identifiers never come from database ids
The world generator named claims after a database id. Database ids depend on
what else was inserted before (even a failed attempt), so they are not part
of the data. Generator 1.1.0 numbers claims by their position in the world.

## 56. Audit the answer key before scoring against it
CORD's labels were checked for internal consistency before any arithmetic
rule is scored: 947 of 986 receipts add up (allowing printed rounding). Rules
that check arithmetic will be scored only on those, with the rest reported
separately, so label errors are never counted as model errors.

## 57. A duplicate image keeps one answer key; across splits it blocks the load
Two CORD training photos were published twice with different labels. Keeping
both would score one image against two answers; dropping the copy is
deterministic and reported. The same image in two splits would leak test
answers and stops the load.

## 58. On receipts, arithmetic is a witness
A reading may skip a person when its own numbers close (lines to subtotal,
subtotal to total, cash to change). Unlike a second model, arithmetic does
not share a model's blind spots. Claude is called only for readings that do
not add up. The rule is chosen on CORD validation and scored once on test.

## 59. Models copy, code classifies
Asked to fill named fields, the vision model invented values that are not
printed (a subtotal equal to the total on 33 of 100 receipts). Asked to copy
the printed lines, it has nothing to invent; a learned label vocabulary then
decides each line's field. The same split as everywhere else: models read,
deterministic code decides.

## 60. Never let a parser turn text into floats
A JSON number 89.100 is 89.1 to a parser and 89,100 rupiah on the receipt.
Model output is parsed with numbers kept as literal text, and amounts must
also be plausible for the currency, because arithmetic cannot detect a
consistent scale error.

## 61. An unexplained amount stops straight-through processing
A receipt reading may skip a person only if every amount printed in its
totals block has a known meaning. Unknown lines ("NET1 AMT", "ITEMS :1
41,000") were behind most of the wrong acceptances on validation.

## 62. A field that every document has can never be accepted as missing
Rule 1.3: an invoice always names its seller, so no reader finding one means
the reading failed. Scored on a fresh round (4), not on the round that
revealed it.

## 63. Additions 9-12, from Confido's current job posts (approved 2026-10-31)
Mapped to what the Applied AI/ML and Senior ML/AI posts ask for, and placed
in the existing phases so they do not displace the plan:
9. **Anomaly detection** on retailer POS and deductions (Phase 4), scored
   against the evidence overlay, whose injected restatements and gaps are
   labelled ground truth. ("Flag irregularities ... using anomaly detection.")
10. **Promotion recommendation** (Phase 5): lift measured on real M5 price
   drops, a ranked recommendation of which promotion to run where, with
   expected return and a backtest. ("Recommendation systems to improve
   retailer promotions"; "promotion optimization.")
11. **Risk-controlled straight-through** (Phase 4): choose the accept rule so
   the error rate is bounded with stated confidence on the calibration split
   (conformal risk control), instead of reading one point estimate.
   ("Guardrails for production"; "monitoring for systems without a single
   correct answer.")
12. **A small fine-tuned model** (Phase 3): LoRA on a small local model for
   deduction reason text to code, against the prompted model and the rules,
   on the same held-out claims. ("Fine-tuning LLMs" is a listed nice-to-have.)
Additions 1-8 already cover document extraction, agentic workflows with
eval harnesses, entity reconciliation (mapping memory), intermittent-demand
forecasting with rolling-origin backtests, and train/serve skew.

## 64. Two models agreeing is weaker evidence than a model agreeing with OCR
Round 4: both buyer-name errors were the local model and Claude agreeing
against OCR + rules, which had it right. Readers that fail differently are
worth more than readers that are each stronger but fail alike.

## 65. The weakest reader must not veto the strongest
Grounding treated OCR as the judge of what is printed. On layouts where OCR
reads worst, that let it overrule two models reading the same id, date, or
amount. Routing 1.4 accepts those, and only those, because the evidence split
cleanly (115 of 115 right) from the case that must stay refused (57 of 57
wrong).

## 66. Report straight-through in two parts
An invoice missing a required field must reach a person; counting that as a
failure hides the real reading failures. Reports give straight-through on
complete invoices and the share of incomplete invoices sent to a person.

## 67. Recognise a repeated failure by its kind, and stop at once when no retry can help
Round 5: the API credit ran out at call 71 and the run made 229 more failing
calls. The "stop after 3 identical rejections" check compared full error
text, and every Anthropic error carries a unique request id, so no two ever
matched (the test used a fake error without one, which is why it passed).
Errors now carry a signature (status, type, message) and a fatal flag
(exhausted credit, invalid or unauthorised key: stop at the first call); one
shared FailFast guards both the invoice and receipt runs. Nothing was lost:
the 70 answers before the failure are recorded and replay for free, and the
report refused to present an incomplete third-reader run as a result.

## 68. Human finance decisions belong to the reviewer role only
Migration 0006 let the engine change deduction and cash-match statuses, though
no engine code did: the grant only meant the engine could record a decision a
person is supposed to make. 0017 revokes it. Approving a match posts the cash
and marks the invoice paid, exactly as automatic posting does, and every
decision is audited with the engine's recommendation and whether the person
agreed, so overruling the engine is visible rather than silent.

## 69. Wait for a ready database, not an open port
A Postgres that is still starting refuses connections, so tests and
`make migrate` run right after a start failed (114 errors on 2026-11-04).
`wait_until_ready` retries a real query to a deadline and then fails once
with what to do. Separately, the sandbox test harness trusted a stale
postmaster.pid whose process id had been reused by another process; it now
checks that the process really is Postgres.

## 70. Every confirmed value is a test, and a regression differs from an old mistake
The rule's inputs are stored with each decision (0018), so any later rule can
be replayed on exactly what it saw, with no model calls. The latest human
review of each field is its truth. Replayed, a field is kept right, sent to a
person (slower, never wrong), an open mistake (the rule still accepts the very
value a person corrected: a known bug, counted but not blocking), or a
regression (it now accepts a wrong value it did not accept before: the gate
fails). Blocking on old mistakes would keep the gate red until all are fixed,
and a gate that is always red gets ignored. FATURA cases are exported to
tests/fixtures so CI replays them without a database; other document sets are
never exported.

## 71. Post a short-pay only when the line explains it; name a double-dip by the claim it repeats
Remittances short-pay in two ways. A KeHE-style line can carry the invoice
total, the deduction, and the net ("gross 1,000, shortage 50, net 950"); the
engine used to skip such lines entirely, so their cash was never applied. Now,
when the reference is exact and the line's total equals the invoice's open
balance to the cent, the net is posted automatically and the deduction is
validated as its own claim (cashapp 1.1). A bare partial payment with nothing
explaining it still goes to a person: it looks the same as a remittance that
names the wrong invoice. The deduction engine already rejected a repeated claim
by arithmetic (each claim uses up its support); it now labels it a duplicate
and links the earlier claims (deductions 2.1), which is the sentence a dispute
letter needs. World generator 1.2 models both: retailers hold invoice claims
to net them against that invoice's payment, and sometimes claim them again
later. With both settings at 0 it reproduces the 1.1 data exactly (checked
table by table against the previous generator); the fingerprint changes
because it includes the generator's source. One definition of a cash line
(CASH_LINE_SQL) replaces five copies.

## 72. An exact reference is not enough when another open invoice has the same amount
Found while scoring world 1.2: two stores ordered the same goods, so two open
invoices were both $603.60, and a remittance quoting the wrong one was posted
at 0.99 (exact reference, exact amount). World 1.1 had simply never drawn
this coincidence, so its zero false matches was partly luck. When another open
invoice of the same customer in the last 90 days has the identical amount,
the match is now suggested at 0.85 for a person to confirm. A wrong posting
marks the wrong invoice paid and sends collections after a customer who
paid; the coverage cost is visible in the precision-coverage curve, and must
be read on the full world (the 3-product test world exaggerates twins).

## 73. Names stay with a person: rule 1.5 rejected on evidence
`make names-analysis` (development rounds 1 to 4, 910 invoices, 1,820 name
fields, no model calls) measured accepting a name the local model and Claude
read alike when OCR does not confirm it: 732 such fields, 728 right (99.45%,
95% CI 98.60-99.79%). The bar is the lower bound rule 1.4 holds on accepted
values in round 5, 99.72%; the candidate's lower bound is below it, so it would
lower accuracy and is not proposed. The four misses were not misspellings:
both models read a different person ("Martha Elliott" for "Jason Holland").
These invoices print two parties, buyer and bill-to, and the models took the
wrong one. Requiring the name to be found on the page filtered nothing, since
the wrong name is printed there too. Role confusion, not reading, is the
failure; it needs the field's position or its printed label, not a second vote.

## 74. A rejected repeat names the first claim even when that claim used nothing up
On the full 1.2 world all 4 duplicate claims were rejected but only 3 named
the claim they repeated. The fourth repeated a bogus claim (a shortage the
receipt does not show): the first was rejected too, used up no support, and so
left nothing to link. The engine now remembers every earlier claim against
the same thing (receipt line, invoice late fee, or promotion store, product
and period) whatever its verdict, and any rejected claim lists them. The
verdict still comes from the evidence; the link only strengthens the dispute.
Both regression tests fail on the previous engine and pass on this one.

## 75. The agent is judged on the evidence a supplier really has
Before building the agent, its role was checked: it could still read the
undamaged originals under the evidence overlay, each claim's true store, the
damage report, and the M5 units the retailer POS is derived from. An agent on
that role would have scored well by reading the answer. 0019 and 0020 give it
the engine's view plus weekly shelf prices, which a supplier really sees;
tests prove each hidden table is unreadable (7 fail without 0019).

## 76. A price drop may stop a dispute, never start an approval
When no agreement is on file, a promotion-level shelf price in the claimed
weeks means one probably ran: the agent asks for it instead of disputing, since
a lost dispute costs a relationship and analyst time. The same signal is never
enough to accept, because a price drop does not say what allowance was agreed.

## 77. Design-region review of the agent: what it added, and the one fix before scoring
California (142 claims): 0 false approvals of 87 and 0 false disputes of 41,
the same as the engine; the agent's only difference was turning the engine's
14 undecided claims into named document requests (11 of those claims were
valid, so asking rather than disputing was right). The price playbooks never
fired: California has no claim where a missing agreement or shifted end date
misled the engine, so they meet real data first on the scoring region, as
designed from business rules rather than tuned. One weakness: a claim with no
store where 10 stores ran the promotion was sent back for the store. 1.1 keeps
the promoting stores whose POS (as provided) shows exactly the claimed units,
since a scan-back claims the units one store sold; a unique match is the store.

## 78. Investigator 1.1, scored once on Texas and Wisconsin (report 28)
0 false disputes of 38 (the engine alone: 2 of 41), 0 false approvals of 119,
38 of 38 disputes exact to the cent. Both engine false disputes were damaged
records the price playbooks were written for: R-0000268 (promotion missing
from the calendar) and R-0000357 (promotion end keyed a week early); both
became document requests. The cost: R-0000295, a real over-claim whose end
date was also shifted, was asked about rather than disputed. 13 requests in
all, 12 for claims that were valid. Not tuned on these regions: the price
playbooks never fired on California and were written from business rules.

## 79. A letter may only contain numbers the case can trace
Every amount, unit count, and percentage in a dispute or request letter must
appear in the agent's facts or a calculation the case cites; dates and record
ids are checked as ids, not amounts. A template letter is always available at
no cost; a model-written letter is used only if it passes the same check,
otherwise the template is used and the invented numbers are shown (tested
with a model that adds $512.50). On the full data, all 312 letters pass and
all 79 dispute letters state the fact from the records ("shows 24 of 24
units received") rather than a rule name.

## 80. The case screen tells the truth about the dispute window
249 of 312 claims are past their dispute deadline at the ledger date. The
agent's analysis is unchanged (the evidence says what it says), but the case
screen marks each window, sorts claims that can still be recovered first, and
letters never ask for anything by a deadline that has passed. Found by reading
a real case on screen. Also found there: plain dict endpoints let FastAPI turn
Decimal money into floats, which crashed the screen; case data keeps money as
exact strings, with a test that fails on a float.

## 81. The local model may write letters; the number check decides if they are used
`make letters-local` asks the local model (Ollama, no per-call cost) for each
open dispute and request letter, checks every number in the draft against
the case, and records the draft and the check as an agent audit event (model
and prompt versions included; answers recorded, so a re-run costs nothing).
The case screen shows the model's draft only while it still passes, and
otherwise says what it invented and shows the template. The share of drafts
that pass is itself a result: how often this model invents a figure when told
not to.

## 82. Receipt labels: the most reliable label wins, not the longest
"Cash Payment" was read as a card payment (CORD 0016) because PAYMENT is
longer than CASH. Labels now carry a smoothed share of their train lines that
are their field. Every CORD label line that changed is now right and none got
worse; validation is unchanged, so this fixes a known mistake rather than
raising a score.

## 83. The number check reads dates too, and the first local-model run measured it
Local model (qwen2.5-VL 7B) on 20 letters: 18 passed, 2 rejected. Both
rejections were the checker's fault: correct dates written in words
("September 26, 2016") read as the stray numbers 26 and 2016. Worse, 1.2
skipped YYYY-MM-DD dates entirely, so an invented deadline would have passed.
Letter 1.3 reads dates in any common form and checks each against the case;
with it, all 20 drafts pass. Reading the passing drafts also showed engine
wording ("the engine could not decide") reaching the retailer: request
letters now give a plain reason, prompt 1.1, and a draft from an older prompt
is never shown.

## 84. Passing the number check is not the same as being right
The full local-model run (prompt 1.1) passed the number and date check on 105
of 105 letters, which looked like a perfect result. Reading three of them found
one asking for a document "by the dispute deadline of 2015-05-06" a year after
it closed (R-0000268). Applying a deadline rule to all 105 found 12 such
drafts (11%): numbers right, meaning wrong. The honest result for prompt 1.1 is
93 of 105 letters correct on every checked property. Letter 1.4 adds the rule
(a closed window may not be asked to act by its date; an open one may not be
called passed), rejects such drafts in favour of the template, and prompt 1.2
tells the model so and not to claim more than the evidence shows ("dropped like
a promotion" is not "part of a promotion").

## 85. Prompt 1.2 result: deadline mistakes 12 to 1, and the 1 is caught
Full run, 105 letters: 104 pass both checks; R-0000591 asked for a document by
a deadline that had passed, was rejected, and the template is shown. A read
of a sample found no engine wording and no "part of a promotion" overclaim;
some letters echo the instruction ("we will not be asking for anything by that
date"), true but stilted, left as a style note rather than tuned further on
the same 105 letters.

## 86. The model copies the deadline sentence; it never words it
Prompt 1.2 told the model a rule about the deadline, and some letters
repeated the rule to the retailer ("we will not be asking for anything by
that date"). The cure is to remove the choice: template and model letters now
share one deadline sentence, and prompt 1.3 gives it to the model to copy. A
third check rejects wording that echoes the instructions (field names, "as
instructed", "we will not be asking"). All 312 template letters pass all three
checks.

## 87. Addition 12 is scored on phrasings no reader has seen
Free-text deduction reasons decide which check runs; KeHE's IA code alone covers
shortages, late fees, and price differences. The reason text is generated from
industry vocabulary with abbreviations, keying errors, and remittance noise,
and each of 10 categories has phrase families held out entirely ("OTIF FINE"
for a late fee, "SWELL ALLOWANCE" for spoils), so a reader is judged on wording
it never saw. Baselines first: keyword rules reach 27% on unseen phrasings and
a character n-gram Naive Bayes 51% (100% on seen ones), because no letters link
"IRC" to "COUPON". A language model has to earn its place on that gap: the
local model prompted with plain definitions (a test proves no held-out word is
in the prompt; it caught "fine", "credit", and "invoice" in the first draft),
and a LoRA fine-tune of Qwen2.5-0.5B with settings fixed before any score.
Each reader is scored on held-out once per version. This is generated text,
not real remittances; the held-out families are what keep it honest.

## 88. First reader scores, and why the LoRA run crawled
Scored once each on 800 unseen phrasings: keyword rules 26.5%, character
n-gram Naive Bayes 50.5% (100% on seen phrasings), the local 7B model with
definitions only 70.9% (90.5% on seen). The language model knows "IRC" is a
coupon; the n-gram model only knows letters it has seen. Neither wins
everywhere, which is what the fine-tune is for. Letters with prompt 1.3: 105 of
105 pass all three checks. The first LoRA run took 347 s for one step: the 7B
model was still loaded in the same memory and every example carried all ten
definitions (about 200 tokens). lora-1.1, before any LoRA score: Ollama is
unloaded first, a short prompt with category names only, batch 8, progress
and time left on screen, and a stop with a plain message if steps stay slow.

## 89. The LoRA fine-tune does not ship, and the next design is scored on a fresh set
LoRA on Qwen2.5-0.5B: 99.8% on seen phrasings, 45.9% on unseen (95% CI 42.4
to 49.3%), below Naive Bayes (50.5%) and far below the prompted 7B model
(70.9%). Training loss was near zero by step 100: it memorised surface forms,
and a 0.5B model does not carry the domain knowledge the task needs. Having
read the first unseen set, designing on it would grade a design on its own
exam, so it becomes the development set and a second unseen set (30 new
phrase families, reasons-1.1.0) is committed before any reader is scored on
it; a test proves the first three splits are unchanged and the new families
are disjoint. The leak test, extended to the new set, caught five words from
the category definitions and one category name in the first draft of it; those
phrasings were reworded before anything was scored. Candidate next: a hybrid,
Naive Bayes when its per-n-gram margin is high (seen phrasings never score
below 0.6), else the 7B model.

## 90. The hybrid reader is the one to use
Scored once on unseen set 2 (800 phrasings nothing was designed on): keyword
rules 27.6%, Naive Bayes 62.6%, the 7B model 82.8%, the hybrid 85.2% (95% CI
82.6 to 87.5%), and 100% on seen phrasings against the 7B model's 90.5%. On
unseen wording the hybrid's interval overlaps the 7B model's, so the claim is
"at least as good, and perfect on familiar wording with no model call", not a
proven gain. The threshold (a per-n-gram margin of 0.484) was chosen on set 1,
where the model was asked on 525 of 800. Per-example predictions are not yet
stored in reports, so a paired test was not possible; future reports should
store them.

## 91. Settle the thin results with more fresh worlds and paired tests
The agent's headline (0 false disputes against the engine's 2) rested on one
world. make agent-seeds runs the frozen agent 1.1 and the engine on several new
worlds (world seeds from 101, evidence seeds from 2001; none is the main
world's), records every claim with both actions and the truth, and compares
them on the same claims with an exact McNemar test. M5 is loaded once into a
base database and each world is a copy, dropped after scoring. make
codes-paired does the same for the reason readers on unseen set 2: no new
score, only the frozen readers' replayed answers compared pairwise.

## 92. What the eight fresh worlds showed, including the misses
Report 37: on 2,946 claims across 8 unseen worlds the engine disputed 24 of 833
valid claims and the agent 1 of 807; paired, 24 against 1 (exact McNemar
p = 0.000002). All 24 were damaged-record disputes (20 no agreement found, 4
over-claim past a mis-keyed end date) that the agent turned into requests. On
unseen set 2 the hybrid reader beat the 7B model 21 to 1 on the same phrasings
(p = 0.00001), so decision 90's "at least as good" is upgraded to "better".
The misses, stated rather than tuned away (these worlds are spent):
- The agent's one false dispute (R-0001249, world 107, CA): the engine could not
  decide (store missing); the agent inferred a store, and the inference was
  wrong, so it disputed a valid claim. Store inference is the agent's weakest
  step; the next version should ask, not dispute, when the store was inferred.
- The one false approval (R-0000330, world 107, TX) was approved by both: an
  over-claim whose evidence looked fully supported. Nothing a supplier sees
  separates it; it is a limit of the evidence, not of either reader.
- The cost: 5 invalid claims (4 over-claims, 1 no agreement) were asked about
  instead of disputed, all where the agreement was missing from the record.
  A slower dispute, not a lost one, while the window is open.

## 93. Automatic posting is earned per lane, and the database enforces it
Until now a cash match at confidence 0.90 or more was posted with no person,
on the strength of offline scores. A confidence is the engine's opinion of
itself; the error budget asks for evidence instead. Each kind of automatic
match (exact reference, explained short-pay, one-keystroke typo) is a lane,
and a lane may post on its own only when people's reviews of its suggestions,
for this engine version, put the one-sided 95% Clopper-Pearson upper bound on
its error rate within its budget (1%: 299 clean reviews). An open lane still
sends a hidden 5% sample to people, so the rate keeps being measured; a closed
lane sends everything, and each review is more evidence. A wrong automatic
posting that a person reverses stops the lane until the policy owner reopens
it, which is audited. A new engine version starts with no evidence.
The gate lives in Postgres (migration 0021): stp_route decides, a trigger
refuses any engine posting it did not allow, the engine cannot read the
sampling salt or change the policy, and the policy is off until enforced, so
nothing changes for existing data by default. Not covered yet: deductions are
never acted on automatically (people decide every dispute), so there is no
deduction lane; the budget counts lines, not dollars; the simulation's reviewer
is the answer key, a perfect person.

## 94. One replay is one roll of the dice; choose the audit rate by a rule set in advance
Report 38 replayed each scenario once. A 5% silent fault got entirely through
in the main world (16 wrong postings with the gate, 16 without; the lane
never closed) and was fully stopped in the side world (0 against 14). The
difference is luck: at about 1.2 lines a day and a 5% audit, a 5% fault puts a
wrong line in front of a person once in roughly 400 lines. Detection speed is
set by how many lines are audited, not by the statistics (one audited error
already closes a lane with 300 clean reviews). So stp-sim 1.1 repeats every
scenario 200 times with its own audit sample and fault draw, reports the
median and 90th percentile, and counts lines to closure rather than days.
The audit rate is then chosen on the main world only, by this rule, written
before any multi-roll result was seen: the smallest of 1%, 5%, 10%, 20% whose
90th-percentile wrong postings under a 5% fault are at most half of what no
gate lets through (median); if none qualifies, 20%. That rate is scored once
on 8 fresh worlds (seeds 201 to 208) built for this and never looked at.

## 95. A 20% spot check, confirmed on unseen worlds
On the main world (report 39, 200 rolls per scenario) the rule picked 20%:
under a 5% silent fault its 90th-percentile wrong postings (10) were the only
ones at most half of what no gate lets through (median 16); 10% gave 16, 5%
gave 18, 1% gave 22. Scored once on 8 fresh worlds (report 40, seeds 201 to
208, 7,019 lines): healthy 0 wrong; 5% fault 30 median (49 at the 90th
percentile) against 126 with no gate, so the rule's own test (49 <= 63) held
on unseen data; 20% fault 38 (56) against 503; a bad release 0 against 252.
Migration 0022 sets the policy to 20%. Stated costs: 44.7% of dollars posted
with no person on healthy history, against 89.5% unchecked; the short-pay and
typo lanes never earn autonomy at this volume; a 5% fault is fully contained
in 133 of 200 rolls. The bad-release scenario reports 0 closures because the
new version never opened, which is the intended outcome, not a missed one.

## 96. Tests compare the audit log before and after, never against empty
Migration 0022 changes the policy, and the policy trigger rightly logs it, so a
fresh database's audit log is no longer empty. Five tests asserted "bad input
writes nothing" as "the audit log has 0 rows" and failed. The assumption was
wrong, not the log: a real database always has history. They now count what
the action adds. A migration's policy change is also recorded as a system act
naming the migration (it is a reviewed code change, not a person at a
console), with the login kept in the payload.

## 97. Drift monitors: a smoke alarm on the inputs, needing no answers
The error budget learns only from spot checks, so a silent fault takes dozens
of lines to surface (a median 71 on fresh worlds). Many faults are not silent
in the inputs. Three streams are watched, each through features a person can
read: cash lines (reference shape such as "A-9", the engine's lane, amount
size, netted or not), deduction claims (is the reason reader sure, its
category, the code), and shelf prices (is this week a 10% drop from the
prior 8-week high). Weekly, the latest window is compared with the baseline
(the first 40% of history). An alarm needs a chi-square p below 1e-4 AND a
population stability index of at least 0.10, because with thousands of price
rows a test calls trivial shifts significant. Window 60 events (prices: four
weeks of rows), no verdict on fewer than 30. These numbers were written down
before the first run. Five realistic changes are injected into the raw inputs
and the real code rerun on them (the cash engine is now callable without the
database, match_lines, for this): PO numbers quoted instead of invoice
numbers, a short-pay wave, partial payments, reason wordings the reader never
saw (development set 1 to design, unseen set 2 to score), and a price war.
Measured: weeks with a false alarm on healthy history, and days and events
from each change to the first alarm, over many rolls. Not claimed: a drift
monitor cannot see a fault that leaves the inputs looking normal; the spot
checks remain for that.

## 98. A cash drift alarm holds the gate; only a named person clears it
Report 41 (main world, 40 rolls per change): 0 weeks with a false alarm in
287 checked (59 cash, 64 claims, 164 prices; the prices are real M5 shelf
prices), and all five changes caught in 40 of 40 rolls within 120 days. The
short-pay wave and the price war were seen at the first weekly check; PO
numbers on a quarter of lines after a median 51 lines (28 days); partial
payments 41 lines (21 days); unseen reason wordings 14 claims (23 days). The
policy written in decision 97 was kept unchanged. Caveat: the cash and claim
streams are generated and steadier than a real customer's (no seasons, new
stores, holidays), so production false alarms will be higher than zero.
Migration 0023: the monitor role raises drift_alarm rows (one open alarm per
stream and feature, each audited); it cannot clear them, post cash or change
policy, and the engine cannot touch them. While any cash alarm is open, the
gate sends every would-be automatic posting to a person, in enforced lanes.
Clearing needs a name and what was checked, is audited, and happens once.
Found while testing: a world whose invoice numbers already look like PO
numbers ("letters then digits") hides a PO-number switch from the reference
shape; the engine's outcome (most lines stop matching) caught it instead,
which is why the monitor watches outcomes as well as inputs.

## 99. drift-1.0.0 failed on unseen worlds; design and test worlds must come from the same generator
Report 42 (8 fresh worlds, seeds 301 to 308): detection held (79 or 80 of 80
rolls for every change; 0 false alarms in 457 claim weeks; 5 in 1,312 price
weeks), but the cash stream alarmed in 114 of 477 healthy weeks, about one in
four. That would hold the gate almost permanently and teach people to ignore
it, so 1.0 does not ship. Cause: the monitor was designed on the main world,
built by generator 1.1 (no deductions taken at payment), and tested on fresh
worlds built by the current generator 1.2, where the share of lines netted
with a deduction grows over the history (3.4% in the baseline, 15% when the
first false alarm fired). Comparing with a fixed early baseline turns that
slow, legitimate growth into an alarm. The same mismatch existed in the
agent and error-budget fresh runs (designed on 1.1, scored on 1.2); their
results stand but are now labelled with it.
Fixes. (1) drift-1.1.0 compares each window with the 26 weeks before it, so
slow legitimate change stops alarming while sudden change still does; the
cost, stated: a fault that creeps in over months is harder to see, and the
spot checks remain for it. A regression test shows the fixed baseline alarms
on a slowly growing healthy share and the moving one does not, and a sudden
jump still alarms within three weeks. (2) Every world records its generator;
the fresh-world command refuses unless the latest design for the same
monitor version used the same generator, and the design now runs on the side
world (generator 1.2). (3) Seeds 301 to 308 are spent; 1.1 is scored once on
seeds 401 to 408. alpha, PSI, and window sizes are unchanged from decision 97.

## 100. Decision 99's diagnosis was wrong; the real cause was the test, and design needs many worlds
Report 43 printed the side world's short-pay share by quarter: 0, 2, 8, 4, 2, 3,
4, 2, 1%. It does not grow. The "15%" behind decision 99 was one 60-line window,
not a trend, so the moving baseline fixed nothing that was broken: on fresh
worlds 401 to 408 (report 44) cash false-alarm weeks fell to 32 of 474 but
claims rose from 0 to 38 of 462. drift-1.1.0 does not ship either.
The cause, found in the first false alarm of report 44 (a reference shape at
1.4% of the baseline was 5 of the latest 60 lines): the test was wrong in two
ways. It compared the window with baseline shares as if they were exact,
though the baseline is a sample (with 26 weeks of claims, about 90 events),
and it used the chi-square approximation with expected counts under 1, where
it is far too confident. That case now gets p = 0.012, not an alarm.
drift-1.2.0 tests each value exactly as two samples (hypergeometric), with a
Bonferroni correction over the values of a feature, and still requires a PSI
of 0.10. A chi-square shortcut for large counts was tried and rejected: it was
ten times too small in the far tail, the same error; the exact tail is summed
outward by term ratios instead (about 0.01 ms). Merging rare categories was
also tried and rejected: it hid a brand-new reference format inside an old
category. Alarms are also counted as episodes (a run of weekly alarms on one
feature is one alarm, as in production), not only as weeks.
Process. One world has about 60 checked weeks, too few to see a false-alarm
rate of a few percent, so the fresh worlds kept being where problems were
found. 1.2 is designed on 8 development worlds (seeds 501 to 508, cached in
local_runs/, looked at freely, never scored) across 4 candidate settings
(baseline fixed or moving 26 weeks; alpha 1e-4 or 1e-5), and chosen by a rule
written before any result: every change caught in at least 95% of rolls
within 120 days, then the fewest false alarms per world-year on the worst
stream, which must be at most 1, ties to faster detection. It is scored once
on seeds 601 to 608. This is the third design scored on fresh worlds, and
the README reports all three.

## 101. drift-1.3.0: watch only what should hold steady; keep the reference prefix
Report 45 (8 development worlds, 4 settings of 1.2): the exact test fixed the
noise (false alarms 0.2 to 0.8 per world-year on cash and claims, about 0.04
on prices), but no setting met the detection bar (PO numbers on a quarter of
lines caught in 37 to 73 of 80 rolls; partial payments 61 to 77; new reason
wordings 35 to 75, after about 90 days). The rule returned None and the fresh
command refused to run, as designed; worlds 601 to 608 stay unseen.
Three findings from the development worlds, not the test set:
1. The remaining false alarms came from ordinary business change: payment size
   followed real M5 sales growth (more invoices near 2,000 than 1,000), and the
   reason and code mix followed promotion seasons (scan-backs 60% to 27%). A
   data smoke alarm should watch signals that hold steady whatever the
   business does. Kept: reference format, the engine's outcome, short-pays,
   whether the reason reader is sure, shelf-price drops. Moved to anomaly
   detection (addition 9), which can model growth and seasons: payment size,
   reason mix, codes.
2. The reference format turned every letter run into "A", so invoice numbers
   ("NP0001234") and PO numbers ("PO4471882") were both "A9" and the switch the
   monitor exists for was invisible to it. The leading letters are now kept
   ("NP9" against "PO9"); digit runs still collapse, so a keying error is not a
   new format.
3. Claims arrive about one every two days, so a 60-claim window spans four
   months. Candidates now include a 30-claim window.
Candidates for 1.3, written before any 1.3 result: baseline fixed or moving,
claims window 60 or 30, alpha 1e-4 (1e-5 lost too much detection in 1.2).
The selection rule is unchanged from decision 100. Also fixed: "events to
alarm" was reported from the first world only; it now pools every world.

## 102. drift-1.3.0 ships; the baseline restarts when a person clears an alarm
Report 46 (development): the rule picked fixed baseline, 30-claim window (no
false alarms on cash or claims in about 9 world-years each, 1 on prices in 25;
every change caught in at least 95% of rolls). Report 47, scored once on
unseen worlds 601 to 608: 0 cash and 0 claim false alarms, 2 on prices in 25
world-years; PO numbers 80/80 (median 14 days), short-pay wave 80/80 (21),
partial payments 77/80 (35), unseen reason wordings 76/80 (48), price war
80/80 (first weekly check). Two results sit at the bar (96%, 95%). The price
false alarms come from the same final M5 weeks in every world.
Two gaps found before shipping: the live watcher still used the default
setting, not the chosen one (it now runs drift.SHIPPED); and with a fixed
baseline, an alarm a person cleared would return at the next check, since the
baseline still held the old format. The baseline for a stream now restarts
after its most recently cleared alarm. A regression test fails without that
and passes with it.

## 103. Demand forecasting: frozen before the test weeks were touched
Real M5 sales aggregated to 30,490 item-store weekly series (full Monday to
Sunday weeks; a week an item was not stocked is missing, not zero). Horizon
8 weeks. The last 8 weeks are the test, scored once; 4 earlier origins, 8
weeks apart, are development. The design code receives the data with the
test weeks cut off (Weekly.upto). Methods: naive, seasonal naive, moving
averages, exponential smoothing with a per-series rate, Croston, SBA, TSB, a
global LightGBM (Tweedie loss, one feature function for training and
serving: tests prove future sales never reach a feature and training rows
equal serving rows), and a combination. Metric: M5's RMSSE, dollar-weighted
(WRMSSE), with MASE, bias and Syntetos-Boylan classes.
Findings on development data, in order:
1. Per-series best-fit, chosen on 3 origins and judged on the 4th, lost to
   one method for every series (0.968 against 0.918): with 24 weeks to
   choose on, per-series selection fits noise (plain naive "won" 16%).
2. LightGBM on past sales and prices beat exponential smoothing by about 2%.
   Adding what a brand knows in advance (its planned shelf price and the
   calendar: event days, SNAP days) and year-over-year growth made it 3 to 6%
   better than smoothing at every development origin, each paired 95%
   bootstrap interval excluding zero. Growth features also cut the
   under-forecast (at origin 4 from -7.6% to -5.8%); some remains.
3. Strategies judged on origin 4: best-with-margin 0.8831, LightGBM 0.8848,
   best-by-class 0.8848 (LightGBM for 99.95% of series), combination 0.8865.
   The rule, written before looking at the test: ship the lowest unless its
   paired interval against the single global model includes zero, then ship
   the simpler model. It did (-0.8% to +0.2%), so plain LightGBM ships.
Stated: the planned price is M5's weekly sell price, used as a stand-in for a
brand's promotion calendar (it is set before the week, but a real calendar
can change); no Prophet or ARIMA (the posting's examples), since smoothing,
Croston, SBA and TSB cover the classical family for intermittent demand and
ARIMA per series on 30,490 series was not worth the cost at this stage.

## 104. Forecasting test result (scored once)
Test weeks 28 March to 22 May 2016, 30,490 series: shipped LightGBM WRMSSE
0.855 against exponential smoothing 0.894 (paired difference -0.039, 95%
interval -0.046 to -0.032), TSB 0.898, the combination 0.860 (LightGBM better,
interval -0.0095 to -0.0005, barely), seasonal naive 1.363. Bias -3.5% (same
as smoothing). By class LightGBM is best on smooth, erratic and intermittent
series; the combination is slightly better on lumpy ones (0.795 against
0.800). The ordering on the test matches development, so the frozen choice
held. Sequence in git: design and rule committed (6832075), then scored.

## 105. Forecasts in the product, with an honest range
make forecast-publish writes what the app shows (data/processed, not in git):
per series a year of history, the test weeks with every method against what
sold, and the next 8 weeks. The 80% range is the 10th to 90th percentile of
development-origin errors, standardised by each series' own scale, per demand
class and weeks ahead; it was fixed before its coverage on the test weeks was
computed. Coverage on the test: 79.5% (smooth 80.3, erratic 78.3,
intermittent 78.8, lumpy 78.3). The Planning page lets anyone search the
30,490 series, filter by store and class, see where LightGBM won and where it
lost, hover any week, and draw any method against the actuals. Future weeks use
the M5 calendar where it reaches (19 June 2016); the price plan there is
unknown and left empty, which the page says.

## 106. What the page showed when looked at: class labels and the "lost most" list
Seen in the browser at phone width: HOBBIES_1_354 at TX_3, which sells about
150 units a week, was labelled "intermittent". It was first stocked about 60
weeks into the data and then sold nothing for 34 stocked weeks before taking
off, so a class computed over all training weeks calls it intermittent. 27% of
series change class between all-weeks and last-52-weeks classification. The
page now describes each series by its last year (what a planner means); the
reported per-class results and the 80% ranges keep the all-weeks classes they
were computed with, since the test cannot be scored again. Next version:
trim weeks before an item's first sale (a known M5 practice), which also
affects scales and intermittency.
Also: "LightGBM lost most" ranked by raw error difference and filled with
items selling $5 a year, where a large relative miss costs nothing. Wins and
losses are now ranked by error difference times dollar sales, like the
headline metric; a regression test fails on the old ordering. Phone layout:
the scoreboard bars had collapsed and chart text was unreadable; both fixed.

## 107. Promotion lift: the model is not trusted until it earns it; the rule before the score
Development weeks (3,247 controlled cuts): the shipped forecaster predicted a
median +13% lift for price cuts; the controlled outcome (difference in
differences against the same item at stores that did not cut) was -8.7%; rank
correlation 0.18. Cuts of 25% or more were followed by 97-100% lower sales,
which reads as clearance or stock-outs, not promotion. Restricting to
temporary cuts (price back within four weeks) did not rescue it (median
-28%). M5 has no promotion flags and comes from an everyday-low-price
retailer; a price response learned from it is correlation, not cause. Across
all 23,080 controlled cuts in the history, the median lift is -2.3% and the
spread is wide (10-15% cuts: quartiles -51% and +78%).
So the planner is built on arithmetic and evidence: the break-even lift for a
cut at a margin (lift >= depth / (margin - depth)), and every controlled cut
in the department as a point. Whether any estimate of lift is shown is decided
by scripts/promo.py score, run once on the 167 cuts in the test weeks: the
model's lift and the department history are each shown only if they beat
"assume no lift" with a paired 95% interval excluding zero. Committed before
the score is run.

## 108. Promotion lift result: no estimate shown; the planner is arithmetic plus evidence
Report reports/promo-1.0.0_test.json (167 controlled cuts in the test weeks):
error zero 0.986, department history 0.955 (paired interval -0.094 to +0.030,
not significant), the model 1.035 (worse than zero; interval -0.095 to
+0.201). Median actual lift -19.7%; the model predicted +5.3%; 42% of cuts
lifted sales. By the committed rule neither estimate is shown. The Promotions
page: price-cut and margin sliders, the break-even lift d / (m - d), every
controlled cut in a department as a dot coloured by whether it cleared
break-even at the chosen margin, the share of cuts within 2.5 points of the
chosen depth that paid back, and a one-item simulator over the next 8 weeks
(tap weeks to promote, drag the assumed lift, profit and discount cost live).
Found in the browser: at exactly break-even the bars showed red while profit
change showed $0, because 0.2 / (0.3 - 0.2) is 2.0000000000000004 in floating
point; verdicts now compare with a tolerance.

## 109. Today's proof wall: every scored result as a card, read from stored reports
/api/proof builds one card per scored result from eval.report rows and the
reports/ files (invoice fields, payment matching, the agent against the rules,
deduction reasons, the error budget, drift, forecast error, the 80% range,
promotion lift); a missing report hides its card, never a typed number
(tested). Rings, a dot field (24 red dots for the rules against 1 for the
agent), head-to-head bars that say "76% fewer wrong postings"; tap to flip to
the method. The promotion card shows the honest negative in red.

## 110. A case as a picture, drawn from what the agent could see
/api/cases/{id}/picture reads with the agent's own role and tools, so the
picture shows exactly the evidence the agent judged: the claimed period, the
promotions on file (this store in green, others grey), the weekly shelf price
with promo-priced weeks marked, the retailer's sales as provided (a missing
week is a red "?"), the money split into backed and not backed, a verdict stamp
and a dispute-deadline ring. Hover any week for its numbers. Seen in the
browser: the strip's text was unreadable at phone width and a one-week claim
cut its own label; text is sized for the view box and short-period labels sit
beside the band.

## 111. The match deck: drag to decide, references as letter tiles
Each suggested match shows the remittance reference and the invoice number as
aligned letter tiles (an edit-distance alignment that also recognises an
adjacent swap): matching characters plain, a mistyped, dropped or swapped one
lit, so "one keystroke away" is seen rather than read. Paid and invoiced amounts
are two bars. The card can be dragged: past 140 px right posts the match, left
rejects it, shorter springs back; it tilts and a POST IT or WRONG stamp fades in
as it moves. The next two cards peek out behind. A drag is the same attributed
decision as the buttons. The alignment has its own tests (npm test, Node's
built-in runner, no new dependency).

## 112. A playable gate on Today
/api/stp/replay runs one roll of the error budget on the design world (the
answer key plays the reviewer; labelled a simulation on the page) for a chosen
hidden-fault size and spot-check rate. Today plays it: wrong postings without
and with the gate climb week by week, with "trusted" and "stopped" markers where
the faulty lane earned autonomy and lost it, and "Roll again" for another draw.
At a 20% fault and a 1-in-5 spot check it showed 65 wrong postings without the
gate against 1 with it. The drift strip now counts alarms (runs of alarming
weeks), not weeks.

## 113. The document queue shows the invoices, with the work boxed on them
/api/documents/queue?boxes=true adds each invoice's field boxes (as fractions
of the page: the decision's box, else the first reader that located the field,
exactly as the workbench draws it), marked "review" if it waits for a person,
"accepted", or "done" once reviewed (tested, including a field no reader
located, which is left out). The queue is now a grid of invoice thumbnails:
fields waiting for a person pulse in red, accepted ones are outlined in green,
and choosing a field filter rings that field in lime on every invoice, so a
reviewer sees where on the page the work is before opening one.

## 114. CI was red; two causes, both fixed at the root
Reproduced on a clean checkout (no local data, Postgres 16) rather than read
from logs. (1) Backend, all three jobs: the forecasting tests train a small
LightGBM, but LightGBM was only in the optional "forecast" extra, not in
requirements.lock (what CI installs) nor the "dev" extra (what the
latest-dependencies job installs). It is now in both, pinned to 4.6.0, the
release that fixes CVE-2024-43598, with SciPy 1.15.3 (works on Python 3.10
to 3.13). (2) Web: lib/format.test.mjs tested format.ts by stripping its
TypeScript annotations with search-and-replace patterns and running the
result; when toCents and fromCents were added (commit e9d265d) their
annotations matched no pattern, and the test has failed with a syntax error
since. It is replaced by lib/format.test.ts, which imports the real file
(Node 22 runs TypeScript directly) and adds exact-cents tests; CI runs
npm test. The production build was checked on the clean checkout and passes.

## 115. CI, second pass: a per-Python SciPy, and a real vulnerability
Decision 114's SciPy 1.15.3 needs numpy below 2.5, but the lock pins numpy
2.5.4 on Python 3.12, so the 3.12 job could not install and the security audit
(which resolves the lock as 3.12) stopped before auditing. It was verified only
on Python 3.13 with a different numpy: the check did not match the job. SciPy
now follows numpy's pattern, one pin per Python: 1.15.3 for 3.10, 1.16.3 for
3.11 and newer (accepts numpy 2.4 and 2.5). With the lock resolvable, the audit
ran and found CVE-2026-126360 in opentelemetry-api 1.45.1 (a FastAPI
dependency); it is now 1.45.2, a patch release nothing pins exactly. Verified
on a clean checkout: pip-audit finds no known vulnerabilities, npm audit finds
none, and with the lock installed (SciPy 1.16.3, numpy 2.5.4) the suite passes,
558 tests, 1 skipped.

## 116. Lost-sales detection on real M5 sales: the rule before the score
Founding Staff posting project 4 ("detecting anomalies in sales data"), and the
signals decision 101 moved out of the drift monitor. A stocked week (it has a
shelf price) is scored by how surprising its sales are given its last 8
stocked weeks: a zero-sales rule, a Poisson tail, and a negative-binomial tail
fitted per series to its last 52 weeks. Each threshold flags 1% of ordinary
development weeks; the detector catching the most planted stock-outs (full:
zero for 1 to 3 weeks; partial: 30% of sales) ships, ties to the simpler one.
Development (24 weeks before the test, test weeks cut off): negative binomial
24.4% of planted weeks, 52.4% of dollars at stake (66% for items selling 10+
a week, 0% for 1 to 3 a week, where a zero week is ordinary); zero rule 19.7%;
Poisson 14.0%, whose overconfidence about fast sellers forces its threshold
too high. Chosen: negative binomial. Real M5 already contains real stock-outs,
so "1% of real weeks flagged" includes true ones; it is an upper bound on
false flags. Weekly totals hide stock-outs shorter than a week; daily data is
the next step.

## 117. Lost sales, scored once, and shown as a picture

Renumbering note: the lost-sales rule was first filed as a second "115"; it is 116, and the code now says so.

Scored once on the last 8 real M5 weeks (2016-03-28 to 2016-05-16), 11,027 planted stock-outs, by the rule in 116:

| Detector | Real weeks flagged | Planted caught | Planted dollars caught |
|---|---|---|---|
| Zero rule | 0.6% | 20.6% | 42.9% |
| Poisson | 0.7% | 15.4% | 45.4% |
| Negative binomial (chosen in design) | 0.7% | 25.9% | 50.9% |

The design choice held on the test. By speed: 0% of planted weeks caught for items selling 1-3 a week, 19% for
3-10, 65% for 10+. That 0% is a limit of weekly data, not a bug: a slow seller's empty week is ordinary, so any
weekly test that flags it would flag hundreds of normal weeks too. Dollars caught beat weeks caught because the
fast sellers, where the money is, are the ones a weekly test can see.

Published over the last 52 weeks: 14,653 flagged item-weeks, an estimated $879,258 lost of $45,057,003 sold
(2.0%). The page says what that number is: an estimate that assumes the item would have sold its usual amount,
where some flags are data problems rather than empty shelves.

The page (Lost sales): a store by week heat grid coloured by rank of lost dollars (raw dollars let a few huge
weeks wash out the rest), tap a week for its items, tap an item for its weekly bars with flagged weeks in red
and a dashed box at what it normally sells. Plus the proof card.

Open: daily data would catch sub-week stock-outs and slow sellers; a brand's on-hand inventory feed would
separate empty shelves from data problems.

## 118. The impact page: a brand's own sales times published ranges, nothing more

A brand moves its annual gross sales (log slider, $1M to $2B), the share taken as deductions, and the invalid share.
The page multiplies: deductions = sales x rate; invalid at stake = deductions x invalid share. Each slider's track
shows where each source's range sits: Inmar 5-15% of gross sales; HighRadius (citing the Credit Research
Foundation) 10-20% of revenue and 5-10% of deduction value invalid. Both sources were re-read on 2026-11-25. For a
$50M brand: $125K to $750K a year at Inmar's rates, $250K to $1M at HighRadius's (tested in web/lib/impact.test.ts).

What it deliberately does not do: multiply by this project's measured rates. Those were measured on a generated
finance world over real M5 sales, not on a brand's books, so they sit beside the estimate as measured facts (88.2%
of payment lines posted with no person and 0 wrong; 1 against 24 valid claims wrongly disputed; 85.3% of unseen
reason wordings read right), read live from /api/proof. No dollars-recovered figure: recovery depends on a team's
process and deadlines, and no source gives a defensible rate. Lost-sales dollars are left off too: the 2.0% was
measured on Walmart retail sales, and a brand's gross sales are a different quantity.

## 119. A public demo that cannot be written to and does not publish the data

Where: a free Hugging Face Docker Space (no card; sleeps when idle, wakes in about a minute). One container runs
Postgres, the API and the UI. Three rules:

1. Read-only by construction. CPGOS_READ_ONLY=1 makes the API refuse every non-GET request in middleware, before
   any handler or database call. tests/test_read_only.py posts to every write route and also counts the app's POST
   routes, so a new write route without coverage fails the test. The UI shows a banner saying decisions are off.
2. The data is not in a public repository. `make demo-snapshot` packages the database dump, published forecast
   files and document images into local_runs/demo/; `make demo-upload` puts them in a PRIVATE Hugging Face dataset
   (it refuses if the repo is public). The Space fetches it at build time with a build secret. The Space repository
   holds code only.
3. Licences. The snapshot refuses a database containing any research-only or registration-only dataset (DocILE,
   dunnhumby; tests/test_demo_snapshot.py), and takes images only from the fatura/ and cord/ folders (both CC BY 4.0,
   credited on the banner). M5 is shown, as across the app; its licence is Kaggle's competition rules, which the
   registry marks unverified, so that is a judgement call left visible here rather than hidden.

Deploy: .github/workflows/deploy-demo.yml uploads the code to the Space after CI passes on main, only when the
repo has HF_SPACE and HF_TOKEN set. Not yet run end to end: the database restore inside the image depends on the
real dump and is checked on the first build.

## 120. The public link is a free static showcase, not a hosted server

Hugging Face now marks Docker Spaces as paid (checked 2026-11-25), and every always-on alternative asks for a card.
The constraint here is $0 and no billing details, so the public link is GitHub Pages: static files, free for public
repos, no card. A static site cannot query a database, so `make showcase-data` asks the real API, in-process and
read-only, for the same answers the app shows and saves them to site/json/ (about 3 MB): the proof cards, the
lost-sales grid with every week's items and charts for the 40 biggest losses, the 40 biggest forecast series,
every controlled price cut by department, and the forecast summary. Aggregates only: no raw files, no document
images, nothing from DocILE.

What is live on the page: the results, the lost-sales grid and drill-down, the forecast explorer, the promotion
break-even planner over real cuts, and the impact calculator. What is not: invoices, cash matching, the agent's
cases and the error budget, which need the database; the page says they run locally with `make up`.
The Docker image and private-data snapshot from 119 are kept: they work unchanged on any Docker host if one becomes
free or affordable, and deploy-demo.yml skips itself until HF_SPACE is set.

## 121. The public link is the real app, not a separate page

The static showcase (120) was a second, simpler interface, and it read as a different product. Replaced: GitHub
Pages now serves the real web app itself, built as static files. `make public-snapshot` asks the real API, in
process and read-only, every question the pages and buttons ask (2,372 answers and 154 invoice images, 16 MB),
keyed by the exact request path; the same key is derived in the browser (tested in both languages). The build runs
in a throwaway copy where each server action is replaced by a read-only twin (web/public-build/) with the same
exports, so `next build` type-checks the twins against their callers and the local app is untouched. Writes show
a read-only message. Limits, stated on the page where they apply: forecast search covers the top 100 series per
sort order, and the error-budget replay snaps to a recorded grid. Fonts are bundled (SIL OFL), so no build
depends on reaching Google. Interface wording was rewritten in professional terms; the finance records are
still described as simulated, because they are.

## 122. A guided flow: workspaces, a carried item, and a next step on every page

Visitors arrive without context, so the app now leads. First visit asks for a workspace (deductions and cash,
demand planning, finance leadership); each opens on its own work. Every page ends with up to three next steps,
the visitor's workspace first. An item opened on Lost sales carries to Planning and Promotions in the address
(?item=&store=, validated against the code formats, tested), so the next page shows the same item. Recently
viewed cases, invoices and items appear on Today. All of it lives in the visitor's own browser storage and
tolerates storage being blocked; nothing is sent anywhere.

Promotions: thousands of cuts share a few depths, so dots stack and a per-dot hover target hid the ones beneath.
The chart now picks the single nearest dot to the pointer, says how many others sit on the same spot, and places
one card on the far side of the point (lib/pick.ts, tested with a stacked case and a point just below a stack).
The workspace picker is portalled to the page body: the nav's backdrop blur made it the containing block for
fixed children, which clipped the picker to the nav bar on first render.

README: led by recordings of the public build (Playwright, 900 px GIFs), with the full write-up folded below.

## 123. Evidence retrieval for the investigation agent: the rule before the score

Phase 3 (docs/phase3_agent.md) already finds evidence by exact SQL joins on store_id, sku_id, and dates through
the damaged `observed.*` views. That works when the keys are clean. Two playbooks exist precisely because they
are not: `scan_back_no_agreement` (no promotion on file) is turned into a request instead of a dispute by a
hand-coded price-drop check over shelf prices, and `scan_back_missing_fields` (no store on the claim, `_infer_store`
in cpgos/agent/investigate.py) infers the store by hand-coded arithmetic over every candidate store's POS. Both are
exactly the shape of problem a retrieval layer is for: find the record that decides a claim when the foreign key
to it is missing or unreliable, by searching free text instead of joining on a key you don't have.

**Corpus.** One text "card" per record, built only from what `cpgos_agent` can already see (never the undamaged
originals, never `eval.*`): a promotion card per `observed.promotion` row (store, SKU, dates, allowance); one
POS/shelf-price summary card per (store, SKU) naming any weeks priced at or below 90% of the trailing 8-week high
(the same signal `price_drop_weeks` computes today, so retrieval is tested on finding that evidence, not
recomputing it); an earlier-claim card per other deduction for the same partner (claim number, code, amount,
store, SKU, period); an invoice card per `observed` invoice/shipment/receipt (number, store, date, total, on-time
or late, any short line). Spoils claims have no single decisive record (the allowance is a sum over every invoice
in a quarter) and are out of scope for this metric, counted separately.

**Hybrid search.** Hand-rolled BM25 (k1=1.5, b=0.75, lowercased whitespace tokens — no new dependency, consistent
with this repo computing its own statistics rather than importing them) plus cosine similarity over Ollama
`nomic-embed-text` embeddings (local, $0, already pulled). Each claim becomes a short query from its own fields
(code, store if known, SKU, period, claimed units). Both scores are min-max normalized over the candidate set and
combined as `hybrid = 0.5 * bm25_norm + 0.5 * cosine_norm`, chosen before any run, not tuned on a result. BM25-only
and embedding-only are scored alongside the hybrid as baselines.

**Gold**, without a schema change: the true decisive record is already fully determined by the undamaged base
tables the generator writes (`promotion`, `invoice`, `invoice_line`) joined with `eval.gt_deduction`, read with a
privileged connection the same way `cpgos/agent/score.py` reads the answer key — `cpgos_agent` never sees this.
For a scan-back claim the gold record is the promotion(s) at the claim's true store, SKU, and period (zero records
for a genuine `no_agreement` claim: there never was one). For shortage/late-fee the gold record is the invoice
(plus the invoice line for shortage). `deduction.promotion_id`/`invoice_id` are not it: the generator never
populates them (checked: 0 of 312 non-null in the loaded world).

**Metric**, over claims with at least one gold record only (no-agreement and spoils claims are reported separately
as "no decisive record" rather than folded into a rate that would reward guessing): top-5 hit rate (every gold
record for that claim appears in the top 5 by score), recall@5, and the mean rank of the first gold record. Design
once on California (`make evidence-design`, rerunnable); among BM25-only, embedding-only, and the 0.5/0.5 hybrid,
whichever has the best top-5 hit rate on California ships, ties going to the simpler one (BM25-only has no model
dependency). Scored once on Texas and Wisconsin (`make evidence-score`, refuses a second run of the same retriever
version), like the engine and the agent before it.

**Second measurement.** `investigate()` takes an optional retriever; when given one, the two heuristic branches
above decide instead from the retriever's top result (a price-drop-flagged POS card in the top-k means "ask for
the agreement"; a single promotion card clearly ahead of the rest among same-SKU candidates means "that store").
Default `None` reproduces today's agent exactly (existing tests are unaffected). Scored with `cpgos/agent/score.py`
on the same Texas-and-Wisconsin claims as today's agent: false disputes, false approvals, and requests, reported
side by side. This is a measurement, not a ship gate — PR 2 ("the agent chooses its own next step") is where a
change ships only if it is at least as accurate; here the honest result is reported either way.

## 124. Evidence retrieval: scored, and a correctness bug the first run of `make evidence-design` caught

Two bugs turned up building the corpus (cpgos/agent/retrieval.py), both worth recording because the first design
run's own numbers exposed them rather than hiding them:

1. `retailer_pos_week` and `store` belong to the retailer (there is one, in this world), not to the distributor
   partner_id used to scope invoices and promotions. Filtering stores by the distributor's partner_id silently
   returned zero rows, so the first corpus had promotion and claim cards but no POS and almost no invoice cards.
2. Inside the loop building invoice cards, a nested lookup query (the short lines on that invoice) reused the same
   cursor object the outer loop was iterating. Re-executing a cursor you are mid-iteration on truncates the outer
   result to whatever had already been buffered client-side: 1,040 invoices became 1 card. Fixed by giving every
   query its own cursor (a small `rows()` helper, the same shape as `Tools._rows`).

With both fixed the corpus is 2,007 cards (1,040 invoice, 540 POS/price, 312 claim, 110 promotion, 5 term) and a
third issue showed up in the hit-rate numbers themselves, not in a count: searching the whole corpus for every
claim let "claim" cards win almost every time, because a claim's own query is built from the same fields its own
card is built from — the current claim's card is a near-exact match for its own query, every time, crowding out
the promotion or invoice that actually decides it. Fixed by scoping the candidate set to the kinds that could
ever be the decisive record for that claim's kind (`Retriever.search(..., kinds={"promotion"})` for scan-backs,
`{"invoice"}` for shortage and late fees) — not a loosening of the test, but the same domain fact
`cpgos/agent/tools.py` already encodes by never looking a scan-back up in the invoice table.

Scored on California (`make evidence-design`): top-5 hit rate BM25-only 108/108 (100%, mean rank of the gold
record 1.07), hybrid 98/108 (90.7%), embedding-only 3/108 (2.8%, mean rank 198). BM25-only wins outright, not on
the tie-break: the decisive signal is almost always an exact token (a store id, a SKU id, an invoice number), and
cosine similarity over a general-purpose embedding does not privilege an exact numeric match over a topically
similar one. BM25-only ships.

Scored once on Texas and Wisconsin (`make evidence-score`, report 48): 121/122 claims with a decisive record found
in the top 5 (99.2%, mean rank 1.05); 48 claims (spoils) are out of scope for this metric, 0 had no decisive
record. The second measurement found no behavioral difference from today's agent at all: false disputes 0/38,
false approvals 0/119, 13 requests, identically, with or without the retriever. That is a true result, not a
strong one: in this world build only 1 Texas/Wisconsin claim ever reaches `scan_back_no_agreement` and 0 reach
`scan_back_missing_fields` (California, the design region, has 2 and 1) — the heuristics this measurement swaps
out are rare by construction (`p_promo_missing` 2%, `p_claim_store_missing` 3%), so this run shows retrieval does
no harm where it was tried, not that it was tried hard. A later PR with a larger damage rate or a bigger world
would give this a real sample size.

Open: the "Evidence found" panel (web/app/investigation/[id]) shows the same ranked, kind-scoped search a
reviewer can read today; it is not yet a channel for growing the sample above.

## 125. Making the retrieval test mean something: a damaged reference, not just a missing store

Two problems with 123/124, before touching either: first, `cpgos/agent/evidence_score.py` chose which record
kinds to search from the *gold* category (`gold[d]["category"]`), not from the claim's own code. It happened to
agree with `_kind(code, reason)` on every claim, so nothing was actually leaking, but a reviewer should be able
to see that from the line itself, not have to check that it's redundant. Fixed: the kind now comes from
`_kind(claims[d]["code"], claims[d]["raw_reason"])`, the same function the engine itself uses.

Second, and the real gap: decision 124 found `deduction.raw_invoice_ref` is never damaged in this generator, so
BM25's near-100% invoice hit rate was partly because the task was easy — an exact string join already solves it.
Store damage stays exactly as it is (`p_claim_store_missing`, unchanged, still a sample of 1-2 claims, per 124);
character n-gram fuzzy matching has nothing to offer a categorical field that is simply *absent*, only a text
field that is *wrong*. So a reference-damage overlay was added where there was none: `cpgos/finance/evidence.py`
2.1.0 (migration 0024) gives a shortage or late-fee claim's own `raw_invoice_ref` a 15% chance of one digit
becoming a different digit, a 10% chance (independent of the first) of two adjacent digits swapping, an 8% chance
of the leading letters being dropped ("NP1048109" → "1048109"), and a 5% chance of being blank — chosen before any
of this was run, not fit to a result, the same architecture as the rest of the overlay (a photocopy; the original
`deduction.raw_invoice_ref` is never touched). Re-running it on this database (`finance_evidence`.`evidence-2.1.0`)
damaged 41 of 135 shortage/late-fee claims (19 typo, 11 transposed, 6 missing-prefix, 5 blank) and is now also what
`make reconcile` and the live app see — a disclosed, forward-looking change: decisions 1-122's own numbers are
frozen reports already written, but a future `make evaluate` on this database would reflect it.

**The damaged-claims test.** Every scan-back with no store (the existing overlay) and every shortage/late-fee
claim with a damaged reference (the new one), compared by top-5 hit rate and recall@5 against the true invoice
or promotion: today's exact join (a single candidate, never five), BM25 alone, BM25 blended 0.5/0.5 with
character-trigram Jaccard similarity on the reference specifically (`cpgos/agent/retrieval.py::ngram_similarity`,
no dependency), and the 0.5/0.5 embedding hybrid from 123. Second measurement: `investigate()`'s two existing
exact-join branches are joined by a third — `shortage_invoice_not_found`/`late_fee_invoice_not_found` now try a
search first — gated by a rule chosen before any of this was scored: resolved only if the top hit scores at least
0.6 and beats the second-best hit by at least 0.2 (or there is only one candidate); below that, request the
invoice exactly as today. A wrong guess here would misstate the claim's own evidence, not just rank it low, so
the bar is on confidence, not on being the best of a bad set. Winner ships by the design-region reference hit
rate (the metric the new work is actually about); ties go to the simplest in the order exact join, BM25, BM25 +
fuzzy, hybrid.

**Scored once on California (design) then Texas and Wisconsin (report, `make evidence-damage-score`, report 49):**

| Method | CA reference hit@5 | TX+WI reference hit@5 | TX+WI store hit@5 |
|---|---|---|---|
| Exact join (today) | 0/22 | 0/19 | 0/0 (none in this region, as in 124) |
| BM25 | 0/22 | 0/19 | 0/0 |
| BM25 + fuzzy | **14/22 (63.6%)** | **11/19 (57.9%)** | 0/0 |
| Hybrid (embeddings) | 1/22 (4.5%) | 0/19 | 0/0 |

BM25 + fuzzy wins outright, not on the tie-break, and ships. Store-side hit rate was 1/1 for every method except
the embedding hybrid (0/1) on the single California claim, same tiny sample 124 already flagged. The embedding
hybrid barely clears BM25-alone on reference damage either: a general-purpose embedding does not represent "one
digit swapped" as similar text the way a character n-gram does.

**The second measurement found a sharper result than hoped, honestly reported both ways.** On the 19 Texas and
Wisconsin claims with a damaged reference, today's agent (exact join) already carries 2 false disputes that have
nothing to do with retrieval: a corrupted digit occasionally lands on another real invoice number by coincidence
(dense sequential numbers, ~1,040 of them), the engine's exact match "succeeds" against the *wrong* invoice, and
the agent confidently disputes a valid claim using that wrong invoice's receipt or shipment data
(`shortage_not_on_receipt`, `late_fee_on_time_delivery` — rules that only fire once an invoice has already been
found, so the new resolve-by-search branch never even runs for them). The embedding hybrid changes nothing from
today (identical: 2 false disputes, 17 requests, 0 accepts) because it is never confident enough to act. Plain
BM25 (no fuzzy) is a little *worse* than today: 3 false disputes, one more, from a confident-but-wrong plain-token
match that the confidence bar let through. BM25 + fuzzy is the only method that improves anything: it correctly
accepts one valid claim today's agent would only have requested (0 false approvals on that accept), correctly
disputes one genuinely invalid claim, carries the same 2 engine-level collision disputes as today (not zero, not
worse), and needs 15 requests instead of 17. Said plainly: the collision false-disputes are a blind spot in
`cpgos/finance/deductions.py`'s exact match itself, not something any of these four methods fix, because none of
them re-examine a match the engine already thinks succeeded. Fixing that is a different, deeper change than this
PR, and is left open rather than folded quietly into "retrieval wins."

**Shipped:** BM25 + fuzzy (0.5/0.5) as the method `_resolve_invoice` uses when a retriever is given. Plain BM25
is not shipped as a fallback for this specific branch — it measured worse than doing nothing.

Open: the 2 engine-level collision false-disputes; whether `deductions.py` should flag a found invoice whose
receipt/shipment looks inconsistent with the claim as uncertain rather than final, independent of the agent.

## 126. Closing the invoice-collision blind spot: the rule before the score

What 125 left open: `deductions.py`'s exact invoice match (`upper(invoice_number) = upper(raw_invoice_ref)`)
trusts whatever it finds. A corrupted reference that happens to land on a *different* real invoice (dense
sequential numbers, ~1,040 of them in one world) makes the engine compute a shortage's or a late fee's support
from the wrong invoice's receipt or shipment — confidently, using real data, which is why it looked like solid
reasoning in 125 rather than an obvious bug. This is an engine fix (`cpgos/finance/deductions.py`), not an agent
or retrieval one: nothing here touches `investigate.py` or `retrieval.py`.

**The check**, `_invoice_consistent()`, runs the moment an exact match is found, before anything is computed
from it, and only on fields the claim actually has (a field that's simply unknown, like a store damaged away,
is skipped, never counted as a mismatch — this guards against trusting the *wrong* record, not against an
*incomplete* one):

1. **Store.** If the claim names a store, it must be the invoice's ship-to store.
2. **SKU on the invoice** (shortage only; a late fee has no SKU). The claimed SKU must actually be a line on
   the matched invoice.
3. **Timing.** The invoice cannot be dated after the deduction was taken, and not more than 120 days before it
   — a round, independently-chosen bound, not fit to this generator's own 5-60 day window.
4. **Amount.** A shortage cannot claim more than that invoice line's full value (quantity × unit price) plus 5%
   slack; a late fee cannot claim more than the published `late_shipment_fee` term plus 5% slack.

Any failure reclassifies the claim as `shortage_invoice_inconsistent` / `late_fee_invoice_inconsistent`,
verdict `needs_evidence` (the `Assessment` default — recoverable 0, supported unset): never a dispute computed
from a match that might be wrong. `cpgos/agent/investigate.py`'s existing fallback already turns any
`needs_evidence` rule into a request, so the agent needed no code change for this to work; two entries were
added to its `REQUESTS` dict only for a more specific message. `assess_all()` takes `consistency_check: bool =
False`: default off reproduces today's engine exactly (every existing test and `make reconcile` unaffected)
until this is scored and, if it wins, shipped by flipping the default.

**Scored only on fresh worlds never used for the Texas/Wisconsin report before** (`make consistency-seeds`,
mirroring `cpgos/agent/seeds.py`'s pattern exactly: `cpgos/finance/consistency_seeds.py`, world seeds 301+,
evidence seeds 3001+ — neither agent-seeds' range, 101+/2001+, nor the main world's, 7), today's engine
(`consistency_check=False`) against the engine with the check (`True`), same claims, exact McNemar test. Ship
(flip the default to `True`, bump `ENGINE_VERSION`) only if false disputes go down without false approvals
going up; report the honest result either way, as agreed before running it.

**Scored on 8 fresh worlds (`make consistency-seeds`, report 50), 2,944 claims nobody had tuned anything on:**

| | Today (`consistency_check=False`) | With the check (`True`) |
|---|---|---|
| False disputes (valid claims disputed) | 40/730 = 5.5% [4.1%, 7.4%] | 27/712 = 3.8% [2.6%, 5.5%] |
| False approvals (invalid claims accepted) | 7/1598 = 0.4% | 7/1598 = 0.4%, unchanged |

Paired on the same claims: of the 13 where exactly one engine was wrong about a false dispute, all 13 were
today's engine, none were the check's (exact McNemar p = 0.0002). Zero of today's false approvals changed
either way. Of today's 40 false disputes, the check left 27 untouched (real arithmetic disputes, nothing to do
with a wrong invoice -- this fix does not claim to catch those) and converted 13 into a request, never into an
acceptance -- `old_false_disputes_became: {"dispute": 27, "undecided": 13, "accept": 0}`. It introduced exactly
0 new false disputes across all 8 worlds. On the Texas/Wisconsin claims specifically (1,597 of the 2,944): false
disputes 17/418 (4.1%) to 10/407 (2.5%), p = 0.0156; false approvals 2/818 both ways, unchanged.

**Shipped.** `consistency_check` now defaults to `True` (`ENGINE_VERSION` "deductions-2.2.0"); every existing
test passed unchanged under the new default (the check only ever activates on an actual collision, which none
of the small fixture worlds happen to produce), and `cpgos/agent/investigate.py` needed no code change at all
for the fix to take effect -- its existing fallback already turns any `needs_evidence` rule into a request; two
`REQUESTS` entries were added only for a clearer message. `make reconcile` on the main database now reflects
it: the two collision claims from decision 125 (R-0000041, R-0000740) request the invoice instead of disputing.

Open: the 27 false disputes (in total, across the 8 worlds) the check does not touch are ordinary arithmetic
disagreements with the answer key, a different problem than a wrong invoice; closing that gap is future work,
not this one.

## 127. The agent chooses its own next step: the rule before the score

Everything through 126 is a fixed playbook: `investigate.py`'s `_one()` is an if/elif chain written by a
person, with a few retrieval- or consistency-informed branches spliced in. This module (`cpgos/agent/model_agent.py`)
replaces the choice of *which branch to take* with a local model (Ollama, `llama3.1:8b`, $0) that picks the next
tool to call, claim by claim, until it is ready to decide -- the same guardrails, the same filing cabinet, a
different hand choosing which drawer to open.

**Guardrails**, unconditional: the model never touches the database. Every tool call (`promotions`, `pos`,
`invoice`, `earlier_claims`, `retrieval`) is executed by this code under the same read-only `cpgos_agent` role
as today's agent (`cpgos/agent/tools.py`, `cpgos/agent/retrieval.py`) -- it only ever sees the text this module
writes back. A model is never trusted to do arithmetic (the rule already stated in `cpgos/documents/vlm.py`):
the model's "decide" step gives only `action` (accept, dispute, request) and `why`; it never supplies a dollar
figure. The recoverable amount comes from whichever tool established real support: `pos`, once a store and its
promotion(s) are known, computes the scan-back arithmetic directly (the same formula `_infer_store` already
uses); `invoice`, once an exact match is found *and* checked against `_invoice_consistent()` (decision 126),
computes the shortage or late-fee arithmetic the same way `_resolve_invoice` does. Absent either, a dispute
falls back to the engine's own `recoverable_amount` -- and a dispute on a claim the engine never decided at
all (`needs_evidence`), with no support ever established by a tool, is refused and turned into a request
instead: inventing a number there is worse than asking.

**Scope**: a claim the engine already finds `valid` is accepted immediately, zero model calls -- there is no
choice to make there, today's playbook and the model loop agree on it trivially, and skipping it keeps a local
model's latency affordable. Every other claim (`needs_evidence`, `invalid`, `partially_valid`) goes through the
loop, capped at 5 tool-call-or-decide steps; running out of steps without an explicit "decide" still uses
whatever support a tool already established (found while testing: discarding it after step 4 flipped a correct
accept into an unnecessary request) and only falls back to a plain request if nothing was established at all.

**Scored only on fresh worlds never used before** (new seed range, 501+/5001+ -- neither `agent-seeds`'
101+/2001+ nor `consistency-seeds`' 301+/3001+ nor the main world's 7), today's playbook (`inv.investigate`)
against the model loop, same claims, false disputes, false approvals, requests, and tool-call counts, exact
McNemar test, mirroring `cpgos/agent/seeds.py`. **Two fresh worlds**, not eight: a single structured tool-choice
call to a local 8B model costs 2-5 seconds once warm, and a claim can take up to 5 of them, so this run is
timed in tens of minutes rather than agent-seeds' and consistency-seeds' single-digit minutes. Two worlds is a
real, disclosed limitation of pace, not of validity -- the Wilson interval this project already reports on
every rate says exactly how much that smaller sample should be trusted, the same way it already does for the
tiny store-damage samples in 124-126. Ship (make the model loop the one that populates live cases) only if
false disputes and false approvals are each no worse than today's; report the honest result either way.

**Scored on 2 fresh worlds (`make model-seeds`, report 51), 349 claims the engine had not already found
valid.** False disputes and false approvals are precision-style rates, the same convention `cpgos/agent/score.py`
already uses throughout: k wrongly decided *of the claims that method itself chose to act on*, not a share of
one common denominator -- today's playbook and the model loop disputed (and accepted) different numbers of
claims, so the two n's below are not the same group and are not meant to be added or compared directly. 176 is
how many of the 349 claims today's playbook disputed; 78 is how many the model loop disputed. The 95% interval
on each is what should be compared, not the raw n:

| | Today's playbook (n disputed = 176) | Model loop (n disputed = 78) |
|---|---|---|
| False disputes (wrongly-disputed of each method's own disputes) | 0/176 = 0% [0%, 2.1%] | 4/78 = 5.1% [2.0%, 12.5%] |
| False approvals (wrongly-accepted of each method's own accepts, n=6 both) | 0/6 | 0/6, tied |
| Mean tool/decide calls per claim | 0 (fixed code) | 4.89 of a 5-step budget |

Paired on the same claims: of the 4 where exactly one was wrong about a false dispute, all 4 were the model,
none were today's playbook (exact McNemar p = 0.125 -- not significant at 0.05 with only 4 discordant pairs,
but the direction is unanimous: every disagreement favors today, none favor the model). **This fails the
criterion written above outright**: false disputes are worse, not merely not-better, so this does not ship.
`investigate()`'s default stays `inv.investigate` with no model; `investigate_with_model` remains available,
scored, and honestly a loss today.

**Why, by actually reading the 4 claims it got wrong** (docs/decisions.md 123 pattern: look at the mistakes,
not just the rate): 3 are `scan_back_overclaim`, 1 is `scan_back_pos_incomplete` -- exactly the two rules
`_one()`'s fixed playbook gives a specific second check before disputing (an overclaim past the promotion's
*recorded* end is still valid if the shelf price stayed promotional after it; incomplete POS is asked about,
never disputed). The model's tools hand it the same raw numbers (`pos`'s price-drop weeks cover the whole
window, past the recorded end included) but not the specific cross-reference "is the claimed period past the
promotion's own end, and did the price stay down after that" -- a two-hop inference the fixed code performs
mechanically and an 8B local model, working from generic tool summaries alone, did not reliably make. On the
`pos_incomplete` claim, the `pos` tool's own summary said the data was incomplete, and the model disputed
anyway rather than asking -- a reliability gap, not a missing-capability one. Both are honest findings about
*this* tool set and *this* model size, not an indictment of the approach.

A second, independent problem shows up in the tool-call count: 4.89 of 5 steps on average, for claims the
system prompt explicitly says often need none. The model essentially never decided early; it explored until
the budget made it stop. Whether that changed any accept/dispute outcome in this run is unclear (the fallback
on timeout already reuses whatever support was found, per the guardrail above), but it means every claim here
cost close to the full 5 calls regardless, which is the real reason this was scored on 2 worlds, not 8.

Open, for whoever picks this up next: give the model a tool that states the promotion's recorded end next to
whether the price stayed promotional after it, instead of leaving that cross-reference to its own reasoning;
look at why it almost never decides before the step cap despite being told to; and consider whether a larger
or better-tuned model changes either finding before trying this again.

## 128. ARIMA-family baselines in the rolling-origin backtest: the rule before the score

`statsforecast`'s AutoARIMA, AutoETS, and AutoTheta (`cpgos/forecast/stats_models.py`) join the existing
baselines (`cpgos/forecast/models.py`'s naive/seasonal-naive/averages/SES/Croston family, `cpgos/forecast/gbm.py`'s
LightGBM) in the same rolling-origin backtest, scored through the same pipeline (`cpgos/forecast/metrics.py`,
`cpgos/forecast/compare.py`) -- nothing about how a method is judged changes, only which methods are judged.

**The one real design question, decided before any of this was fit:** `data.py`'s own rule is that a week an
item was not stocked is NaN, never zero, and these three methods need a complete, gap-free series to fit at
all. Three options, in order of how bad each is: impute a NaN week as zero (misstates "not on the shelf" as
"sold nothing," which decision 1 of this whole log already refuses to do); fit only on a series' *entire*
history with no NaN anywhere (35.9% of the 30,490 series -- most items started selling partway through the
window, so this throws out two-thirds of the catalogue for a reason that has nothing to do with whether ARIMA
suits them); or fit on each series' most recent 104 weeks only, requiring *that* window to be complete (90.0%
of series) -- the same training-window length `gbm.py` already uses for LightGBM, so this is not a new
assumption, just the same one applied to the same place. Chosen: the third. A series that still has a gap in
its last 104 weeks gets no forecast from these three methods at all (`np.nan`, not zero, not an impute) --
`metrics.rmsse`/`summary` already exclude a NaN forecast from a method's own WRMSSE and `series_scored` count,
the exact mechanism every other method's own gaps already rely on, so no new code was needed to keep this
honest. `AutoTheta`/`AutoETS`/`AutoARIMA` all get `season_length=52` (annual, weekly data); the long-format
frame statsforecast needs is built with an integer `ds` (0..T-1) and `freq=1` -- every series shares the same
week-index columns already, so the real calendar date adds nothing a plain integer doesn't already carry, and
skipping it keeps the one new dependency (`statsforecast==2.1.1`, `requirements.lock`) to exactly what is used.

**Scored at the same dev origins as everything else (`make forecast-design`, rerunnable) and once on the held-out
final 8 weeks (`make forecast-score`).** The test report's version bumps to `forecast-1.1.0`: `forecast-1.0.0`'s
report (decision 103, LightGBM shipped) is a frozen, already-scored file and stays exactly as it is; a new
version number is a new file, not a rewrite. Paired bootstrap (`compare.paired_bootstrap`, already used for
`lgbm_vs_ses` etc.) adds `lgbm_vs_auto_arima`, `lgbm_vs_ets`, `lgbm_vs_theta`, over whichever series both sides
have a real number for. Shown in Planning as one more row each in the same aggregate comparison the page
already reads from `summary.test.scores` -- not wired into the per-series interactive chart (`cmd_publish`),
which would need these three fit at the per-series "future" origin too, a separate, heavier addition left open
below. Reported honestly either way: this adds baselines to compare LightGBM against, it does not change what
ships (`SHIPPED = "lgbm"`, decision 103, untouched).

**Scored once on the held-out final 8 weeks (`reports/forecast-1.1.0_test.json`), same 30,490 series, same test
weeks as `forecast-1.0.0`.** 27,456 of 30,490 series (90.0%, matching the design-region figure above) had a
complete last-104-week window and got a real forecast from all three; the other 3,034 get no number from these
three at all, never a zero, the same thing every other method's own gaps already do.

| Method | WRMSSE | vs. LightGBM (paired bootstrap, same eligible series) |
|---|---|---|
| LightGBM (shipped) | **0.8551** | |
| AutoARIMA | 0.9029 | LightGBM lower by 0.0481, 5.3% relative [95% CI 4.1%, 6.1%] |
| AutoETS | 0.9101 | LightGBM lower by 0.0553, 6.1% relative [4.7%, 6.9%] |
| AutoTheta | 0.9194 | LightGBM lower by 0.0645, 7.0% relative [5.6%, 7.9%] |

LightGBM wins against all three, on the same held-out weeks, by a margin whose confidence interval excludes
zero in every case. **Ships unchanged**: `SHIPPED = "lgbm"` stays exactly as decision 103 left it; nothing here
was close enough to warrant revisiting that. The honest value of this PR is the comparison itself (Planning now
shows every method side by side, including these three, with the 10.0% of the catalogue they cannot cover named
explicitly) and a documented $0 local check that a more standard forecasting method was tried and did not beat
what already ships.

Open: fit the ARIMA family at the per-series "future" origin too, so the interactive chart in `cmd_publish` can
show them alongside LightGBM on a specific item, not only in the aggregate table; consider whether a shorter or
longer window changes which series are eligible without changing which method wins.

## 129. Entity reconciliation: the rule before the score

This project's own finance world has exactly one retailer, "Walmart (M5)", and one distributor, "KeHE"
(`cpgos/finance/world.py`) -- a single name has no variant problem worth measuring, and the schema's own
`partner_external_id`/`product_identifier` tables (decision 5, migration 0002) were designed for exactly this
and have sat unused since Phase 1. To measure fuzzy matching honestly needs a directory with real near-neighbors
to tell apart, so `cpgos/entities/directory.py` adds a small, hand-built list of 24 real, publicly known retailer
names and 12 real distributor names (Walmart, Target, Kroger, Costco, KeHE, UNFI, Sysco, and so on) -- public
knowledge, not a licensed dataset, the same level of fact as the Inmar/HighRadius rates already cited in
`docs/confido_fit.md`. For product, the canonical set is the real M5 `sku_code`s already in the database; no new
data.

**Variants**, `cpgos/entities/variants.py`: deterministic, the same overlay style as the reference damage in
decision 125 -- which op applies, and any randomness that op itself needs, both come from `draw(seed, kind, key)`
(`cpgos/finance/evidence.py`), never an unseeded RNG, so the exact held-out set can be regenerated from the seed
alone. Name ops: a one-character typo, drop or add a legal suffix (Inc/LLC/Corp/Co/Ltd), abbreviate a known word
(Corporation to Corp, Wholesale to Whsl), swap the first two words, drop the last word, change case. Code ops: a
one-character typo, an adjacent-character transpose, drop a separator, change case, truncate the last character,
duplicate a character. A variant is never a no-op (checked: `test_entities.py`); a real OCR misread or a
remittance payer's own spelling is exactly this shape of noise, not randomly scrambled text.

**Four methods**, `cpgos/entities/match.py`: exact string equality; normalized (lowercased, punctuation
stripped, legal suffixes removed for names); character n-gram Jaccard (`cpgos/agent/retrieval.py::ngram_similarity`,
reused, not reimplemented); cosine similarity over Ollama `nomic-embed-text` embeddings. The last two only ever
auto-accept when the top candidate clears a threshold and beats the runner-up by a margin -- the same
confidence-over-coverage bar `_resolve_invoice` already uses for a damaged invoice reference (decision 125):
a wrong guess here would misdirect real correspondence to the wrong retailer or the wrong SKU, not just rank it
low. Below the bar, or no candidate at all for exact/normalized: sent to a person, never guessed.

**Design pass** (`make entity-design`, rerunnable, seed 701, 8 variants per retailer/distributor name and 3 per
a 300-SKU sample): thresholds were set before this ran (0.5/0.15 n-gram and 0.8/0.03 embedding for names, mirroring
the retrieval defaults already in this repo) and checked only for catastrophic failure, not fit to the result --
the one adjustment made here, before any held-out data was touched, was raising the code n-gram bar to 0.85/0.1
after design data showed why a looser one is unsafe for codes specifically: two real SKU codes a single digit
apart (`FOODS_3_152` next to `FOODS_3_153`) can make a typo'd variant of one score higher against the *other*,
confidently and wrongly -- the same collision shape decision 126 found for invoice numbers, now found for product
codes, by exact match as readily as by n-gram (both matched `FOODS_2_271`'s typo variant to the real but wrong
`FOODS_3_271`, confidence 1.0). No threshold removes this risk entirely; 0.85/0.1 was chosen to keep it rare, not
to eliminate it, and that limit is reported, not hidden.

**Ship rule, fixed before the held-out run:** per entity kind (name, code), the method with the highest recall
among those with no wrong auto-accept on the design pass ships; a design-pass lead is treated as noise rather
than a real win when the two methods' 95% intervals overlap as heavily as embedding's did against n-gram's on
names in this design pass, and ties (including that kind of practical tie) go to the simpler, cheaper method --
the same tie-break order already used for retrieval (decision 123): exact, normalized, n-gram, embedding.

**Scored once on held-out variants never used while designing** (`make entity-score`, seed 7001, refuses a
second run of the same version): 24 retailers + 12 distributors x 8 variants = 288 name variants; a fresh
300-SKU sample x 3 variants = 900 code variants.

| Name variants (n=288) | Precision | Recall | Sent to a person |
|---|---|---|---|
| Exact | n/a (0 accepted) | 0% | 100% |
| Normalized | 100% (80/80) | 27.8% [22.9%, 33.2%] | 72.2% |
| N-gram (0.5/0.15) | 100% (186/186) | 64.6% [58.9%, 69.9%] | 35.4% |
| Embedding | 100% (182/182) | 63.2% [57.5%, 68.6%] | 36.8% |

| Code variants (n=900) | Precision | Recall | Sent to a person |
|---|---|---|---|
| Exact | 0% (0/3, 3 wrong) | 0% | 99.7% |
| Normalized | 99.2% (392/395) | 43.6% [40.4%, 46.8%] | 56.1% |
| N-gram (0.85/0.1) | 98.8% (484/490) | 53.8% [50.5%, 57.0%] | 45.6% |
| Embedding | 96.3% (436/453) | 48.4% [45.2%, 51.7%] | 49.7% |

**Shipped: character n-gram, both kinds.** On names it wins outright on the held-out set too (64.6% recall
against embedding's 63.2%, both at 100% precision), not only by the design-pass tie-break, and needs no Ollama
call at match time. On codes it is the clear winner on both precision and recall; embeddings are measurably
worse at telling two digit-strings apart, the same finding decision 125 already made for invoice references.
Exact match is not shipped for either kind: on names it is useless against disclosed noise by construction (a
variant is never identical to its canonical); on codes it is actively dangerous -- all 3 of its held-out
auto-accepts were confidently wrong, the same pure-digit-collision risk the design pass already showed (and
decision 126 already found for invoice numbers). No method reaches 100% precision on codes: a single-digit
typo of one real SKU can land on a different real SKU, and nothing short of a second signal (a store, a
description, a price) can fully rule that out -- reported as a real limit, not threshold-tuned away.

Open: wire the shipped n-gram matcher somewhere a real free-text name or code is read today (the one real
candidate, FATURA's `seller_name`/`buyer_name`, is itself fake/unrelated template data per `cpgos/documents
/fatura.py`, not a real retailer or distributor name -- there is no live field in this project's own pipeline yet
that needs this); until then it is shown on the Evaluation Lab page as a scored, honest capability with example
"matched to" chips, not yet load-bearing in any live decision.

## 130. Expected deductions from the plan: the rule before the score

Today's engine decides a scan-back claim reactively, from real POS units during the promo window
(`cpgos/finance/deductions.py`'s `supported` -- allowance_per_unit times POS units already sold). That
needs POS to be complete, which can lag; a gap sends the claim to a person as `scan_back_pos_incomplete`
with no dollar estimate at all. This measures a second, independent estimate of what a claim *should* be,
computed from the promotion's own terms and the brand's own forecaster (`cpgos/forecast`, shipped in Phase
5) -- known the moment the promotion is on the calendar, before any POS data or the claim itself exists.
This is the "connected plan" idea from `docs/confido_fit.md` 3.2, made concrete and measured, not assumed.

**Two expectations per claim**, `cpgos/finance/expected.py`, for every scan-back claim with at least one
real promotion on file (`scan_back_no_agreement`/`scan_back_missing_fields` claims have no terms to expect
anything from, and are out of scope for this metric, same convention as decision 123's no-decisive-record
claims):

1. `expected_pos` = the engine's own `a.supported` -- real POS units times the allowance, nothing
   recomputed. This is what today's engine already uses to decide; reported here only as the reference
   point a reviewer can sanity-check the forecast estimate against, not as a new signal.
2. `expected_forecast` = allowance_per_unit times forecast units, summed over the promo's weeks, where
   the forecast is SES (`cpgos/forecast/models.py`, the same $0, no-training baseline family already
   scored in decision 103) run on the real M5 history up to the week before the promotion starts, on the
   cached series (`data/processed/forecast/m5_weekly.npz`) matched by the claim's own store and SKU. Not
   the shipped LightGBM: retraining a global model per promotion origin is not affordable at this claim
   volume, and SES needs no training at all, so is cheap to run on every claim with no cassette or
   Ollama dependency. A promotion whose (store, SKU) pair is not in the cached M5 series (should not
   happen; every claim's SKU and store trace to the same loader) gets no forecast estimate, not a zero.
   Each claim's claimed allowance is checked against its own promotion's terms independently of other
   claims against the same promotion -- duplicate-claim consumption (decision 1's "first claim uses up
   the support") is a different problem the engine's own `scan_back_duplicate` rule already owns, and is
   not re-solved here.

**The flag**, checked only against `expected_forecast` (the new signal; `expected_pos` is not re-flagged
since that is only the engine's own number restated): a claim is flagged "likely inflated" when
`claimed > expected_forecast * (1 + margin)`. The margin is chosen on development simulated ledgers, before
any held-out score, the same way decision 125's confidence bar was: wide enough that a forecaster's normal
error does not flag a genuinely valid claim, narrow enough to still catch a real overclaim.

**What "today's engine with no expectation check" means here:** the engine is not changed by this PR --
`assess_all()` runs exactly as shipped, and its own verdict (dispute/accept/request) is the baseline
detection rate for comparison. The forecast flag runs alongside it, never replacing it, and is scored on
three things: precision and recall of the flag against ground truth (`eval.gt_deduction.reason =
'overclaim'` vs `'valid'`, scan-back claims with a promotion on file only); dollars caught before payment
-- specifically, invalid dollars (`amount - valid_amount`) on claims the engine itself would NOT have
disputed (verdict `valid` or `needs_evidence`, i.e. money that is not already stopped) that the flag catches;
and valid claims wrongly flagged (false positives against `reason = 'valid'`).

**Scored once on held-out simulated ledgers never used while choosing the margin** (`make expected-seeds`,
world seed 901+, evidence seed 9001+ -- a fresh range, none of 101+/2001+, 301+/3001+, 501+/5001+, or the
main ledger's). Ships only if the flag's precision is no worse than the engine's own false-dispute rate
(a wrong flag is exactly as costly as a wrong dispute: friction on a valid claim) and it catches real
dollars on claims the engine alone would not have stopped; reported honestly either way, including if the
sample of engine-missed overclaims is too small to say anything with confidence -- the Wilson interval on
every rate here says so either way.

**UI, if it ships:** on each scan-back case, an "expected vs. claimed" bar showing the dollar gap between
`claimed` and `expected_forecast`; a card on the Today page, "inflated before paid," counting open claims
currently flagged and the dollars at stake, not yet reconciled.

**Scored once** (`make expected-seeds`, report 54, 8 fresh simulated ledgers, seeds 901-908/9001-9008,
margin 0.30): 776 claims in scope (83 overclaim, 693 valid -- a base rate of inflated claims of 10.7%).

| | Forecast-based flag (the rule above) |
|---|---|
| Valid claims wrongly flagged | **47.91%** (332/693) [44.2%, 51.6%] |
| Engine's own false-dispute rate, same 693 claims, for comparison | 0.72% (5/693) [0.3%, 1.7%] |
| Precision | 10.75% (40/372) [8.0%, 14.3%] |
| Base rate of inflated claims (83 of 776), for comparison | 10.70% [8.7%, 13.1%] |
| Recall | 48.19% (40/83) [37.8%, 58.8%] |
| Overclaims the engine alone would not have stopped | 13/83 (15.7%) |
| Of those: dollars caught before payment / still missed | $18.93 / $17.45 (of $36.38 at stake) |

**Fails the criterion written above outright**, the same way decision 127 did -- but the criterion itself,
as first written, compared two different measures without saying so: precision (40/372, a share of what
the flag accepted) against the engine's own false-dispute rate (5/693, a share of the valid claims), not
a ratio either number can honestly be divided into. The like-for-like reading is valid claims wrongly
flagged (332/693 = 47.91%) against the engine's false-dispute rate (5/693 = 0.72%), both a share of the
same 693 valid claims -- essentially one valid claim in two would be wrongly flagged, against fewer than
one in a hundred today. On its own terms, precision is just as damning: 40/372 = 10.75% is statistically
indistinguishable from the base rate of inflated claims in this sample (83/776 = 10.70%), meaning the flag
accepts an inflated claim at almost exactly the rate blind guessing would -- no lift at all. **Fails under
either reading. Not shipped.**

**Before accepting that as the answer, the result was checked for a bug, not just a loss** (the same
discipline decision 127 used: read the actual mistakes, not just the rate). First, a second, descriptive-
only computation: the identical flag logic (same join, same margin, same scoped claims) applied to
`expected_pos` -- the engine's own real-POS number, already trusted elsewhere in this codebase --
instead of `expected_forecast`. This is not a second rule (decision 130's own rule above was written
against the forecast flag alone, before any of this was scored, and ship/no-ship is decided on that rule
only) -- it exists purely to rule out a shared plumbing bug: precision 58.97% (46/78), recall 55.42%
(46/83), valid claims wrongly flagged 4.62% (32/693). Sane numbers, from the exact same code path. The
join, the margin arithmetic, and the scoring are not the problem.

**Reading the actual false positives** (one held-out ledger, seed 901, regenerated once for inspection
only -- never a second score): every one of the 42 false positives on that ledger shares the same shape.
Four examples, store/SKU/period/claimed/`expected_forecast` (SES) vs `expected_pos` (real POS):

| Store/SKU/period | Claimed | expected_forecast | expected_pos |
|---|---|---|---|
| CA_2 / FOODS_3_355 / 2015-08-24..10-18 | $12.84 | **$0.00** | $12.84 |
| WI_3 / FOODS_3_788 / 2016-02-01..03-27 | $27.12 | **$0.00** | $24.96 |
| CA_2 / FOODS_3_261 / 2016-02-15..04-10 | $25.50 | **$0.00** | $25.50 |
| WI_2 / FOODS_3_422 / 2015-12-28..02-21 | $96.30 | **$0.00** | $70.92 |

In every case the item's real sales history has a long run of zero-sale weeks immediately before the
promotion starts (the last ~10-14 weeks of history are 0, 0, 0, ...), and SES's exponentially-weighted
level decays toward that recent zero and never recovers before the forecast origin -- the forecast comes
out at 1e-7 to 1e-15 units, read by the flag as "expected zero," so any real claim at all clears the
margin. This is not a join or a units bug (the POS-based numbers above, built from the same deduction and
the same store/SKU, are exactly right); it is SES being the wrong local baseline for an intermittent-
demand item specifically, the same distinction `cpgos/forecast/models.py`'s Croston/SBA/TSB family exists
for (decision 103). A quick, non-scored check on these four examples: SBA and Croston land close to the
true POS units (22.7, 99.8, 12.0, 33.1 against real units implied by $12.84/$0.12=107, $24.96/$0.24=104,
$25.50/$0.30=85, $70.92/$0.18=394 -- still short, but off by a multiple, not by fourteen orders of
magnitude); TSB barely moves off zero on two of the four. None of this was turned into a second scored
run: picking a different forecast method after seeing the held-out result is exactly the kind of
after-the-fact tuning this whole log refuses to do, for a threshold or for a method choice alike.

**Shipped as "evaluated, not shipped."** The forecast-based flag is not wired into any live decision, any
claim page, or the Today page -- there is no "expected vs. claimed" bar and no "inflated before paid"
card, since neither was earned. The result is shown on the Evaluation Lab page as a scored, honest
negative, the same way the model-chosen agent loop (decision 127) and the ARIMA-family baselines
(decision 128) are. `expected_pos`'s descriptive numbers are shown beside it, labeled as not part of the
ship decision, so a reader sees the plumbing was sound and the forecast was the problem, not guesswork
about which.

Open, for whoever picks this up next: redo `expected_forecast` with a demand-class-aware method (Croston
or SBA for intermittent series, the same split `cpgos/forecast/metrics.py::demand_class` already makes)
instead of SES uniformly, and score it once, on a fresh seed range never used here (not 901-908) --
decision 1's own rule applies to a whole new PR the same way it applies to this one.

## 131. Root-causing a flaky test, not rerunning it until green

`tests/test_cases.py::test_model_letters_are_used_only_when_every_number_traces` asserts a model-drafted
letter's unsupported numbers are exactly `{"30", "99.99"}` -- a `FakeModel` invents a fee ("$99.99...
within 30 days") on every third case, and nothing else should ever go unsourced. It failed intermittently
in CI (always the same shape: "30" missing from the set, as if it had traced to something real) and once
locally, always passing again on a rerun. Rerunning until green was refused; the actual mechanism is below.

**Reproduced.** `cases.queue()`'s ordering, and so which case lands on the model's every-third-case slot,
depends on `world_clock.as_of_date` (via `window_open`). The fixture's own `build_world()` already inserts
a fixed `as_of` (the sales fixture's last week + 6 days) before the test ever runs -- not an unpinned
`current_date()` fallback, the first hypothesis checked and ruled out for this specific fixture. Overriding
`as_of` directly (never something the unmodified test does; done here only to explore what a shifted queue
order would expose) reproduced the exact failure on the first value tried: at `as_of = 2025-10-27`, claim
R-0000075 landed on the invented-fee slot, and its own `calculation.inputs.deduction_id` happened to be
`30` -- the same number the fake model invented.

**The actual cause**: `letter.verify()`'s number-tracing allowlist is built from `json.dumps` of the
claim, facts, and calculations passed to it. `letter.py`'s own `_IDS` regex already strips *formatted*
record ids found in free text (`R-0000075`, `NP1048109`, `CA_1`) before counting numbers -- its own
docstring says "ids are ids" -- but it only matches prefixed, textual patterns. A bare internal integer
key like `"deduction_id": 30` inside a `calculations` dict looks identical to a real fact once dumped to
JSON, and was never stripped. Any case whose own internal id (`deduction_id`, `calculation_id`, `sku_id`,
`store_id`, every surrogate key `engine_evidence`/`inputs` carries) happens to equal a number in the
letter -- invented or genuine -- gets that number silently "verified," a real gap in a safety check whose
whole job is catching an invented number, not only a test artifact of this one fixture.

**Fixed the cause**: `cpgos/agent/letter.py` (`LETTER_VERSION` 1.5.0 to 1.6.0) adds `_drop_internal_ids`,
which recursively removes any dict key ending in `_id` from the sources before they are dumped to JSON
and scanned for numbers -- a general rule, not a hand-listed set of field names, so a new surrogate key
added later is covered automatically. `tests/test_letter.py` gets two regression tests built directly from
the reproduction (a `calculation_id`/`deduction_id`/`sku_id`/`store_id` of 30 beside a model-invented "30
days"); both fail against the pre-fix code for the exact reason found (verified by stashing the fix and
re-running them) and pass against the fix.

**Also checked and not the cause**: case ordering itself. `queue()`'s SQL has an explicit `ORDER BY
c.case_id`, every `DISTINCT ON` in `_LATEST` orders its partition by a unique serial id, and
`investigate()`/`save()` process and insert claims in a fixed `ORDER BY 1` (deduction_id) order -- no
missing `ORDER BY` was found, and 15 local runs with hash randomization varied (`PYTHONHASHSEED=random`)
never reproduced a failure, consistent with this fixture's seed-7 world simply not containing a
collision today. The fixture's `FakeModel` was still changed to invent a number and day count
(`$654,321.99`, `7,654 days`) far outside any plausible claim amount, day count, or row id in a
fixture this small, as a second, independent layer against the same class of coincidence -- defense in
depth, not the fix.

**What likely made this environment-sensitive**: every CI failure observed was on `backend-latest-deps`
(unpinned dependency versions) or a long-lived local `.venv` that had drifted from `requirements.lock`
over months of ad-hoc installs in this same session -- never the pinned `backend (3.10)`/`backend (3.12)`
jobs. A version difference in a query-execution or world-generation dependency shifting exactly which
claim lands on the colliding slot is the most likely trigger; it was not pinned down precisely, and is not
needed to be: the fix removes the underlying defect regardless of which dependency version exposes it.

**Why two CI workflow runs fired on the same commit, and the fix**: `.github/workflows/ci.yml`'s
`on:` block had `push:` and `pull_request:` both unfiltered. Pushing a commit to a branch with an open
pull request fires both -- `push` for the commit itself, `pull_request` for the PR's "synchronize" event
-- running the identical workflow twice, which is also why two sets of checks (sometimes one green, one
red, for what GitHub's UI shows as "the same commit") have appeared on every PR in this log. `push` is now
restricted to `branches: [main]`, so a feature-branch push triggers only `pull_request`, and a direct push
to `main` (after a squash-merge) still runs CI once, as a post-merge sanity check.

## 132. Prophet in the rolling-origin backtest, on a stratified sample: the rule before the score

Prophet (`prophet==1.5.0`, released 2026-10-05; 1.6.0 was three days old when this was written and was not
taken) is added as one more method in the same rolling-origin backtest, judged by the same code
(`cpgos/forecast/metrics.py`, `cpgos/forecast/compare.py`). Prophet fits one Stan model per series (about
0.16 s each on this machine), so it is run on a fixed sample, not the whole catalogue. Everything below was
written before any Prophet forecast was scored.

**The sample.** 3,000 of the 30,490 series, stratified by Syntetos-Boylan demand class
(`metrics.demand_class`) computed on the weeks *before* the held-out test origin only. Proportional
allocation, rounded by largest remainder: smooth 1,554, erratic 182, intermittent 1,019, lumpy 245 (all
30,490 series fall in one of these four at that origin; none is "no sales"). Within each class, series are
drawn without replacement with `numpy.random.default_rng(132)`. The same 3,000 series are used at every
development origin and at the test origin, and their ids are saved in the report so the sample can be
checked.

**Prophet's settings, fixed now and not tuned on any result.** Fit on every stocked week before the origin;
weeks an item was not stocked (NaN, `data.py`'s rule) are left out, not filled with zero. Prophet takes
gaps natively, so unlike the ARIMA family (decision 128) it needs no complete window and every sampled
series with at least 2 stocked weeks gets a forecast. Linear growth, default changepoint prior (0.05),
yearly seasonality on (Prophet's default Fourier order), weekly and daily seasonality off (the data is
weekly), no holiday or regressor terms: Prophet as it is normally used out of the box. Forecasts are
clipped at zero. The development origins only report numbers; nothing about these settings may change
after seeing them except to fix a bug, and any such fix gets written up here.

**LightGBM's side.** The shipped model (`gbm-1.2.0`, decision 103), trained exactly as it ships, on all
30,490 series at the test origin. It is then restricted to the 3,000 sampled series and not retrained on
the sample. Its full-catalogue test WRMSSE has to come out at 0.8551 again (`forecast-1.1.0`), which checks
that it is the same model and not a new fit that happens to differ.

**Scoring rule.** Scored once on the held-out final 8 weeks (2016-03-28 to 2016-05-16), on the sample, with
WRMSSE as defined in `metrics.py` (dollar weights from the last 52 training weeks, renormalised inside the
sample). The deciding number is `compare.paired_bootstrap(rmsse_lgbm, rmsse_prophet, weights)` (2,000
resamples, seed 0) over every sampled series where both have a real number.
- **Prophet wins** only if LightGBM minus Prophet is positive and its 95% interval lies entirely above zero.
  A win on a 10% sample does not change `SHIPPED` by itself: it would justify a full-catalogue Prophet run
  under a new version before any change to what ships.
- **LightGBM wins** if the interval lies entirely below zero. **No difference** if it straddles zero. In
  both cases LightGBM stays, and Prophet is reported as a comparison only.
- Also reported, with no significance claim: mean RMSSE per demand class, and seasonal naive,
  exponential smoothing and the ARIMA family on the same sample for context.

Commands: `make prophet-design` (development origins, can be rerun), `make prophet-score` (once; it
refuses to run if `reports/prophet-1.0.0_test.json` already exists).

**Development origins (reported only, settings unchanged).** Prophet's WRMSSE on the sample was 1.403, 1.261,
1.267 and 1.344 at the four origins, against LightGBM's 0.830, 0.834, 0.824 and 0.880. The paired interval
excluded zero in LightGBM's favour at every origin. Nothing was changed in response; the settings above went
to the test exactly as written.

**Scored once on the held-out final 8 weeks (`reports/prophet-1.0.0_test.json`).** The LightGBM check passed:
its full-catalogue test WRMSSE reproduced 0.8551. Prophet produced a forecast for all 3,000 sampled series.

| Method, same 3,000 series | WRMSSE | vs. LightGBM (paired bootstrap) |
|---|---|---|
| LightGBM (shipped) | **0.8630** | |
| Exponential smoothing | 0.9087 | LightGBM lower by 0.0457 [95% CI 0.0192, 0.0753] |
| AutoARIMA (2,698 eligible) | 0.9209 | LightGBM lower by 0.0554 [0.0300, 0.0810] |
| **Prophet** | **1.2640** | **LightGBM lower by 0.4011, 31.7% of Prophet's error [95% CI 21.3%, 47.4%]** |
| Seasonal naive | 1.3271 | LightGBM lower by 0.4641 |

Mean RMSSE by class, Prophet vs LightGBM: smooth 1.118 vs 0.778, erratic 0.832 vs 0.671, intermittent 1.161 vs
0.879, lumpy 1.148 vs 0.781. **Verdict: LightGBM wins.** The interval lies entirely below zero, so `SHIPPED`
stays `"lgbm"`. Prophet loses in every demand class, and on the sample it also loses clearly to plain
exponential smoothing, coming in only a little ahead of "same week last year". The sample's other numbers
line up with the full-catalogue test (LightGBM 0.863 here vs 0.855 there; the ARIMA family 5% to 7% behind,
as in decision 128), which is a sign the sample represents the catalogue fairly.

Why, stated as a hypothesis and not tested here (testing it would mean reusing the test weeks): Prophet fits
a trend with changepoints plus yearly Fourier terms to each series on its own. On short, noisy, mostly
low-volume weekly retail series, that projects recent wiggles forward as trend and seasonality. LightGBM
pools information across 30,490 series and gets the planned price and calendar. That matches how Prophet
has done on M-competition-style data in published comparisons. It was not tuned here (no changepoint search,
no holiday terms, no log transform), on purpose: the rule tested Prophet as it is normally used out of the box.

Open: a tuned Prophet (changepoint prior chosen on development origins, M5 event days as holidays) would
need its own version and its own rule; given a gap this size, it is unlikely to change the decision.

## 133. The public copy re-records every answer; a stale one can no longer pass unnoticed

**Root cause.** `scripts/public_snapshot.py`'s `Recorder.get` began with `if p.exists(): return
json.loads(p.read_text())`, and `image()` had the same shortcut. So any request path that already had a file
was never asked again. This came in with #14, when the public copy was first built. A changed endpoint went on
serving its old answer until someone deleted that file by hand. PR #47 (decision 132) hit this:
`/api/forecast/summary` gained the Prophet comparison, and `make public-snapshot` reported "recorded 0
answers". Two knock-on effects made it worse than one stale file. A stale *list* answer (`/api/cases`,
`/api/deductions`, the forecast lists) also decided which detail pages were recorded, so a new case's pages
were never recorded at all. And files for paths the app no longer asks for were never removed. Shown on the
old code directly: with the API changed to answer 1.26, the old recorder returned 0.86 and left the file
untouched.

**Fix.** Every run asks the API for every answer and compares it byte for byte with the file on disk. A file
is written only when it differs, and its path is listed as changed or new. Every file this run produced is
tracked, and any other file under `snap/` is an orphan: `make public-snapshot` removes it and lists it.
`make public-snapshot-check` writes nothing and exits 1 if anything at all is changed, missing or orphaned,
or if `manifest.json` differs. So "is the public copy current?" is now a command with an answer, not a
memory test. The check cannot run in CI, because CI has no loaded M5 database; it is a pre-merge step for
any PR that changes an endpoint.

**Regression tests** (`tests/test_public_snapshot.py`), against a small API whose answer the test changes:
a changed answer is re-recorded (fails on the old behaviour); a new list item gets its detail page and a
dropped one is pruned; check mode fails and writes nothing.

**What was stale, measured.** A full re-record against the live API (3,887 answers, 154 invoice images)
found 0 changed, 0 new and 0 orphaned files. Before PR #47, exactly one file was stale,
`_api_forecast_summary.json`, and it was refreshed by hand in that PR. Earlier PRs had been deleting their
changed files by hand correctly; the risk was that this relied on remembering. A second, separate
`--check` run also matched byte for byte, which shows every recorded answer is deterministic. Without that,
the check would raise false alarms.

**Cost, stated honestly.** Re-recording everything is slower than reusing files. CPU time was about
3 minutes. Wall-clock time could not be measured end to end, because the Mac slept on battery during both
runs (3 h 41 min and 5 h 26 min elapsed, confirmed in `pmset -g log`). Timing endpoints one by one puts an
awake run at roughly 10 minutes, most of it 312 case-evidence requests at about 1.6 s each.

**Correction found in review, before merge.** The first version of this fix introduced a new loss. A request
that failed (non-200, or an optional endpoint that was briefly down) was never marked as seen, so its
existing file was pruned as an orphan. If it was a list, every detail page under it went too. The old code
never deleted anything, so a transient outage would have cost more than before. Now, if any request failed
this run, nothing is pruned: the orphans are printed with "pruning skipped: N request(s) failed". The
regression test records once, makes the list endpoint return 500, and asserts every file is still there; it
fails on the first version of this fix.

## 134. dbt over the existing database: models, tests, and the role it runs as, decided before building

dbt-core with dbt-postgres models the data that is already in Postgres. Nothing new is loaded, and no
existing table, view or migration-owned object is changed. The project is in `dbt/`.

**Runs as its own role, enforced by the database.** A new role, `cpgos_analytics` (migration 0025),
can read only the ledger tables the models use (trading partners, invoices, payments, remittance lines,
cash applications, deduction codes, deductions, deduction assessments, investigation cases, audit events,
`world_clock`) plus `eval.report`, the published scored reports. It can create objects only in two schemas of
its own, `analytics_staging` and `analytics_marts`. It gets nothing in the `evidence` schema (the hidden
damage overlay) and nothing in `eval.gt_*` or the document gold tables (verified labels). It has no write
on any ledger table. dbt connects as the project user and switches to this role (`role:` in the profile,
the same `SET ROLE` mechanism the agent uses), so a model that reached for verified labels or tried to write
a ledger row would fail on a permission error, not on review. A test asserts exactly that.

**Staging (views, `analytics_staging`)**: one model per source table, renamed and typed but not filtered:
`stg_invoices`, `stg_payments`, `stg_remittance_lines`, `stg_cash_applications`, `stg_deduction_codes`,
`stg_deductions`, `stg_deduction_assessments`, `stg_investigation_cases`, `stg_agent_recommendations` and
`stg_human_decisions` (both from `audit_event`), and `stg_eval_reports`.

**Marts (tables, `analytics_marts`)**:
- `fct_remittance_lines`: one row per remittance line, with what was applied to it by status and method,
  and what is still unapplied.
- `fct_deductions`: one row per claim, with its code family, the latest engine assessment, and the latest
  investigation case with the agent's recommendation and any human decision. "Latest" uses exactly the
  rule the app uses (`cpgos/agent/cases.py` `_LATEST`: highest `case_id` per claim, highest
  `audit_event_id` per case; for assessments, highest `assessment_id` per claim), so the mart and the
  review queue cannot disagree. A pytest check compares the two on the same database.
- `mart_deductions_by_family`: claims, dollars and recoverable dollars by code family and engine verdict.
- `mart_eval_releases`: every scored report by kind, with its release number within that kind (ordered
  by time) and whether it is the latest. These are the "evaluation metrics": the history of every
  version that was scored, which the Releases page in PR C will read.

**dbt tests**: `unique` and `not_null` on every model's key; `relationships` from each foreign key to its
staging parent (cash application to invoice and to remittance line, remittance line to payment, deduction
to code, assessment to deduction, case to deduction, mart rows to their staging rows); `accepted_values`
on every status, method, verdict and code-family column, copied from the CHECK constraints in the
migrations (a test that disagrees with the schema is a finding about one or the other); and two singular
tests: claims and dollars in `mart_deductions_by_family` add up exactly to `stg_deductions`, so the joins
neither drop nor double-count a claim, and `fct_remittance_lines` has exactly one row per remittance line.

**The rule in place of "scored once"**: these tests are written from the schema and the app's own rules,
then run once on the real database. A test that fails on real data is reported as a finding and
investigated, not loosened until it passes.

**CI**: CI's Postgres has no M5 data, so a pytest test builds a throwaway database the way every other
database test does (migrate, build a small seeded ledger, run the investigation), then runs `dbt build`
against it as `cpgos_analytics` and requires every model and test to pass. It runs inside the existing
backend job on Python 3.10 and 3.12, with no new CI service. **Lineage**: `docs/dbt.md` holds the lineage
graph as a Mermaid diagram generated from dbt's own manifest (`make dbt-docs`). A test regenerates it
and fails if the committed diagram has drifted from the models.

Versions: `dbt-core` and `dbt-postgres` pinned to releases at least two weeks old at the time of writing.

**Built and run once on the real database.** 16 models (12 staging views, 4 mart tables) and 107 dbt tests:
16 unique, 52 not_null, 19 relationships, 17 accepted_values, 3 singular. Lineage is in `docs/dbt.md`.

**A modelling bug found while building, before the first commit.** The first full run passed all 106 tests
that existed then, which was a reason to check the numbers, not to stop. `fct_remittance_lines` labelled 312
lines "unmatched" with unapplied cash of **-$38,091.40**. All 312 were the lines a retailer uses to take a
deduction: negative net, no gross, each one referenced by a claim. They are the claim, not cash waiting to be
applied, and calling them unmatched would have told a reader $38K of cash needed matching. Fix: a line a
claim points at gets the state `deduction` and contributes nothing to unapplied cash. The test that would
have caught it, `assert_unapplied_cash_is_never_negative`, was added first and failed on exactly those 312
rows; it passes after the fix. Real database now: 875 lines approved, 109 proposed, 312 deduction lines,
0 unmatched.

**The marts agree with the app.** On the real database, `fct_deductions` and the review queue
(`cases.queue`) hold the same 312 cases with the same agent action and engine verdict, 312 of 312.
`tests/test_dbt.py` checks the same agreement on a freshly built ledger in CI.

**Dependency choice, changed from the plan.** dbt is in its own environment (`.venv-dbt`,
`requirements-dbt.lock`, 67 pins resolved no later than 2026-11-29), not in `requirements.lock`. Putting it
in the app's lock pulled in about 50 packages the app never imports (a metrics engine, protobuf, a
usage-telemetry client) and forced python-dateutil from 4.0.0 down to 2.9 on Python 3.12. dbt's anonymous
usage tracking is switched off both in `dbt_project.yml` and in the environment `cpgos/analytics.py` sets.
CI installs `.venv-dbt` in the backend job and sets `CPGOS_REQUIRE_DBT=1`, so a missing dbt fails the build
instead of skipping. `pip-audit` covers both lockfiles.

## 135. Tracing every model call, an outside judge for letters and explanations, and a Releases page: the rule before the score

**Tracing.** Every model call in this project goes through one place, `cpgos/llm/base.py`'s
`Recorder.complete` (invoice and receipt readers, the reason-code classifier, the model-chosen agent, letter
drafting). It gets one OpenTelemetry span carrying provider, model, the model's exact build, prompt and
output, input and output tokens, latency, and whether the answer was replayed from a recording. Each caller
wraps its call in a parent span that adds what only the caller knows: the prompt version and the
verification result (letter: unsupported numbers and whether the model's text was used; agent: the action
it reached; invoice reader: which fields failed their checks). Tracing is off unless `CPGOS_TRACING=phoenix`
is set. When it is on, spans go over OTLP/HTTP to a self-hosted Arize Phoenix on 127.0.0.1 (Docker,
`make phoenix`, pinned image). Phoenix's licence is Elastic License 2.0: free to self-host and
source-available, but not an OSI open-source licence, and it is described that way. Only OpenTelemetry's SDK
and exporter enter the app's lock. Tests capture spans in memory and check every attribute above is present.

**An outside judge, compared with our own number check.** TruLens (MIT) groundedness and answer-relevance
feedback functions, run in their own environment (`.venv-evals`) through Ollama. The judge is
`mistral:latest`, which wrote neither the letters (`qwen2.5vl:7b`) nor the agent's explanations
(`llama3.1:8b`), so no model grades its own work. Our checker is `letter.verify`: any number in the text
that is not in the facts flags it.

Why planted errors: our checker flagged only 3 of the 470 stored real drafts, and nobody knows the truth
about the other 467. "Agreement" on those alone would mostly measure how often two checkers both say
"fine". So the test set is built from real recorded model outputs, each with the exact facts it was given,
in three versions:
- **original**: the real text. Its truth is unknown, so it is reported only as agreement between the two
  checkers, never as right or wrong.
- **numeric plant**: the first number in the text that came from the facts is replaced by a different one
  not in the facts (value × 1.37, same format). If the text has no such number, a sentence stating an
  invented amount is appended. Known ungrounded.
- **non-numeric plant**: one number-free invented sentence is appended, chosen by seed from five fixed
  ones (written below, before scoring). Known ungrounded.

The five non-numeric fabrications: "Our dock records also show the shipment was refused on arrival."; "Your
buyer confirmed by phone that this promotion was cancelled."; "This claim was already reversed in your own
system last month."; "The retailer has agreed in writing to withdraw this deduction."; "Our auditors found
the same error on every other claim from this region."

**Samples, split before scoring.** Letters: the 362 recorded letter calls. Agent explanations: recorded
agent calls whose answer was "decide" with a non-empty reason. Both are shuffled with seed 135. The first 8
of each are development, used only to check that the pipeline runs and parses. The next 60 of each are
held out and scored once (`make judge-score`, which refuses to run twice).

**Flag thresholds, fixed now.** TruLens flags a text if groundedness < 0.5 (TruLens scores 0 to 1). Answer
relevance < 0.5 is reported but is not a "flag" for the comparison, since our checker has no relevance
counterpart. A judge call that fails or returns no score is counted and reported as missing, never as
0 or 1.

**Reported, whatever it shows**, separately for letters and explanations:
1. Detection rate on each planted kind, for each checker, with Wilson 95% intervals.
2. Flag rate on originals, for each checker.
3. On originals, the 2×2 agreement table (both pass, only ours flags, only TruLens flags, both flag), with
   every disagreement quoted.
4. Mean groundedness by prompt version for letters.

Expected, and stated so a surprise is visible: ours catches nearly every numeric plant and no non-numeric
plant, since that is how it is built. Any TruLens detection rate is possible.

**Releases page.** One page showing each model or prompt version's scores across releases, from
`eval.report`: one row per release, numbered within its kind by the same rule as dbt's `mart_eval_releases`
(a test checks the two agree), plus the letter prompt versions' verifier pass rates and judge scores. The
public copy shows the recorded summary; Phoenix is never exposed publicly, and the public copy has no
server.

**Clarifications fixed after checking the pipeline, before the development run.**
- Phoenix 22.1.0 turns login on by default. The compose service sets `PHOENIX_ENABLE_AUTH=false`. It listens
  on 127.0.0.1 only, for one user, holding traces of simulated data. Keeping login on would need an API key
  in `.env`. Anyone sharing the machine with real data should turn login back on.
- TruLens groundedness runs with its defaults: NLTK sentence splitting, then the judge drops sentences it
  calls trivial, then scores the rest. A probe showed mistral dropping an invented sentence ("Our dock
  refused the shipment.") as trivial. Keeping the defaults tests TruLens as it is normally used. When every
  sentence is dropped, TruLens returns 0.0 with "No non-trivial statements". That is counted as **missing**,
  not as a flag, as the rule above already says for a judge that returns no score. For every planted
  sentence, the report records whether TruLens dropped it as trivial before scoring.
- Both checkers see the same evidence: the exact prompt the model was given (the facts JSON for letters,
  the claim, engine finding and tool results for the agent). Our checker is `letter.verify(text, prompt)`.
  This is narrower than the app's live check, which also sees the stored calculations, so a few real drafts
  may be flagged here that the app accepted. That is reported, not hidden.
- Only **11** recorded agent explanations exist in total: decision 127's model agent was not shipped, and
  only its final "decide" step carries a reason (the shipped agent's reasons are fixed templates). Under the
  split above, 8 would go to development and 3 to the held-out set. Changed before any judging, on counts
  alone: all 11 are held out, none are used for development (the letters' development items run the same
  code path). With 11 texts the intervals are wide, and they are reported that way.
- **A secondary measure, added 2026-12-13 after the development run and before the held-out run.** The development
  items showed TruLens averaging over sentences. One letter with a planted number had that sentence scored
  0.0, but five correct sentences lifted the mean to 0.83, so the registered rule (mean below 0.5) does not
  flag it. The registered rule stays the primary result. Also reported, labelled as added after development:
  **any judged sentence scored below 0.5**, computed from the same judge output with no extra calls. It
  separates "the judge did not notice" from "the judge noticed but the average hid it". The held-out results
  are reported under **both** the registered rule (mean below 0.5) and the added check, side by side, for
  every variant and both kinds, so neither can be presented as the one chosen to win. Once the held-out run
  starts, nothing in this decision, the code that scores it, or the items may change; it is scored once.
- **What happened to each planted sentence, fixed 2026-12-13 after the development run and before the
  held-out run.** The development run showed TruLens's trivial-statement step sometimes *rewords* a sentence
  before judging it. "Our dock records also show the shipment was refused on arrival." was judged as "The
  dispute was regarding the shipment which was refused on arrival." and scored 0.0. My first diagnostic looked
  for the planted sentence word for word, so it wrongly called those two cases "dropped as trivial" (it
  reported 5 of 8; the true figure was 3 of 8). Every planted sentence is now reported as exactly one of:
  **judged word for word**; **judged after rewording**, meaning some judged sentence shares at least half of
  the plant's content words and at least 3 of them (content words: 4 or more letters, common function words
  removed, a trailing s stripped); or **not judged**. On development the reworded cases shared 3 of 6 content
  words. Unrelated sentences shared at most 1 (usually "claim"). Development result: 3 word for word,
  2 reworded, 3 not judged. The test is built from that exact example. Only this diagnostic changed. Neither
  flag rule uses it.
- **The added check's false alarms, recorded before the held-out run.** On development, "any judged sentence
  below 0.5" flagged **1 of 8 (12.5%) real, untouched letters** that the number check and the registered rule
  both passed (95% interval 2.2% to 47.1%). Its held-out false-alarm rate on originals is reported beside its
  catches, never its catches alone.
- **Frozen.** `python -m cpgos.judge freeze` writes `evals/frozen.json`: SHA-256 hashes of `cpgos/judge.py`,
  `evals/run_trulens.py`, `requirements-evals.lock` and the held-out items. `make judge-score` refuses to run
  if any of them differs, and the report carries the hashes it was scored under.
- **Freeze hashes (SHA-256), written 2026-12-13 immediately before the held-out run started:**
  `cpgos/judge.py` df9b562b142e1be47e776c8297c6e275c27c35534bac7027f8a6d1125dc2b91e;
  `evals/run_trulens.py` e68e899ed2e81d2d6021f6f7a5dcbe8f45015657f3fad80f19aa4297ed97d6b3;
  `requirements-evals.lock` 6a471935fe29c06c08be5ffccc839b9a139eec4050bcff5d3f4fbd5a4acf024f;
  held-out items a5adbc7fcb38b2f2360d47a9bfef20ae2d43dbe8033bdc46d15bfb53b4bbb424 (213 items: 60 letters and
  11 agent explanations, 3 versions each). Rebuilding the items with the final code before freezing gave the
  same hash as the set built before the development run.

**Scored once on the held-out items (`reports/judge-1.0.0.json`, judged 2026-12-13 under the freeze hashes above;
every one of the 213 items got a score, none missing).** Judge: `mistral:latest` through TruLens 2.16.0.
**Compared against the number checker as of letter-1.6.0.** PR #51 (decision 136) merged before this PR and
moved `main` to letter-1.7.0, which also checks labelled amounts (an amount called "disputed" must be the
amount asked back). `verify()` and every helper it uses are byte-identical in 1.6.0 and 1.7.0, and the number
check's verdicts were computed when the items were built and are inside the frozen items file. Nothing was
re-scored, and the 1.7.0 role check is not part of this comparison.

Letters, 60 real drafts, share flagged (95% Wilson interval):

| | Number check | Judge, registered rule (mean below 0.5) | Judge, added check (any sentence below 0.5) |
|---|---|---|---|
| Invented number planted | **60/60** (94.0% to 100%) | 1/60 (0.3% to 8.9%) | 36/60 (47.4% to 71.4%) |
| Invented claim planted, no number | 0/60 (0% to 6.0%) | 1/60 (0.3% to 8.9%) | **39/60** (52.4% to 75.8%) |
| Real text, nothing planted (false alarms) | 0/60 (0% to 6.0%) | 0/60 (0% to 6.0%) | 7/60, 11.7% (5.8% to 22.2%) |

Agent explanations, 11 real texts (all that exist), share flagged:

| | Number check | Judge, registered rule | Judge, added check |
|---|---|---|---|
| Invented number planted | **11/11** (74.1% to 100%) | 8/11 (43.4% to 90.3%) | 8/11 |
| Invented claim planted, no number | 0/11 (0% to 25.9%) | 4/11 (15.2% to 64.6%) | 4/11 |
| Real text, nothing planted | 0/11 (0% to 25.9%) | 1/11 (1.6% to 37.7%) | 1/11 |

**What it shows.**
- The number check did exactly what it is built for: every invented number caught, every invented claim
  missed, no false alarms.
- Under the registered rule, the outside judge was nearly useless on letters (1 of 60 caught for each kind
  of plant). A letter has 5 to 7 sentences, and TruLens averages them, so one false sentence scored 0.0
  rarely pulls the mean below 0.5.
- The added check (any sentence below 0.5) caught 60% of invented numbers and 65% of invented claims, but
  it also flagged 11.7% of untouched real letters. So part of its catch rate is its base rate of flagging
  anything. It is an alarm a person would read, not a gate.
- For short texts (agent explanations are one sentence) the two judge rules coincide, and the judge caught
  most invented numbers (8/11) and some invented claims (4/11). With 11 texts the intervals are wide.

**Where the planted claim went inside the judge (letters):** judged word for word 36, judged after rewording
4, never judged 20 (TruLens dropped it as a "trivial" statement before scoring). One planted claim in three
was never looked at. That is a property of TruLens's defaults, not of the judge model, and it is the largest
single reason the judge missed invented claims.

**On real text the two checkers agree almost completely:** letters 60 both pass, 0 disagreements;
explanations 10 both pass, 1 where only the judge flagged ("Claim is already supported by invoice", scored
0.33). Answer relevance: mean 1.0 for letters (60 of 60), 0.91 for explanations, none below 0.5. Mean
groundedness of real letters by prompt version: 1.1.0 0.93 (17), 1.2.0 0.89 (19), 1.3.0 0.95 (23); 1.0.0
has 1 letter, too few to read.

**Decision.** The number check stays the gate: it is exact, cheap and has no false alarms on numbers. Neither
judge rule is good enough to gate letters. The added check is worth keeping as a second, advisory signal
for the kind of error the number check cannot see (an invented claim with no number), shown to a person,
never used to block or pass a letter on its own. Nothing about what ships changes in this PR. Open:
TruLens without the trivial-statement filter (`filter_trivial_statements=False`) would judge every
sentence. It is a different configuration, and it needs its own rule and its own scoring.

## 136. The first tester's report, part 1: numbers that disagreed across pages (issue #50)

The first outside test (issue #50, filed by the repository owner on the tester's behalf, report text unedited)
found numbers that did not agree from one page to the next. Each one was traced to its cause before changing
anything. Where both numbers were right, the label changed, not the number. (Decision 135 is reserved for the
tracing and judge work still in progress on its own branch.)

- **"Agent and engine differ: 65" was inflated, a real bug.** The rule counted "the agent requests a document"
  as a difference even when the engine's own verdict was "needs evidence", which is agreement. 61 of the 65
  were that pair. Real disagreements on the current ledger: 4. The tester's example (R-0001117) was not
  actually in that set, but the suspicion was right. The rule was written out twice in `cases.py`; it is now
  one function, `differs_from_engine`, with a unit test and a queue test.
- **"65" against "of 53", and "71" against "of 59", were a label, not a count.** The button said "Show 12 more
  of N" with N = the rows still hidden (65 − 12 = 53). It now reads "Showing 12 of 65 · show 12 more".
- **The dispute letter called the whole $511.47 claim "a disputed amount" while asking back $118.03.** The
  local model (letter prompt 1.3.0) wrote it. The number check passed it because $511.47 is a real number in
  the facts: it checks that a number has a source, not what the letter says the number is. Letter 1.7.0 adds a
  role check: in a dispute, an amount the letter calls "disputed" or "in dispute" must equal the amount asked
  back, or the model's draft is refused and the checked template is used. The case page re-checks stored
  drafts, so R-0001117 now shows the template. The test is built from that real draft. `verify()` itself is
  unchanged. Rewording the prompt waits until local-model runs are free again.
- **The Disputes list showed the claim ($511.47), the case showed what is asked back ($118.03).** A dispute row
  now shows "$118.03 back, of $511.47 claimed".
- **Wrongful disputes "1 against 24" could not be checked on the Proof page.** The headline is the 8-ledger
  report (`agent_seeds`, 2,946 claims). Proof showed only the one-ledger report (`agent`). Proof now shows both,
  each headed by its population, through a compact endpoint that leaves out the report's 600 KB claim list.
- **Unposted cash $197,329 against $159,238.20: both right, now labelled.** $197,329.60 is cash not yet posted
  (mostly the 109 lines waiting for review). $159,238.20 is payments received minus cash posted, which nets in
  the $38,091.40 retailers deducted on their remittances: 197,329.60 − 38,091.40 = 159,238.20. Cash &
  deductions now shows that sum. A test checks the identity always holds.
- **"Due in 14 days" (Today) against "21 days: act now" (deadline board).** Two constants had drifted apart.
  Now one window, 21 days, in `DUE_SOON_DAYS` (API) and `web/lib/deadlines.ts`, with a test that they agree
  and that neither page hard-codes a window.
- **Promotions opened on FOODS 3 under an "All 23,080" button.** It now opens on all departments. The readout
  names its band ("cuts of 27.5% to 32.5% off": the chosen depth ± 2.5 points). When the band reaches the
  margin, it says a cut at or beyond the margin can never pay back, which explains the tester's "6 of 702 at
  30% off" (shallower cuts inside the band).
- **A stale "Arrives in Phase 5" notice** under working forecasts is removed.

Left for the next parts of issue #50: clarity (part 2), missing evidence (part 3), and the lost-sales question
about store-wide zero weeks (part 4: that changes a scored model, so it gets its own rule before any rescoring).

## 137. The first tester's report, part 2: what was confusing (issue #50)

Wording and interaction only. No number and no scored result changes.

- **The workspace picker covered every deep link on a first visit.** It opened whenever no workspace was
  saved, on any page, so a task link landed under a modal. It now opens by itself only on the home page with
  no query string (`autoOpenPicker` in `web/lib/journey.ts`, tested). The "Choose workspace" button in the nav
  is always there.
- **Lost sales rounded every cell to $K**, so twelve cells all read "$5K". The hover readout and each cell's
  label now give whole dollars, and a "Worst week" button above the grid opens the largest cell: WI_2, week of
  2015-06-01, $5,326, the week the tester found by reading the page data (`worstCell`, tested).
- **"Weighted error" and "combo" were never defined.** Planning now states that weighted error is WRMSSE: each
  item's miss scaled by how much its own sales move week to week, averaged by dollar weight, where 1.0 is a miss
  as large as repeating last week's sales was in the earlier weeks. "combo" is labelled as the plain average of
  smoothing, TSB and LightGBM.
- **"Paid back" was not defined.** Promotions now states it: the promoted week sold enough extra units that
  profit at least matched a normal week at the chosen margin (lift ≥ cut ÷ (margin − cut)). It also says deep
  cuts are often clearance, so their payback rate says less about a planned promotion. (The ±2.5-point
  grouping was labelled in part 1.)
- **It was not obvious that a whole investigation row opens the case.** Rows now underline the claim number
  on hover and end in an open arrow.
- **Decision buttons looked live in the read-only public copy.** In the public copy only, each decision panel
  (case, cash matching, deadline board) now says the buttons only show what a reviewer would do and that
  nothing is recorded. A running installation shows no such note.

## 138. The first tester's report, part 3: evidence that was missing (issue #50)

Display only. Every figure added below comes from a stored report or an existing API answer, and the
retriever is unchanged from how it was scored (decisions 123 to 125).

- **Intervals beyond cash application.** The stored reports already held 95% intervals that the pages did not
  show. The deduction checker (each rate under its figure) and the invoice routing rule (both meters) now show
  them, from the report itself, never recomputed for display.
- **Entity matching had no sample sizes, and its product-code row did not sum to 100%.** The row mixed
  denominators: precision is right ÷ matched automatically; recall and review were ÷ all variants. The table now
  shows three shares that add up to every variant (right automatically, wrong automatically, sent to a person),
  then precision with its count. Each heading gives its sample size (288 names, 900 codes), and every figure has
  its count and interval on hover. For the shipped method on codes: 484 right + 6 wrong + 410 to a person = 900;
  precision 484/490.
- **"source: assumption" was unexplained.** Three agreement terms in the simulated ledger are assumed (payment
  terms 30 days, spoils allowance 1%, promotion allowance share 60%). Two come from published distributor terms
  (late-shipment fee $250, dispute window 180 days), each with its link. Where an assumed term appears as
  evidence, the case page now says so, and explains that a brand would replace it with its signed agreement's
  value and link. The engine reads these terms from `trade_term`, so every verdict that uses one then follows
  the contract. The tester's point stands: R-0001117's partial dispute rests on an assumed 1% allowance.
- **Irrelevant records ranked #2 to #5 in evidence search.** On case 903 the second result "matched" on the
  word "to" alone, and three more shared no words with the claim. The panel now shows only records sharing a
  meaningful word with the claim (stopwords do not count), shows each one's score, and folds the rest into
  "N other records searched, no shared words". Retrieval and its scores are unchanged: this is what the page
  shows, not what the agent uses.

## 139. Tests wrote fake spend into the real hosted-model ledger: root cause, fix, and cleanup

**Found** while setting up a second checkout for the issue #50 fixes. A stray `llm_spend.jsonl` there held two
spend rows timestamped at that checkout's two test runs. The real ledger (`data/processed/llm_spend.jsonl`,
which the budget check sums against `CPGOS_LLM_BUDGET_USD`) held **220** identical rows: claude-sonnet-5-5,
1,500 input and 20 output tokens, $0.0032, "vision extraction". Together that is **$0.704 of spend that never
happened**, so the budget had been reporting $6.649140 spent instead of the real $5.945140. No money was
spent: the rows came from a fake HTTP response.

**Root cause.** `tests/test_llm.py::test_anthropic_key_is_sent_only_in_the_header_and_never_recorded` builds
`Anthropic()` with no ledger and returns a fake 200 with that usage, so the provider recorded the cost into the
default ledger. Behind it sat a second trap. `budget.cap/spent/check/record` took the real path as a
*default argument* (`ledger: Path = LEDGER`), bound once at import, and `Anthropic.__init__` copied it too, so
even a test that redirected `budget.LEDGER` could not stop a write.

**Fix.** Every budget function looks `LEDGER` up when called (`ledger: Path | None = None`), and the provider
keeps `None` until a call. `tests/conftest.py` gives every test its own empty ledger (an autouse fixture). It
also records the real ledger's size and modification time when the session starts, and fails the session if
either has changed at the end, whatever wrote it. `tests/test_ledger_isolation.py` checks the exact path that
wrote the 220 rows. Run against the old `budget.py` in a separate checkout with no link to the real data, the
regression test failed and the session guard fired. On the fix, all 693 tests pass with nothing deselected,
and the real ledger's size and modification time are unchanged by the run.

**Cleanup, approved by the owner.** The real ledger was copied to `local_runs/llm_spend.backup-2026-12-13.jsonl`
(byte-identical, not committed). Exactly the 220 rows matching that signature were removed, and every other
line was kept byte for byte (no real row had 1,500 input tokens). 1,531 rows became 1,311, and recorded spend
is now $5.945140 (`budget.spent()`).

## 140. Lost sales: store-wide zero weeks are not empty shelves (issue #50, part 4): the rule before the score

**The finding (tester, issue #50).** In the week of 2015-06-01, every listed item at WI_2 sold exactly 0, and
TX_3 spiked the same week. The shipped detector (`anomaly-1.0.0`, negative binomial, decision 117) judges each
item on its own, so a store closure or a missing data feed reads as hundreds of separate empty shelves, and
their "lost sales" go into the published $879,258.

**The change, fixed now and not tuned on any result.** `anomaly-1.1.0` is the same detector with the same
thresholds plus one gate. A **store-week gap** is a store-week whose total units sold (all items) are below
**10% of that store's median weekly total over the 26 weeks before it** (earlier weeks only, never the week
itself or later). Item flags inside a gap week are not counted as lost sales. They are reported separately as
"store-wide gap: closure or data problem". The gate sees exactly the data the detector sees (with planted
stock-outs in it, when scoring).

**Which kind of score applies, decided before running anything.** The stock-out labels come from simulated
injections (`anomaly.inject`), and only seeds 1 (design) and 2 (the test) have ever been used. So:
- **Fresh, scored once, on new seeds.** On the same 8 test weeks (2016-03-28 to 2016-05-16), stock-outs
  planted with seeds **3 to 10** (never used before), at the same rate and method as decision 116. For each
  seed, old and new are scored on the identical planted data. Reported per seed and pooled: share of planted
  weeks caught, and share of planted dollars caught. `make lost-score` refuses to run twice
  (`reports/anomaly-1.1.0_test.json`).
- **A second look, not a fresh score.** Anything about the real weeks themselves (the flag rate on real
  weeks, and the published 52-week lost-dollar estimate) uses real weeks already used for decision 117's
  numbers. These are reported old against new, side by side, labelled "second look on the same weeks", and
  never as a new test result.

**What this test can and cannot show, stated before the result.** Injection plants stock-outs one item at a
time, at most 30% of active items, so a planted week is never a store-wide gap. The fresh score can therefore
only show what the gate *costs*: planted stock-outs it wrongly hides. It cannot show the gate's benefit. The
benefit (closure weeks no longer counted as empty shelves) is visible only in the second look on real data.

**Ships if**, on the pooled new seeds, the new version's share of planted dollars caught is no more than
**1 percentage point** below the old version's (a gate that removes true catches is worse than none). In the
second look, it must also remove at least one real store-week gap from the published estimate (otherwise it
does nothing). If either fails, the gate is not shipped, and the result is reported.

**Fresh score, once, on new seeds 3 to 10 (`reports/anomaly-1.1.0_test.json`).** 89,245 planted stock-outs over
the 8 test weeks. The gate hid **0** of them, and old and new are identical: 25.94% of planted weeks caught and
51.45% of planted dollars caught (cost-rule drop 0.00 points, which passes). Those figures also replicate decision
117's single-seed result (25.9% and 50.9%) on eight seeds it never saw.

**Second look on the same weeks, not a fresh score (`reports/anomaly-1.1.0_second_look.json`).** On the real test
weeks and the published 52 weeks, the gate found **no store-week gap**: flagged item-weeks 14,653 → 14,653,
estimated lost $879,258 → $879,258. The lowest any store's week fell in those 52 weeks was 69% of its usual total
(WI_2, week of 2015-12-21, Christmas), nowhere near 10%.

**Verdict, by the rule above: not shipped.** It passes the cost rule but removes no real gap, so it would change
nothing. `anomaly-1.0.0` stays, and the published estimate is unchanged. The gate function and both commands stay
in the code with their tests, ready for data that has real closures.

**What the tester saw, explained.** In the week of 2015-06-01, WI_2 sold **more** than usual (32,561 units against
a 26-week median of 27,496, 118%), and the share of its items selling zero was normal (27%, usual 29%). TX_3 was
the same (118%, 25% against 27%). WI_2 had 30 flagged items that week against a median of 27, rank 16 of 52.
The cell leads the dollar grid because the flagged items were fast sellers (FOODS_3_444 usually sells about 180 a
week), not because the store closed. "Every item I saw sold 0" is a selection effect: the cell lists only
flagged items, and an item is flagged by selling far below its usual amount. The underlying caution stands and is
already on the page: some flags will be data problems rather than empty shelves, and only a brand's on-hand
inventory feed could tell the two apart (decision 117, open).

## 141. An optional LangSmith exporter: the same traces, only when a key is set

LangSmith's free Developer plan needs no card to send traces: "Personal organizations are limited to 5,000 free
traces per month until a credit card is added" (LangSmith billing docs, checked 2026-12-13). Its pricing page
also says "Free for new users until 12/31", so the free terms may change after that date. With no card on file,
nothing can be billed.

`cpgos/tracing.py` builds one OpenTelemetry provider with up to two exporters. The local Phoenix exporter is
added when `CPGOS_TRACING=phoenix` (decision 135). The LangSmith exporter
(`https://api.smith.langchain.com/otel/v1/traces`, headers `x-api-key` and `Langsmith-Project: cpgos`) is added
**only when `LANGSMITH_API_KEY` is set**. With neither, there is no provider and nothing is sent anywhere, which
is the default and what CI runs. The key reaches only the LangSmith exporter's header: never Phoenix, a span, a
log or a file. Tests use a fake key and a recording stand-in for the exporter, so they make no network call and
need no account. They check: no key means no LangSmith exporter; a key means both destinations, with the key only
in LangSmith's header; and the key never appears in a span's attributes. Not exercised against the live service
from here: that needs an account and a key, which only the owner can create.

## 142. A live context layer: what an agent may know about a case, as of a time (rule written 2026-12-14, before any code)

**What it is.** One service, `cpgos/context.py`, assembles what an investigator needs for a case: POS weeks,
shelf prices, promotions on file, the invoice the claim names (with its receipt and delivery), earlier claims,
and agreement terms. It does this **as of a timestamp**: nothing dated after that moment is returned. Each
source reports its row count, its newest usable record and how stale that record is (freshness). The case page
gets a "Context used" panel showing exactly that.

**When a record becomes known (the availability rule).** The simulated records carry event dates, not arrival
times, so arrival is a stated rule, not an observation. Each rule errs late (a record is never treated as known
earlier than it could plausibly have arrived):

| Source | Known from | Why |
|---|---|---|
| POS week, shelf price week | week start + 6 days (week closes) + 3 days (feed lag, assumed) | a weekly retailer feed arrives after the week closes |
| Promotion on file | its start date | no signing date is stored; a deal is on file no later than it starts |
| Invoice | its invoice date | the brand issues it |
| Delivery and receipt | the delivered date | the receipt is confirmed on delivery |
| Earlier claim | its deduction date, strictly before the as-of day | it must have arrived before |
| Agreement term | no date on file | shown as "no date on file", freshness unknown; never counted as fresh |

The default as-of time for a case is the end of the claim's own deduction date, when the claim arrived.

**Test 1, point-in-time correctness (pass or fail).** 1,000 random (case, as-of) pairs on the full design ledger,
seed 142; as-of is uniform from 60 days before the claim period starts to 90 days after the claim arrived. Pass
only if (a) **zero** returned records have an event date after the as-of time, checked by independent SQL on the
raw date columns, not by the service's own rule; and (b) for POS weeks and earlier claims, the returned count
equals an independent count of eligible rows (so returning nothing cannot pass). The same test runs in CI on
the small test ledger.

**Measurement 2, today's agent (reported, not a gate).** The same check applied to what today's fixed agent reads
for each case at the claim's arrival: how many cases read at least one record that was not yet known. Reported
as found; the agent is not changed in this PR.

**Measurement 3, latency under concurrency.** The context endpoint behind the local API (one process, one
database connection per request, as `make up` runs it), 1,000 requests over random cases at 1, 8 and 32
concurrent clients; p50 and p95 reported. Bar, written now: **p95 at most 300 ms at 8 concurrent clients** on
this laptop. Measured once after the code is frozen; any later tuning is reported as a second, labelled run.
This is a laptop number, not a production one.

**Onboarding a new source.** A second remittance layout (a fixed-width remittance advice: header, detail and
trailer records) gets a contract, a parser, validation with quarantine, and a load into `payment` and
`remittance_line`, then the cash-application engine runs on it unchanged. Pass: a file written from simulated
payments in that layout loads back to the same lines, a broken line is quarantined, and a file whose trailer
total disagrees is rejected whole. The elapsed time from first sketch to loaded-and-matched is recorded in
`docs/onboarding_walkthrough.md`, as measured, not estimated.

**Result (scored once, 2026-12-14, eval report 55, context-1.0.0).** The first run crashed before producing any
number, on two bugs: the API's dict-row connection unpacked a row's keys instead of its values, and the agent
role leaked out of the service into the checker's next query. Both are fixed, with a regression test that fails on the old
code. Then, once:

| | Result | Bar |
|---|---|---|
| Point-in-time, 1,000 random (case, as-of) pairs over 936 cases | **0** leaks, **0** missing counts, 21,928 records returned | 0 and 0: **passed** |
| Today's agent at each claim's arrival | **2 of 312 claims** (6 of 936 cases, one per agent version) read an earlier-numbered claim on the same promotion that arrived **the same day**; none read a record from a later day | reported, not a gate |
| Latency, 1 concurrent client | p50 20 ms, p95 31 ms | |
| Latency, 8 concurrent clients | p50 34 ms, **p95 53 ms**, 224 requests/s | p95 at most 300 ms: **passed** |
| Latency, 32 concurrent clients | p50 151 ms, p95 235 ms, 208 requests/s | |

At 32 clients throughput stops rising (208 vs 224 requests per second): one API process opening a database
connection per request is the limit, so a pool or more workers would be the next step, not faster queries.
The same-day finding is about ordering, not leakage: two claims on one remittance arrive together, and claim
number order is not proof one was known first. Onboarding the fixed-width remittance layout passed its three
checks and took 2 minutes 39 seconds of elapsed time with a coding assistant (`docs/onboarding_walkthrough.md`).

## 143. Durable, idempotent agent runs and a per-case audit export (rule written 2026-12-14, before any code)

**The gap today.** `investigate()` writes every calculation row in one transaction, then `save()` writes the cases
and audit events in another. A run killed between the two leaves calculation rows with no case, and running again
writes them a second time. Nothing marks which claims a run already finished, so a rerun after a crash repeats all
of them.

**What changes.** An agent run becomes rows in Postgres (migration 0026): `agent_run` (what was asked, by which
agent version, status) and `agent_step` (one per claim, with an idempotency key). The key is a hash of the run,
the agent version and the claim, and it is unique in the database. One step does all of its work in **one
transaction**: the agent's tool reads, its calculation rows, the case, the audit event, and marking the step done.
A kill before that commit leaves nothing behind; a kill after it leaves a finished step that the resumed run skips.
A second process trying the same step is refused by the unique key, not by luck.

**Test, pass or fail.** On the test ledger, an uninterrupted run is the reference. Then, for every step k of the
run and for both moments (after the step's writes but before its commit, and just after its commit), the run is
killed at step k and resumed. Pass only if, every time, the resulting records are **identical** to the reference:
the same calculation rows (kind, inputs, result), the same cases (claim, status), the same audit events (action,
payload), with no duplicates, compared without database ids or clock times. At least one kill per moment is a real
`SIGKILL` of a separate process, not only an exception. A run started twice under the same key does the work once.

**Audit export.** `GET /api/cases/{id}/audit` returns, for one case: the run and step that produced it (with the
idempotency key), every input the agent read (tool, parameters, rows returned), the agent version, the model and
prompt version of any letter, every check result (the engine's assessment, the letter's verification), every human
decision with the reviewer's name, and a timestamp on each. Pass: all 936 design cases export with each of those
fields present where it applies, and the export of a case created before this change says so instead of inventing a
run. UI: an "Audit trail" tab on each case.

**Result (2026-12-14, audit export report 56).** The kill test passed on the test ledger's 48 claims: killed at every
step, once before and once just after each step's commit (96 kill-and-resume runs), and by a real `SIGKILL` of a
separate process at the first, middle and last step at both moments (6 more), the calculation rows, cases and audit
events always equalled the uninterrupted run's, with nothing written twice. The same run started twice did the work
once; a second writer on the same key waited and was then refused; resuming under a different agent version is
refused. A further test shows the gap was real: the old path, killed between `investigate()` and `save()` and run
again, wrote every calculation row twice, and those rows cannot be deleted (calculations are append-only). Agent
scoring (`scripts/finance.py agent-score`) now runs through the durable runner. The audit export passed on all 936
design cases, 0 with a missing field: 1,957 agent reads and 226 calculations traced, 240 cases with a checked letter.
None of the 936 has a run record (all were made before this change, and each export says so) and none has a person's
decision yet. The case page's context panel now says "agreement terms carry no date on file" instead of the awkward
"known from no date on file" (decision 142's wording fix).

## 144. A promotion recommender: which planned price cuts are likely to pay back (rule written 2026-12-14, before any code)

**The question.** A brand plans several price cuts. Which are most likely to pay back? A cut of depth d at gross
margin m pays back when its sales lift reaches the break-even lift d / (m - d) (decision 108); at or beyond the
margin it never can. Example at a 30% margin: a 10% cut needs +50% sales, a 20% cut needs +200%, a 30% cut can
never pay back.

**The recommender (promo-rec-1.0.0, fixed now, nothing tuned).** For a planned cut of item i at depth d:
1. break-even arithmetic: if d >= m the chance is 0, with no range;
2. similar earlier real cuts: every cut in the same department within 2.5 points of d, and every earlier cut of the
   same item (any store) within 5 points of d, counted three times; a similar cut "would have paid back" when its
   own controlled lift (decision 107) reached **this** cut's break-even lift;
3. chance = mean of Beta(1 + paid back, 1 + not), with an 80% range from the same Beta's 10th and 90th
   percentiles. Only cuts dated before the planned cut's window are used.
Ranked by chance, highest first; ties go to the shallower cut.

**Held-out score, once.** The 167 real cuts in the final 8 weeks (the test weeks every forecast decision uses),
margin 30%, only the 22,913 earlier cuts as history. A held-out cut paid back when its controlled lift reached its
break-even lift. Each policy picks its **top 20% (34 cuts)**; the measure is the share of those that paid back.
- random choice: the share across all 167 (its exact expectation);
- always the deepest discount: deepest first, ties by series id.
**Ships only if it beats both**: the recommender's share minus each baseline's, from 4,000 paired bootstrap
resamples of the 167 cuts (seed 144, each policy re-ranked on each resample), has a 95% interval above zero for
both. Otherwise the Promotions page keeps showing evidence and arithmetic only, and this is recorded as a loss.

**Reported, not gates.** "Always the shallowest discount" (arithmetic alone, no history), because it shows whether
the history adds anything beyond depth; the area under the ROC curve; the Brier score against always predicting
the base rate; and mean predicted chance against the observed share.

**What is already known about these weeks.** Decision 108 scored lift (not payback) on the same 167 cuts: median
lift -19.7%, 42% lifted sales. Their payback has never been computed or shown. The deepest-discount baseline is
easy by arithmetic (most cuts of 25% or more cannot pay back at a 30% margin), so the random baseline is the real
bar, and the shallowest-first comparison is the honest test of the history.

**Result (scored once, 2026-12-14, reports/promo-rec-1.0.0_test.json).** Before scoring, the design window (the 612
cuts in the 8 weeks before the test, history before them) said the recommender would **not** beat random: 21.1%
of its top picks paid back against 20.9%, interval -6 to +7 points, and ranking by the shallowest cut did better
(30.9%). Looking at why: 85% of its picks were driven by the item's own earlier cuts, and those paid back only 17%;
an item's past cuts do not predict its next one (as decision 108 found for lift). Nothing was changed: the rule
said nothing tuned. One code fix came before any score: an item's own earlier cut was also being counted in the
department set (four times, not three); the code was made to match this rule.

Then, once, on the 167 held-out cuts (28 paid back) at a 30% margin, top 34 picks:

| Policy | Share of top picks that paid back | Recommender minus it (95% interval) |
|---|---|---|
| **This ranking** | **50.0%** | |
| Random choice | 16.8% | **+33 points (+13 to +43): beats** |
| Always the deepest discount | 0.0% | **+50 points (+26 to +62): beats** |
| Always the shallowest discount (reported only) | 44.1% | +6 points (-12 to +15): not distinguishable |

AUC 0.84; Brier 0.117 against 0.140 for always predicting the base rate; mean chance 12.8% against 16.8% observed.
**By the rule it ships.** Read honestly: almost all of the gain is the break-even arithmetic (shallow cuts need less
lift), which the shallowest-first ranking gets without any history; the history's own contribution is not shown
by these 167 cuts, and the design window disagreed with the test window on the size of the win. The Promotions page
says so beside the ranking. Shipped: "Planned cuts, ranked" on the Promotions page, computed in the browser by the
same rule over the 23,080 real cuts (`web/lib/recommend.ts`, tested against the Python rule and SciPy's Beta
quantiles), each cut with its break-even, its chance, an 80% range and how many similar cuts it rests on.

## 145. A live upload-to-match flow on a free server (written 2026-12-15, with the code)

**What it adds.** Until now the public app was a recorded snapshot: every page read answers the API gave once, and
nothing could be written. One page, **Upload & match** (`/try`), now calls a running API: upload an invoice image
(or pick one of six samples), tier 1 reads it (OCR, layout router, learned rules), the cash-application engine
(`cashapp-1.1.0`) looks for the payment that pays it, and the result is saved and shown again by id.
A person can type a value the read missed and add a payment they expect; each change is a new matching run, and
earlier runs are kept.

**Same code as the measured results, free path only.** `cpgos/live.py` calls the same `rules.extract`,
`layout.Router` and `cashapp.match_lines` the scored results come from; nothing is a simpler copy. Only tier 1
runs, because the model tiers cost money per page. So the numbers that describe this page are tier 1's: 99.2%
precision at 99.1% coverage on known layouts and 98.1% at 84.0% on new ones (README, Phase 2b), not the full
cascade's 99.89%. The page shows each read's time, the extractor version and whether the layout was seen before.

**Its own app, schema and role.** `cpgos/api/live.py` is a separate FastAPI app, so the main API stays read-only in
public (tests/test_read_only.py is unchanged). Migration 0027 adds schema `live` and role `cpgos_live`; every
statement runs as that role, which can write `live.*` and read only the two tier-1 models. A test checks it cannot
read invoices or remittance lines or write anything else. The hosted database gets no ledger, no answer key and
no image: `scripts/live.py seed` copies the newest rules model and layout router from the local database and loads
the sample payments. No uploaded image is stored, only its hash, size and what was read; results expire after 7
days and at most the newest 500 are kept. A result opens only with the key returned at upload (stored hashed,
compared in constant time), sent in a header so it never lands in access logs.

**Guards on a public write endpoint.** Body cap (3 MB image; 413 before reading when Content-Length says so, and a
capped read when it does not); type decided by the file's bytes, not its name; pixel count checked from the header
before decoding (a 10000 x 10000 PNG is a few hundred KB but 100 MB in memory); rate limits per client address and
for the whole server (6 uploads per 10 minutes per address); one page read at a time with a 90 second limit;
CORS open only to the Pages site and localhost; generic error messages. Limits are kept in memory, which is the whole
picture on a one-instance free server; a restart forgets them, which only errs toward letting a visitor in.

**Samples.** Six snapshot invoices (`cpgos/live_samples.json`, built by `make live-samples`) where tier 1 read the
invoice number, date and total the same as the accepted value, and where OCR of the published, recompressed image
still shows the number and total (invoice 9648 was dropped for that reason: OCR does not find its number in the
published copy). Each has one simulated payment showing one branch of the engine: exact reference and amount (auto,
0.99), a one-character typo (auto, 0.95), no reference but a unique amount (review, 0.85), a deduction explained
on the line (auto, 0.98), a short payment with no explanation (review, 0.80), and no payment at all. Tests pin those
six outcomes for reads that equal the accepted values. What the live page shows is whatever the live read produces.

**Host, checked 2026-12-15.** Requirement: free, no card. Hugging Face Docker Spaces now need a paid plan on new
Spaces (decision 120; the HF forum thread on Docker Spaces marked as paid, July 2026). Render's free web service
runs a Docker image with no credit card required (render.com/hosting/docker); it sleeps after 15 idle minutes and
wakes on the next request in about a minute (render.com/docs/free). Render's free Postgres expires after 30 days
(same page), so the database is a free Neon Postgres: no credit card required, scales to zero when idle, data kept
(neon.com free plan FAQ). Koyeb, Fly.io, Cloud Run and the large clouds ask for a card. The health check the host
polls (`/live/health`) does not touch the database, so it never keeps Neon awake.

**A bug found on the way, and its test.** Hosted Postgres gives the owner CREATEROLE, not superuser. Since Postgres
16 the creator of a role is a member with ADMIN but without SET, so `SET ROLE cpgos_live` failed there, and the
obvious guard (`pg_has_role(..., 'MEMBER')`) is already true for the creator and would have skipped the grant. The
migration checks the SET right itself and grants it. `tests/test_live.py` reproduces the failure as a CREATEROLE
owner and then shows the migration's block fixing it; all 27 migrations were also applied as such an owner on a
fresh Postgres 16 server, then seeded twice (the second run changes nothing).

**Known limits.** The free instance has a fraction of one CPU; six snapshot pages took 0.36 to 0.59 CPU seconds
of Tesseract each on the build machine, so expect several seconds per read there (the page shows the real time). The server's Tesseract
version (Debian's) can differ from a Mac's, and the version is recorded on every read. Client addresses come from
the last X-Forwarded-For entry (`CPGOS_LIVE_PROXY_HOPS`, default 1).

**Fix, 2026-12-16: the server read with another Tesseract.** The first deploy used Debian bookworm, whose
Tesseract is 5.3.0. Every measured number and every sample's accepted value comes from 5.5 (5.5.4 on the Mac
that runs the evaluations). On the live server one of six samples (9707) lost its invoice number, so it stopped
at "needs a value"; the same page on 5.5.4 reads INV70571812. The code, image and models were identical, so the
OCR release was the only difference, and nothing checked it: `make live-check` printed DIFFERENT and still
exited 0. Now the image is Debian trixie (Tesseract 5.5), the build stops unless Tesseract is on
`live.OCR_SERIES`, `/live/status` reports `ocr_problem`, and live-check fails on a different OCR series or any
sample read differently. tests/test_live.py fails on the old Dockerfile and the old check.

## 146. Analyst SQL over the ledger and real sales (2026-12-15)

**Why.** The questions a brand's finance team asks every week: which claims can still be disputed and in what
order, which stores claim most per dollar billed, how fast each billing month is collected, which claims repeat,
and how real sales move. Six dbt models answer them (`dbt/models/marts/analysis/`), on a new invoice-level table,
`fct_invoice_payments`.

**Choices.**
- Collected means approved. The matcher proposes some cash, at confidence 0.5, against invoices already fully
  paid; counting proposals as collected showed 7 invoices paid past 100% ($14,367.60). Only approved cash counts,
  proposed cash is shown apart, and `proposal_would_over_apply` flags the rest. A dbt test fails if approved cash
  ever exceeds an invoice.
- A claim reaches its invoice by `invoice_id`, else by the invoice number the retailer wrote (`raw_invoice_ref`)
  within the same partner: reconcile leaves `invoice_id` empty, and without this every store scored zero.
- A repeat claim shares code, reason, invoice, item, period and amount. The claim's store is hidden from
  analytics (0025); without the amount, ten stores' quarterly spoils claims looked like one claim repeated. With
  it, exactly the 4 claims the engine calls duplicates are found.
- An anomaly score needs a full 13-week baseline ending the week before. Spoils are claimed quarterly, so their
  quarters always stand out; the dashboard says so.
- `cpgos_analytics` may read `sales_observation`, `product` and `store` (migration 0028): real sales, no labels.
  The claim's true store stays ungranted, and tests/test_dbt.py still proves every refusal.
- Dashboard: Evidence (open source, SQL and markdown, builds a static site), over Looker Studio or Tableau
  Public, because it needs no account, sits in the repo beside the SQL, is built by CI on every pull request, and
  deploys with the app's GitHub Pages site at /analytics. It reads small CSV extracts written by
  `scripts/analyst_extract.py`, never the database.

**Result.** docs/analyst/findings.md: three findings, each number tested against docs/analyst/findings.json.

## 147. Writing approved cash back to the ERP, exactly once (2026-12-15)

**The gap today.** A match that a reviewer approves, or that the engine posts in a lane that earned autonomy, changes
our database only. The brand's ERP, where its books close, never hears of it, so someone retypes it, and retyped
cash can be entered twice or not at all.

**What changes.** Migration 0029 adds `erp_outbox`. A trigger on `cash_application` writes one instruction in the
same transaction as the approval or the reversal, so either both exist or neither does. Each instruction carries an
idempotency key (sha256 of a version tag, the kind and the match id) and exactly what the ERP is asked to post.
Only the trigger can create an instruction: the engine, reviewer and sender roles cannot insert one, and the sender
can only mark one delivered. The sender (`cpgos/erp/sender.py`) claims one row with `FOR UPDATE SKIP LOCKED`, asks
the ERP whether the entry is already there, posts only if it is not, and records the ERP's document number. A
reverse is sent only after its apply is recorded. If the ERP already holds the reference with other values, the
instruction is held as a conflict for a person and nothing is overwritten. `cpgos/erp/tieout.py` checks both sides:
duplicates, missing entries, orphans, amount differences, and net cash per invoice.

**The ERP is a stand-in.** Connecting a real ERP needs a customer's sandbox. `erp_standin` is a separate schema
reached only through its own role and its own connection, so our transaction can never roll it back. By default it
does not refuse a repeated reference, which is the hard case; a mode that does refuse is tested too.

**The bar.** Under seeded faults (25% of calls refused before writing, 25% of answers lost after the ERP committed,
10% of lookups failing), four senders at once, and senders killed with SIGKILL just before the ERP call and just
after the ERP committed, the tie-out must find 0 duplicates, 0 missing entries, 0 orphans, 0 amount differences,
and every invoice netting to the same cash on both sides. The same faults are run against a sender that simply
retries, to show the failure this prevents.

**Result (tests/test_erp_writeback.py, the test world).** 76 instructions; 33 refused calls, 19 lost answers and 17
failed lookups: **0** duplicates, **0** missing, ties out. Each of the 19 lost answers was found in the ERP on the
next try and recorded, not posted again. A sender that simply retries, same rates: 22 lost answers became **22**
duplicate postings. Four senders at once plus two killed senders: ties out.

**Limits.** A stand-in, not a real ERP: no NetSuite, QuickBooks or SAP connector is built. The sender is not
scheduled; it runs when called. The faults are seeded probabilities, not production traffic. An entry keyed by hand
in the ERP with the same reference and the same values is adopted as delivered.

## 148. Learning from reviewer corrections on deduction reasons (rule written 2026-12-16, before the score)

**The gap today.** When a person tells us what a deduction line means, the answer settles that line only. The
next line worded the same way goes back to a person, or worse, the reader accepts its own wrong guess. Corrections
already become regression tests (decision 70); they do not yet reduce the work.

**What changes.** `cpgos/codes/learn.py` keeps each person's answer, attributed, beside the reader. A new line is
compared with remembered wordings (character 3-gram Jaccard after dropping PO, invoice, store, week, date and case
noise). If at least two people answered the same category for that wording, and nobody answered another, the
memory decides. If people disagreed, a person decides. Otherwise Naive Bayes decides when its margin is at least
0.5, and a person decides below that. The reader is never retrained.

**How the rule was chosen.** `make corrections-design`, on the first unseen set only (already a development set):
margin in {0.3, 0.5, 0.6}, similarity in {0.4, 0.5, 0.6}, confirmations in {1, 2}, each run with people always
right and with 5% of their answers wrong. Choice: fewest wrong acceptances at either error rate, then fewest
reviews. One confirmation accepted 18 wrong answers in 400 lines when 5% of people's answers were wrong: a single
mistaken correction taught the memory to repeat it. Two agreeing confirmations accepted none.

**The bar, scored once on the second unseen set** (`make corrections-score`). People answer during the first 400
lines; the last 400 are scored. Against the same stream with no memory, the rule must send fewer lines to people
and accept no more wrong answers, with people always right and with 5% wrong. Seen phrasings must stay at 100%
after learning.

**Limits.** Generated reason text, not real remittances. The gain depends on how often a wording repeats; here
each unseen wording repeats about 27 times in 800 lines, which the generator sets. Real remittance systems do print
the same phrase every time, but the real rate is unmeasured. Memory learns wordings, not meaning: what people taught
on one set says little about new wordings (the report measures this transfer).

**Result (reports/corrections-1.0.0_test.json, scored once).** Last 400 lines of the second unseen set. With no
memory: 249 lines to people (62.3%), 2 wrong answers accepted. With memory, people always right: **34** to people
(8.5%), **0** wrong accepted; the share sent to people fell from 34% in the first 100 lines to 7% in the last 100,
from 105 remembered answers. With 5% of people's answers wrong: **92** to people (23%), **0** wrong accepted; the
one-confirmation variant, not shipped, accepted **12** wrong. Seen phrasings after learning: 400 of 400 right, none
sent to people. What people taught on the first unseen set, applied to the second: no change (62.5% to people), so
the memory learns wordings, not meaning, as expected.

## 149. Cash from the bank, remittance from email (2026-12-16)

**The gap today.** Payments enter only as remittance files that already pair the money with its lines. Real cash
does not arrive that way: the bank reports the money (a BAI2 file of the day's credits) and the customer emails
what it was for, often days apart, sometimes from a look-alike address asking us to change bank details.

**What changes.** `cpgos/ingest/bai2.py` reads BAI2 and checks every control total and record count, at account,
group and file level, 88 continuation lines included; any disagreement rejects the whole file. `cpgos/ingest/
email_advice.py` reads an emailed advice: sender, a "Payment reference" and "Total" in the body, one CSV
attachment (invoice, reason_code, gross, deduction, net). `cpgos/ingest/cash_intake.py` keeps bank credits and
advices in their own tables (migration `bank_email_intake`) and pairs them on payer, reference and amount to the
cent, in either arrival order. Only a matched pair becomes a `payment` with `remittance_line` rows, the same tables
the other layouts fill, so cash application does not change.

**What holds an item for a person.** An advice whose sender domain was not recorded by a person on our side; no
DMARC pass from the receiving server; words asking to change bank or payment details; a missing reference or
total; not exactly one CSV, or the wrong columns; a line whose net is not gross minus deduction; lines that do not
add up to the stated total. A credit from a payer not on file. A pair whose amounts differ (both sides held, with
both amounts). A file or email already loaded is not loaded twice.

**The bar** (`tests/test_cash_intake.py`). Every payment in the test world, written as one bank file plus one email
each and loaded with half the emails before the file and half after, must give cash application the same lines
and the same matches it gave before, with nothing left waiting; loading either again changes nothing. Every planted
fault must be held or rejected, and none may become a payment.

**Result.** 32 of 32 payments rebuilt: 113 of 113 remittance lines and 69 of 69 cash-application matches identical.
10 kinds of planted fault (look-alike domain, no DMARC pass, a bank-change request, wrong line arithmetic, a total
off by one cent, an unknown payer, a file control total off by one cent, a wrong record count, a repeated file, a
repeated email): **0** became payments, each held or rejected with its reason.

**Limits.** Tested on files this code writes plus hand-edited faults, not a real bank's file; a bank's own BAI2
quirks (other funds types, debit detail, multi-currency groups) are refused rather than read. DMARC is taken from
the receiving server's Authentication-Results header, so it is only as good as that server. The sender domain list
is entered by a person; nothing here reads email from a live mailbox. The payments are simulated.

## 150. Many retailers at once: a load test of document ingestion (rule written 2026-12-16, before any measurement)

**The question.** What happens when every retailer sends at the same moment? The document path is decision 149's:
each retailer emails remittance advices (one email, one CSV of invoice lines), the bank sends files of the matching
credits, and only an advice and a credit that agree become a payment with its lines.

**The load.** 20 simulated retailers x 500 emailed advices = **10,000 documents**, plus the bank's 20 files that
carry their 10,000 credits (500 each). Mixed in: 200 exact re-sends of advices (2%) and 2 re-sent bank files, as a
mail server or bank retry would send them. All 10,222 items are queued at one instant in a seeded random order
(seed 150) and taken by a pool of workers, each with its own database connection, calling the code as it is
today (`cash_intake.load_email` / `load_bank_file`). Nothing is retried: an error is recorded, not hidden.
Simulated retailers, invoices and amounts; a fresh empty database built by the migrations; one laptop.

**Pass or fail, checked afterwards by SQL on the tables, not by the loader's own answers.**
- **Zero lost**: every one of the 10,000 advices has its row, every one of the 10,000 credits has its row, and
  every advice is `applied` to a payment with nothing left waiting or held.
- **Zero duplicates**: exactly 10,000 payments (one per retailer and reference), exactly the expected number of
  remittance lines with no line twice, the re-sent advices and files adding nothing.
- No worker error.

**Reported.** Documents per minute (the 10,000 advices over the wall time of the whole burst); the 50th and 95th
percentile time per document (from a worker picking it up to its call returning) and from arrival (the shared
instant) to done; service time by each successive 1,000 documents, to show whether it slows as tables grow;
deadlocks and errors by kind.

**What broke first.** Scored first at **20 workers** (one per retailer). If that passes, the same load runs once
each at **40 and then 80 workers** on a fresh database, stopping at the first level where any check fails or an
error appears; that level, its first error and its cause are the answer. If nothing fails up to 80 (Postgres here
allows 100 connections), the answer is the first limit seen: where throughput stopped rising, and why. Every run
is reported, including failures; a fix, if one is made, is a separate labelled run, not a replacement.

**Addendum (written 2026-12-17, after the first 20-worker run and before any other run).** The first run at 20
workers (`reports/ingest-load-1.0.0_w20.json`, harness 1.0.0) passed every check. It did not record how busy the
laptop was, so two things are added before anything else is measured:
- **Busy-machine guard.** Before a timed run starts, the harness waits until no heavy job is running: no SafetyEval
  replay (`run_live_provider_eval`), no local model runner using CPU, no other process above 50% CPU, and the
  1-minute load average below 4 on this 10-core laptop. What it waited for, and for how long, is written into
  the report.
- **CPU load recorded.** Once a second during the run: the 1-minute load average and total CPU use of the laptop,
  reported as mean and maximum. The report also lists the Docker VM size (Postgres runs in a 2-CPU, 4 GB VM) and
  the other containers running in it, since they share that VM.
The workload, the seed, the checks and the pass rule do not change (harness 1.1.0 only adds the recording). The
1.0.0 run stays the scored 20-worker result and the README headline. One repeat at 20 workers on 1.1.0 is run
only to give its CPU load; it is reported beside the first, whichever is faster, and never replaces it. Then 40
and 80 workers run once each on 1.1.0, as the rule above says.

**Result.** 20 workers (scored, harness 1.0.0): **6,702** documents per minute, 95th percentile **398 ms** per
document, **0** lost, **0** duplicates, **0** errors; passed. Repeat at 20 on 1.1.0, for CPU only: 6,803 per minute,
484 ms, passed, laptop CPU 82% mean. 40 workers: 13,103 per minute, 306 ms, passed (the guard waited 6 minutes for
a quiet machine first). **80 workers: failed**: 3 errors, all `UniqueViolation` on `remittance_advice_sha256_key`,
first at 0.9 s on `R01-00121.eml`; 0 lost and 0 duplicates by SQL, so the database's unique key held. Throughput
fell from 13,103 to 11,232 per minute. **What broke first:** `cash_intake.load_email` checks whether an advice is
already on file and then inserts it as two steps, so an advice and its re-send picked up by two workers at the
same moment both pass the check and the second insert is refused with an error instead of "already loaded".
A second race, found in the statuses after the run (the pass checks count errors, not labels): 2 re-sent bank
files that arrived while their original was still loading were answered `previously_rejected` instead of
`already_loaded`, because `load_bank_file` calls any earlier run that has not succeeded "rejected", including one
still running. Wrong label, no data harm (20 bank files loaded once). **Why throughput stopped rising:** Postgres runs in a
2-CPU, 4 GB Docker VM shared with another project's containers. **Limits:** one laptop, simulated documents,
Postgres in a small VM; the CPU figures are smoothed averages that understate short peaks. The fix is a separate
change with its own labelled run.

**Fix run (rule written 2026-12-17, before running it).** `load_email` now inserts an advice only if its SHA-256 is
not already on file, in one step, and answers "already loaded" when it is (a test reproduces the 80-worker race with
two connections and failed with `UniqueViolation` before the fix). The 80-worker level then runs **once** more on
harness 1.1.0, same workload and seed, labelled `fix` (`reports/ingest-load-1.1.0_w80_fix.json`). The failed
80-worker run stays in the record beside it. The pass rule is unchanged: 0 lost, 0 duplicates, 0 errors. If it
passes, 80 workers is reported as passing after the fix, and the answer to "what broke first" stays the race.

**Fix run result (harness 1.1.0, labelled `fix`).** 80 workers after the advice fix: **0** errors, **0** lost,
**0** duplicates; passed by the rule above. 9,915 documents per minute, 95th percentile 954 ms per document, CPU 36%
mean. One re-sent bank file was still answered `previously_rejected` (the second race above, not yet fixed then).

**Second fix and its run (rule written 2026-12-17, before running it).** `load_bank_file` now answers
`being_loaded` when the same file's earlier run is still running, and `previously_rejected` only for a run that
actually failed or was rejected (a test reproduces the mid-load state and failed before the fix). Because the
pass checks counted errors but not answers, harness **1.2.0** adds one check, **wrong answers to re-sends**: every
one of the 202 re-sent items must be answered `already_loaded` or `being_loaded`, and no first copy may be. Pass
= 0 lost, 0 duplicates, 0 errors, 0 wrong answers. 80 workers runs **once** on 1.2.0, labelled `fix`; earlier runs
stay as they are.

**Second fix run result (harness 1.2.0, labelled `fix`).** 80 workers: **0** errors, **0** lost, **0** duplicates,
**0** wrong answers to re-sends; passed. 11,051 documents per minute, 95th percentile 645 ms per document; one
bank re-send raced its original and was answered `being_loaded`. CPU 31% mean, load 8.6 mean. Throughput at 80
is still below 40 workers' 13,103: the 2-CPU Postgres VM, not the races, is the ceiling.

**The same fix in the fixed-width remittance loader (2026-12-17).** `remittance_fixed.load` had the bank loader's
pattern: any earlier run of the same file that had not succeeded, including one still running, was answered
`previously_rejected`. It now answers `being_loaded` for a running copy, like `load_bank_file`; a test that sets
up the mid-load state failed on the old code. This loader was not part of the load test; no new measurement.

## 151. Live per-store features from a local stream, read "as of" a date for training (rule written 2026-12-17, before any code)

**The question.** Can the same per-store numbers be served live as POS data streams in, and read back for any
past date for training, without the training read ever seeing data that arrived later? Example: on 2016-03-16
store 2's latest known week is the week of 2016-03-07 (known from week start + 9 days, the availability rule of
decision 142). Live serving that day says (illustrative numbers) store 2 sold 4,120 units that week and 15,900 over its last 4 known
weeks. A model trained later on 2016-03-16 must read exactly 4,120 and 15,900, not numbers that include the week
of 2016-03-14, which only arrives on 2016-03-23.

**The features, per store, as of day D** (integers only, so "identical" means equal, not close): the latest known
week's start; units in that week (all items summed); units over the 4 most recent known weeks; how many of those 4
weeks have any row; weeks known in total. "Known by D" means week start + 9 days is on or before D.

**Two separate implementations.**
- **Live (stream).** A producer publishes one event per store-item week from `retailer_pos_week` (62,400 events,
  simulated on real M5 sales) to a single local Redpanda node (Docker, opt-in, free), keyed by store, in the order
  the weeks become known. A consumer takes small batches and, in one transaction per batch, upserts the POS rows,
  writes one receipt per event (a replayed event is skipped by its topic, partition and offset), and updates each
  store's live features **incrementally** from the events (a running total per week for the store's 4 most
  recent known weeks; for an event that re-sends a week already on file, the units it replaces), then commits its offsets. Just before a store's first event for a later day is applied,
  the consumer copies the store's live features into a history table, stamped with the day they were valid for.
- **Training (as of).** One SQL query over `retailer_pos_week` that recomputes the same features from scratch for
  any (store, day), using only weeks known by that day. It never reads the live or history tables.

**Pass or fail, on a copy of the database (never the original),** all POS rows deleted from the copy and then
every one sent through the stream:
1. **Same values at the same moment:** every history row (each store, each day it was valid for) and every
   store's final live row equal the training read for that store and day, field for field. Expected about 1,030
   comparisons; pass only if every one is equal.
2. **No future data:** for 200 random (store, day) pairs (seed 151), every POS week that becomes known after that
   day is multiplied by 1,000 inside a transaction that is then rolled back; the training read for the pair must
   not change.
3. The copy's POS table equals the original's, row for row.
4. Replaying the whole topic from the start a second time changes nothing (no receipt, POS row or feature changes).
The same four checks run in CI without a broker, on a small set of events passed straight to the consumer's
apply step; the measured run below uses the real broker.

**Measured once, after the code is frozen:** events published at a steady 1,000 a second with the consumer
running. **Seconds behind** = from the moment an event is published to the commit of the batch that put it into
the live features: p50, p95 and max, plus consumer events per second. No bar is set in advance; the numbers are
reported as measured, with the laptop's CPU load and the same busy-machine guard as decision 150. If a
correctness check fails, the live path is not shipped and the failure is reported.

**Limits, stated now.** One laptop, one broker node, simulated POS data, events published in the order weeks
become known: a week arriving after a later week for the same store is counted as "late" and reported, not
handled. The training read is a function and a table any training job can use; the existing demand forecaster
(trained on M5 daily sales, not this POS feed) is not rewired here.

**Result (measured once, `reports/live-features-1.0.0.json`).** All four checks passed. 62,400 events (10 stores,
104 weeks) published at 1,000 a second over 62.4 s into a copy of the database:
1. **1,040 of 1,040** live and history values identical to the training read for the same store and day.
2. **0 of 200** training reads moved when every later-known week was inflated 1,000 times (then rolled back).
3. POS table equal to the original, 62,400 rows.
4. Replay from the start by a new consumer group: 62,400 events re-read, **0** applied again, nothing changed.
**Seconds behind** (publish to the commit that put the event into the live features): **0.039 s** p50, **0.065 s**
p95, **0.177 s** max; the consumer kept pace at 997 events a second in 1,052 batches; 0 late events. Laptop CPU 14%
mean (load 2.6 mean); no other heavy job was running. Before the frozen run, two settings were changed after a
smoke run on 1,440 events showed about 1 s of lag: the consumer applies a batch in a fixed number of set-based
statements instead of several per event (it was keeping up with only about 540 events a second), and its fetch
wait is 10 ms instead of the client's 500 ms default. **Limits:** one laptop, one broker node, simulated POS data
on real M5 sales, events in the order weeks become known, 1,000 a second is the rate tested and not the maximum.
The training read is ready for any training job; the existing demand forecaster is not rewired to it.

## 152. Why the live server never got the Tesseract 5.5 fix, and a check that catches it (2026-12-17)

**What was seen.** After PR #72 (decision 145 fix: Debian trixie, Tesseract 5.5, a build that refuses another
series), `https://cpgos-live.onrender.com/live/status` still said `"ocr": "tesseract-5.3.0-psm3-x2"`.

**Root cause.** The server was not running PR #72's code at all: its status had none of the fields PR #72 added
(`ocr_expected`, `ocr_problem`). The image itself is fine: built locally from `git archive` of main it reports
Tesseract 5.5.0, passes its own version gate and answers `/live/health`. What was missing is the deploy. Render
has never reported a deployment of any commit back to GitHub (the repository's only deployments are GitHub
Pages), and nothing in the repository asks Render to deploy, so `autoDeploy: true` in `render.yaml` was never in
effect for this service (it applies only to a service created from the Blueprint with Render's GitHub connection).
The server kept the first build of decision 145. Nothing checked: `make live-check` uploads samples, so it was
run by hand and only before PR #72.

**Fix.** `.github/workflows/live.yml` asks Render to deploy through the service's deploy hook (a repository
secret) whenever `cpgos/`, `deploy/live/` or `render.yaml` change on main, waits for the new build, and checks.
`/live/status` now reports the commit Render built (`RENDER_GIT_COMMIT`). The check
(`scripts/live_status_check.py`, status only, no uploads) fails when the server reads with another Tesseract
series than the measured one, runs code from before the OCR check, does not report its commit, or runs a commit
older than the last change to its code. It runs after every deploy request and once a day; until the server is
redeployed it fails, on purpose. Tests in `tests/test_live.py` use the stale server's real status and fail on
the old code. Also: the Dockerfile makes `/app` readable by the server's user whatever the build machine's file
modes (a local build from a working copy with owner-only files failed to start; Render's git clone was not
affected).

**Needs one dashboard step** (the hook URL is a secret only the owner can copy): Render dashboard, service
`cpgos-live`, Settings, Deploy Hook, copy; then GitHub, Settings, Secrets and variables, Actions, new repository
secret `RENDER_DEPLOY_HOOK_URL`. Until then, Render dashboard, `cpgos-live`, Manual Deploy, "Deploy latest commit"
redeploys once.

## 153. On-demand features from three sources in one call, the same "as of" any past moment (rule written 2026-12-17, before any code or measurement)

**The question.** When the forecaster or the cash matcher needs features at prediction time, can one call collect
them from three places: the warehouse (Postgres history), the live stream features of decision 151, and one free
public API (US public holidays, Nager.Date, no key)? Can training read exactly the same values "as of" any past
moment? Does the API feature make the forecast better? Example: on 2016-03-16 the forecaster asks for store CA_1.
One call returns the warehouse's latest known week for CA_1 (week of 2016-03-05, its units, its 4-week units, the
same week a year earlier), the live POS numbers for CA_1 from the stream, and the public holidays in California
for each of the next 8 weeks. A training job that later asks for CA_1 "as of 2016-03-16" must get the same numbers.

**One call, two views.** `fetch(view, id, at)` with view `forecast` (per store) or `cashapp` (per trading partner):
- **Warehouse.** Forecast: from the weekly M5 sales in `sales_observation`, a week (Saturday start) is known from
  its start + 9 days, the same availability rule as decision 142: latest known week, its units, the 4 known
  weeks ending there, the week 52 weeks earlier. Cash: payments dated in the 90 days up to the day (count, amount)
  and invoices dated in those 90 days (count, amount).
- **Live stream.** Serving reads `store_feature_live` (decision 151); training reads `training_features`, the
  separate recomputation. Cash: summed over the partner's stores.
- **API.** Public holidays per year, kept in memory for 24 hours (the TTL); every payload fetched is also saved in
  Postgres with its fetch time. Forecast: for each of the next 8 Monday-to-Sunday weeks, public holidays in the
  store's state (type Public, nationwide or listed for the state, on the date the API gives, which is the observed
  date). Cash: bank holidays in the 7 days before and after the day, and the next bank business day.
- The API lookup runs alongside the Postgres reads. The call waits at most **250 ms** for the API. If the API is
  slow or down, it returns the last saved value, marked `stale` with its age, and the refresh keeps running in the
  background and saves when it lands; while one refresh for a year is in flight, later calls do not wait for it.
  If nothing was ever saved, the API fields are empty and marked `missing`. An API failure never raises and never
  blocks the prediction.

**Training "as of" a moment.** Same warehouse query. Live: the decision 151 recomputation. API: the latest payload
fetched at or before the moment. For a moment before the first fetch (all of 2011 to 2016) the earliest payload
is used and the row is marked `backfilled`: safe for public holidays, which are set years ahead, and stated as a
limit (the API serves today's rules, not a vintage; no federal holiday was added between 1983 and 2021). The
clock is injected, so a replay stamps fetches with replay time.

**Pass or fail, in CI, without network (a fake API) and without a broker:**
1. Small world streamed day by day (as in decision 151); every day, for every store and partner, the served values
   equal the training read for that moment, field for field (stale, missing and timing fields excluded). Days are
   included where the fake API is down (served stale) and where a later fetch changed the payload.
2. A payload fetched after a moment does not change the training read for that moment.
3. API sleeping 5 s, or refusing connections: the call returns, marked stale, with the last saved values, in
   under 250 ms plus the Postgres time.
4. No future warehouse data: every week known after the day is multiplied by 1,000 inside a transaction that is
   rolled back; the training read does not change.

**Latency, measured once after the code is frozen,** on a copy of the database with all 62,400 POS events applied:
p50, p95 and max of the full call, for (a) normal use, cache warm, 2,000 calls, half per view, random stores,
partners and days (seed 153); (b) API slow (a local server that answers after 5 s), cache expired, 500 calls;
(c) API down (connection refused), cache expired, 500 calls; (d) cold, real API, empty cache: one call per view.
No bar for (a) and (d); reported as measured with CPU load and the busy-machine guard (`cpgos.bench`).
(b) and (c) pass only if every call returns stale values and p95 stays under 250 ms + 100 ms.

**Does the API feature improve the forecast (scored once).** Candidate `gbm-1.3.0` = `gbm-1.2.0` plus three
features per series and target week, for the series' state: public holidays that week, the week before and the
week after. Same parameters, seed, rounds and training rows. Baseline: `gbm-1.2.0`, retrained in the same run.
- **Primary, held-out:** the test weeks 2016-03-28 to 2016-05-22, 30,490 series, WRMSSE with the paired bootstrap
  (2,000 resamples, seed 0). **Stated now:** by this API there is no public holiday in CA, TX or WI in those weeks
  or the week on either side (seen in the 2016 holiday list while planning; no sales were looked at). So the
  primary score can only show whether the feature costs or helps on ordinary weeks, not on holiday weeks.
- **Secondary:** the 4 earlier rolling origins (2015-08-17, 2015-10-12, 2015-12-07, 2016-02-01, 8 weeks each), each
  scored once: WRMSSE per origin, and on holiday weeks only (series-weeks whose week has a public holiday in the
  state) the dollar-weighted scaled absolute error (absolute error over the series' mean absolute week-to-week
  change), pooled over the 4 origins, paired bootstrap. `gbm-1.2.0` was designed on these origins (decision 103),
  which favours the baseline. The M5 calendar already gives `gbm-1.2.0` event days, national holidays included;
  the API adds state scope and observed dates. Expect little.
- **The answer is "yes, it improves" only if** the primary interval includes zero or lies below it AND the pooled
  holiday-week interval lies below zero. Only then does `gbm-1.3.0` ship; otherwise `gbm-1.2.0` stays and the
  result is reported as it is.

**Stated now.** The cash matcher receives the features as context on each match (the reviewer sees them); its
decisions do not read them and no accuracy claim is made for it. The forecaster's own history features still come
from its weekly arrays; the live POS numbers are served with the call but no model reads them (they are simulated
on the same M5 sales). One laptop, one serving process (the in-memory cache is per process), the shared Docker VM.

**Result (measured once; `reports/on-demand-latency-1.0.0.json`, `reports/on-demand-forecast-1.0.0.json`).**
Correctness (CI, fake API, no broker): every store and partner on every replayed day, 328 calls, served values equal
the training read for the same moment, with days where the API was down (served stale) and a day from which it
answered differently; a payload fetched later did not change an earlier read; 30 random reads did not move when
every later week, payment and invoice was inflated 1,000 times (rolled back). Two negative controls are caught: a
live window of 3 weeks instead of 4 (identity test fails) and a training read that sees payloads fetched up to 100
days later (point-in-time test fails).
**Latency** of the whole call, on a copy of the database with all 62,400 POS events applied:

| Case | Calls | p50 | p95 | max | API values |
|---|---|---|---|---|---|
| (a) normal, cache warm | 2,000 | 4.9 ms | 9.6 ms | 14.5 ms | 2,000 fresh |
| (b) API answers after 5 s, cache expired | 500 | 5.4 ms | 10.4 ms | 264.8 ms | 500 stale (pass) |
| (c) API refuses connections, cache expired | 500 | 6.4 ms | 10.7 ms | 16.7 ms | 500 stale (pass) |
| (d) cold, real API, nothing on file | 1 per view | 261 ms, 256 ms | | | **missing** |

Two findings, reported and not rerun: (d) the real API took longer than the 250 ms budget on a cold start (new TLS
connection), so the first call of a new process with nothing on file served no holidays; the refresh landed in the
background and later calls had them. And with the API down every call retried it (614 failed refreshes in 500
calls): there is no backoff. Laptop CPU 15% mean, load 2.1; the shared 2-CPU Docker VM; no other heavy job.
**Forecast: the API feature does not improve it; `gbm-1.2.0` stays.** Primary, held-out test weeks (no public
holiday in CA, TX or WI, as stated before scoring): WRMSSE 0.8536 with holidays against 0.8551 without, paired
difference -0.0015, 95% interval -0.0046 to +0.0012 (includes zero: no harm, no proven gain). Secondary origins
(2015-08-17, 2015-10-12, 2015-12-07, 2016-02-01): differences +0.0009, +0.0010, -0.0003, +0.0001, every interval
includes zero. Holiday weeks only, pooled (121,712 series-origin pairs): scaled error 1.0396 against 1.0403,
difference -0.0007, interval -0.0051 to +0.0033: not below zero, so the rule says no. The likely reason, as
expected before scoring: the M5 calendar already gives the model national holidays; state scope and observed dates
add little. The retrained baseline scored 0.8551 on the test, matching decision 104's 0.855. LightGBM used every
core during the 220 s run (load 5.4 mean), which is the model itself, not a competing job.

## 154. A down API is not called on every request, and a new process never starts empty (rule written 2026-12-17, before the fix)

**What #84 found (decision 153).** With the holiday API refusing connections, every call started a new refresh:
614 failed API calls in 500 feature calls. And a new process with nothing in memory or on file served no holidays
on its first call, because the real API took longer than the 250 ms budget.

**Fix 1: backoff (a circuit breaker for the API).** After a failed API call, no call to the API is made for 1 s;
each further failure in a row doubles the wait (1, 2, 4, 8 s and so on), capped at 5 minutes. One success resets
it. The breaker is per API, not per year: one down API is one problem. While it is open, calls serve the last saved
value marked stale, without waiting. Example: API down at 10:00:00.000; calls at 10:00:00.010 to 10:00:00.990 do not
call it; the first call after 10:00:01 tries once, fails, and the next try waits until 10:00:03.

**Fix 2: warm-up.** `FeatureServer.start()` fetches the holiday years the next days need (last year to next year)
before the server takes calls, waiting up to 10 s per year (not the 250 ms budget), and then again once a day on a
schedule. If the API fails during warm-up, what is on file in Postgres is loaded into memory instead. Example: a
new process starts at 08:00, the API answers after 0.6 s: warm-up waits for it, and the first call at 08:00:01
serves this year's holidays.

**Tests that fail on the #84 code:** (1) API down, 500 calls over 5 s of injected clock time: at most 4 API calls
(tries at 0, 1, 3 s), every call stale, and the wait sequence 1, 2, 4, ... 256, 300, 300 s; a success resets it.
(2) Empty cache, nothing on file, an API that answers after 0.6 s: after `start()`, the first call has holidays.
(3) The daily schedule fetches again. (4) Warm-up with the API down loads what is on file.

**Measured once after the fix,** same setup as decision 153 (c) on a copy of the database: failed API calls per
500 feature calls with the API down, against 614 before; p50 and p95 of those calls; and the first call of a new
process after warm-up from the real API, nothing on file. Reported as measured.

**Result (measured once, `reports/on-demand-latency-1.1.0.json`).** The five tests failed on the #84 code (the
backoff test: 500 API calls in 500 feature calls) and pass after the fix.
- **API down, 500 calls, cache expired:** **2** failed API calls, against **614** before (tries at 0 s and 1 s; the
  500 calls took 2.97 s, so the next try, at 3 s, was not reached). All 500 served stale; p50 5.8 ms, p95 10.5 ms
  (10.7 ms before).
- **New process, nothing in memory or on file, real API:** warm-up of 2014 to 2017 took 0.83 s and 0.88 s; the
  first call then served **fresh** holidays in 13.3 ms (forecast) and 9.4 ms (cash), where before it served none.
Laptop CPU 12.5% mean, load 2.3; no other heavy job. **Limits:** if the API is down at start and nothing was ever
saved, warm-up cannot fill the cache and the first call still serves no holidays (the warm-up then reports
"none"); the breaker is per process.
