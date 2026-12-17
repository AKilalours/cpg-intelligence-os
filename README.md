<div align="center">

# CPG Intelligence OS

<img src="docs/media/walkthrough-preview.gif" width="760" alt="27-second preview of the walkthrough">

**Watch the 2-minute walkthrough**

https://github.com/user-attachments/assets/2eddfbd0-6059-4274-b1da-e765294af454

**Reads retailer invoices · matches payments · investigates deductions · forecasts demand · finds lost sales**

[![Open the live app](https://img.shields.io/badge/Open_the_live_app-28543E?style=for-the-badge)](https://akilalours.github.io/cpg-intelligence-os/)
[![Test it in 15 minutes](https://img.shields.io/badge/Test_it_in_15_minutes-E5FF87?style=for-the-badge&labelColor=1F2A24)](TESTING.md)
[![Results on one page](https://img.shields.io/badge/Results_on_one_page-FFFFFF?style=for-the-badge&labelColor=1F2A24)](docs/results.md)

[![ci](https://github.com/AKilalours/cpg-intelligence-os/actions/workflows/ci.yml/badge.svg)](https://github.com/AKilalours/cpg-intelligence-os/actions/workflows/ci.yml)
[![pages](https://github.com/AKilalours/cpg-intelligence-os/actions/workflows/pages.yml/badge.svg)](https://akilalours.github.io/cpg-intelligence-os/)

<img src="docs/media/today.gif" width="900" alt="Today: where every retailer dollar went, and the error budget stopping a silent fault">

</div>

| | |
|:---:|:---:|
| <img src="docs/media/lost-sales.gif" width="430" alt="Lost sales grid and item drill-down"><br>**Lost sales**: $879K of likely empty-shelf weeks, store by week | <img src="docs/media/forecasts.gif" width="430" alt="Forecast explorer"><br>**Forecasts**: 30,490 real series, LightGBM 4.4% better than smoothing |
| <img src="docs/media/invoices.gif" width="430" alt="Invoice review workbench"><br>**Invoices**: three readers, a person checks only what they cannot settle | <img src="docs/media/investigation.gif" width="430" alt="Deduction investigation"><br>**Deductions**: the agent investigates, a person decides |
| <img src="docs/media/promotions.gif" width="430" alt="Promotion break-even planner"><br>**Promotions**: will a price cut pay back, against 23,080 real cuts | <img src="docs/media/impact.gif" width="430" alt="Impact calculator"><br>**Impact**: invalid deductions at stake for a brand's own sales |

### Scored once, on data it never saw

| | Result | Against |
|---|---|---|
| Invoice fields | **99.89%** of accepted values right | 69.5% of invoices need no review |
| Payments matched | **88.2%** automatically, **0 wrong** | the rest ranked by money at risk |
| Deduction agent | **1** valid claim disputed in error | rules engine: **24** (p = 2e-6) |
| Evidence retrieval | **57.9%** top-5 hit rate finding a damaged reference's real invoice | exact-match join alone: **0%** |
| Invoice-collision fix | false disputes of valid claims: **3.8%**, down from 5.5% | same claims, 8 held-out simulated ledgers (p = 0.0002) |
| Model-chosen agent loop | **not shipped**: false disputes 5.1% vs today's playbook's 0% | same unseen claims, 2 held-out simulated ledgers |
| Entity reconciliation | **100%** precision matching retailer/distributor names | **98.8%** precision matching product codes (exact match: 0 of 3) |
| Expected deductions from the plan | **not shipped**: **47.9%** of valid claims wrongly flagged vs the engine's own 0.7% | Flag precision (10.75%) equals the base rate (10.7%): no lift over random |
| Error budget | **30** incorrect postings under a silent fault | no gate: **126** |
| ERP write-back | **0** duplicate or missing postings: 76 instructions, 19 lost answers, senders killed mid-call | a sender that just retries: **22** duplicates under the same faults (stand-in ERP, decision 147) |
| Learning from reviewer corrections | lines sent to people **62% → 8.5%**, **0** wrong answers accepted; with 5% of people's answers wrong, **0** | one confirmation instead of two: **12** wrong accepted; generated reason text (decision 148) |
| Bank file and email remittance | **32 of 32** payments rebuilt from a BAI2 bank file and emailed advice, in either order, same lines and matches; **10** planted faults, **0** became payments | files this code wrote plus hand-edited faults, no real bank file (decision 149) |
| Many retailers at once | 20 retailers x 500 emailed advices at one instant: **6,702** documents per minute, 95% of documents in **398 ms** or less, **0** lost, **0** duplicates | one laptop, 20 workers, 222 re-sends mixed in; at 80 workers two re-send races broke first (3 errors, 0 duplicates); fixed, 80 workers then passed (decision 150) |
| Live store features | **1,040 of 1,040** live values identical to the training read for the same moment; **0 of 200** training reads moved by future data; **0.065 s** behind (p95) | local Redpanda stream, 62,400 POS events at 1,000 a second, one laptop (decision 151) |
| On-demand features (3 sources, 1 call) | served = training read on every replayed day; **9.6 ms** p95; API down or hanging: last value marked stale, **10.7 ms** p95; holiday feature **not shipped**: held-out difference -0.17%, interval includes zero | free public holiday API, one laptop; after the follow-up a down API costs **2** failed calls per 500 (was 614) and a new process warms its cache first (decisions 153, 154) |
| Demand forecast | **4.4%** lower error | exponential smoothing, 30,490 series |
| ARIMA-family baselines | **not shipped**: LightGBM beats AutoARIMA/AutoETS/AutoTheta by 5.3-7.0% | paired, same held-out series |
| Prophet | **not shipped**: WRMSSE 1.264 vs LightGBM's 0.863 | 3,000 series stratified by demand class, paired |
| Outside judge (TruLens) vs our number check | number check **60/60** invented numbers, 0 false alarms; judge 1/60 (registered rule) | planted errors in 60 real letters; decision 135 |
| dbt analytics models | **16** models, **107** tests pass on the real database | runs as a read-only role; lineage in docs/dbt.md |
| Tracing every model call | one span per call (model, build, tokens, latency) under its verification result | self-hosted Phoenix; LangSmith only if a key is set; decisions 135, 141 |
| First outside tester (issue #50) | every finding traced to a cause: 4 fix PRs (#51, #53, #54, #56) | "agent and engine differ" 65 → **4**; a letter check for amounts called "disputed" |
| Lost-sales store-gap gate | **not shipped**: hid **0** of 89,245 planted stock-outs, but found **no** real store-wide gap | scored once on new seeds; lowest store-week 69% of usual; decision 140 |
| Lost sales | **50.9%** of test stock-out value found | 0.7% of real weeks flagged |
| Promotion lift model | **not shipped**: lost to a no-lift baseline | break-even evidence shown instead |

### Tested by real users

Engineers and finance practitioners are invited to [test it in 15 minutes](TESTING.md) and
[file a report](https://github.com/AKilalours/cpg-intelligence-os/issues/new?template=user-test-report.yml).
Reports appear here exactly as written.

**Akil, Software / AI engineer**: public copy in a desktop browser, 2026-12-13, all five tasks done.
Usefulness 4 / 5, trust 3 / 5. Full report: [issue #50](https://github.com/AKilalours/cpg-intelligence-os/issues/50).

https://github.com/user-attachments/assets/f604140a-4798-4e19-b2ac-9f0eed854aca

<details>
<summary><b>Read Akil's report, exactly as written</b></summary>

> Tester: Akil (Software / AI engineer)
> Device: Laptop, desktop browser
> Date: 2026-12-13
>
> ## TASK ANSWERS
>
> 1. Lost sales
> WI_2, week of 2015-06-01 lost the most (about $5,326). The biggest items behind it are FOODS_3_444 (sold 0, usually 180, about $1K) and FOODS_3_134 (sold 0, usually 153, about $1K). Caveat: every item I saw in that week sold exactly 0, and TX_3 also spikes in the same week. That looks like a store-wide data gap or closure, not empty shelves.
>
> 2. Forecasts
> HOBBIES_1_354 at TX_2: LightGBM error 0.78 vs exponential smoothing 0.36 (118% worse). This is a smooth series with a recent level shift. Smoothing follows the last few weeks closely, while one global LightGBM trained on 30,490 series pulls toward patterns from other series and uses price and calendar features. The future forecast also drops to about 45 units a week, well below anything in the past year, which I would want explained.
>
> 3. Promotions
> 10% off. Across all 23,080 cuts at a 30% margin, 10% off paid back 27% of the time (1,985 of 7,388), then 15% off at 24%, 20% off at 15%, 25% off at 6%. Note: the page opens filtered to FOODS 3, not All, so my first read was 26% (711 of 2,739) for FOODS 3 only. At 30% off it shows 6 of 702 paid back, which should be impossible when the cut equals the margin (zero profit per unit). That is probably the "near 30%" band catching 28% cuts, but it should be labeled. Deeper than 30% is 0% by arithmetic alone, not a finding from the data.
>
> 4. Deductions
> R-0001117 (WG, Walmart spoils, $511.47, window open until 2016-07-28). Yes, I would dispute it, but only partially: $118.03, not the full $511.47. The deciding evidence is the 1% spoils allowance on $39,343.92 invoiced = $393.44 allowed, so $511.47 - $393.44 = $118.03 over. Problem: that 1% allowance is marked "source: assumption", so the whole verdict rests on an assumed contract term, not a document on file.
>
> 5. Proof
> Cash application: 868 of 984 auto-posted with 0 wrong (95% CI 0.0% to 0.4%), vs 5 wrong for the exact-reference baseline. Partly convinced. The breakdown shows auto-posting only fires on clean references (820) and typos (48). Every hard case (short pays, another invoice's number, no reference) goes to a person. So "0 wrong" mostly means it automates the easy lines and routes the rest. Also, the remittance mess types and the labels come from the same simulator, and the threshold table shows 100% precision from 0.60 to 0.99, so this test set cannot tell you whether 0.90 is the right threshold.
>
> ## RATINGS
> Usefulness: 4 / 5
> Trust: 3 / 5
>
> Why: the product idea is strong and the honesty is above average (the page admits where the promo-lift model and expected-deductions model failed). Trust drops because headline numbers don't match across pages, and a key deduction verdict rests on an assumed term.
>
> ## What worked well
> - The arithmetic I checked is correct: break-even lift (+50%, +100%, +200%, +500%), spoils overage ($118.03), and the lost-sales total (grid sums to $879,258).
> - The case page (verdict, evidence, replay steps, draft letter, approve/accept) is the strongest screen and makes the agent's reasoning auditable.
> - It reports failed models honestly (promo lift model loses to no-lift; expected deductions has no lift over base rate) and does not ship them. That raises trust.
> - Rolling held-out weeks scored once, and a frozen model, is the right setup for the forecast comparison.
>
> ### What was confusing, wrong, or missing?
>
> ## Wrong or inconsistent
> - Wrongful disputes do not match across pages. Today and the Investigate page say "1 wrongful dispute vs the rules engine's 24". Tapping the Today card says this is report 37 (8 held-out simulated ledgers). The Proof page shows report 28 instead (agent 0 of 38 vs engine 2 of 41), and the deduction checker says 2 of 121. So the headline number cannot be checked on the Proof page. Add report 37 there, or label each population.
> - The Promotions page opens filtered to FOODS 3, but "All 23,080" is listed first, so the payback numbers look like totals when they are not.
> - The dispute letter for R-0001117 says "for a disputed amount of $511.47" but asks for $118.03 back. $511.47 is the claim amount, not the disputed amount. The page also says "Every number checked against the case's facts", so this slipped past the checker.
> - In the Investigate "Disputes" list, R-0001117 shows "$511.47 Dispute". The case page shows "$118.03 back". The list should show the amount actually being disputed.
> - Filter counts do not match list counts: "Agent and engine differ 65" lists "of 53", and "Disputes 71" lists "of 59".
> - R-0001117 counts as "agent and engine differ" (engine: partially valid; agent: dispute $118.03), but both say the same thing: dispute the overage. If these count as disagreements, the 65 figure is inflated.
> - Unposted cash is $197,329 (109) on Today but $159,238.20 on Cash & deductions. That may be "largest 100 in view", but the label does not say so.
> - Today says 6 disputes are due in 14 days, while the deductions timeline uses "21 days: act now". Pick one urgency window.
> - Planning still shows a "Forecasts and promotion analysis - Arrives in Phase 5" placeholder under working forecasts.
>
> ## Confusing
> - A "Choose your workspace" modal blocks every deep link on first visit, including the task links. Someone landing from a shared link should see the page first.
> - Lost sales grid rounds every cell to $K, so 12 cells all read "$5K". I could only find the true top week (WI_2, 2015-06-01, $5,326) by reading the page data. Show exact dollars on hover, or add a "worst week" callout.
> - Lost sales probably counts store-wide zero-sales weeks as stock-outs (WI_2 and TX_3 in the week of 2015-06-01, where every listed item sold 0). Excluding weeks where most of a store's items are zero would cut false losses.
> - The forecast "weighted error" metric is never defined (WRMSSE? scaled MAE?). "combo" is not explained either.
> - In the promotions section, "paid back" is not defined, and neither is how cuts are grouped into "near X% off". Deep cuts are often clearance, which biases the payback rate.
> - Engine vs agent: on the investigation list it is not obvious that clicking the row (not the ID) opens the case.
> - Buttons like "Approve and post", "Dispute" and "Approve the dispute" look live on a read-only copy. A small "disabled in demo" note would help.
>
> ## Missing
> - Confidence intervals beyond cash application (invoice rules, entity matching, deduction checker).
> - Sample sizes for the entity-matching table, and why product-code rows don't sum to 100%.
> - A note on where "assumption" contract terms come from and how a user would replace them with real agreement terms.
> - In the evidence search, irrelevant terms rank #2 to #5 (late shipment fee, dispute window, payment terms on a spoils claim). Show only matching evidence, or show the match score.

</details>

#### What changed after this report

| Finding | What changed | PR |
|---|---|---|
| Numbers disagreed across pages (wrongful disputes, filter counts, letter amount, unposted cash, urgency window, Promotions filter, Phase 5 notice) | "Agent and engine differ" no longer counts a document request (65 to 4); dispute rows show the amount asked back; the letter check refuses calling the whole claim the disputed amount; Proof shows the 8-ledger headline with populations labelled; one 21-day window | [#51](https://github.com/AKilalours/cpg-intelligence-os/pull/51) |
| Confusing (workspace picker over shared links, $K cells, undefined metrics, buttons that look live) | Picker never opens over a deep link; exact dollars and a worst-week button; weighted error, combo and "paid back" defined; the read-only copy says its decision buttons record nothing | [#53](https://github.com/AKilalours/cpg-intelligence-os/pull/53) |
| Missing (intervals, entity sample sizes, assumed terms, evidence ranking) | 95% intervals for the deduction checker and invoice rule; sample sizes and shares that add up; where assumed terms come from and how to replace them; evidence scores, irrelevant records dropped | [#54](https://github.com/AKilalours/cpg-intelligence-os/pull/54) |
| Found while fixing the report: tests wrote 220 fake rows into the real model-spend ledger | Tests get their own ledger, and the test run fails if the real one changes (decision 139) | [#55](https://github.com/AKilalours/cpg-intelligence-os/pull/55) |
| Lost sales may count store-wide zero weeks (closures) as empty shelves | Tested, rule written first: the store-closure idea was not the cause. WI_2 sold 118% of its usual that week and no real store-week fell below 69%; the gate did not ship (decision 140) | [#56](https://github.com/AKilalours/cpg-intelligence-os/pull/56) |

### Analyst view

| | |
|---|---|
| **SQL** | 6 dbt analyses with window functions and cohorts: dispute aging, weekly anomalies, repeat claims, store scorecard, payment cohorts, real sales trends ([models](dbt/models/marts/analysis)) |
| **Dashboard** | [Open the analyst dashboard](https://akilalours.github.io/cpg-intelligence-os/analytics/): Evidence, rebuilt from the marts on every deploy |
| **Findings** | [Three findings and what a brand should do](docs/analyst/findings.md) |

### Run it

```bash
make setup && make db && make up     # then open http://127.0.0.1:3100
```

### Try it live

[Upload & match](https://akilalours.github.io/cpg-intelligence-os/try/): drop an invoice image and a running API
reads it, matches it to a payment and saves the result. Free hosting sleeps when idle, so the first request can
take about a minute. How it is built and guarded: [decision 145](docs/decisions.md). A daily check fails if the
server reads with another OCR version than the one the numbers were measured with, or runs old code
([decision 152](docs/decisions.md)).

Independent portfolio project by Akila Lourdes Miriyala Francis. Public data only: Walmart M5 sales, FATURA and
CORD documents (CC BY 4.0); finance records are simulated on those sales. Not affiliated with any company.

<details>
<summary><b>Full technical write-up</b>: methods, every result, and the decision log</summary>

## Status

| Phase | Scope | State |
|---|---|---|
| 1 | Data foundation and product shell | **Done**, verified on full real M5 |
| 2 | Document AI and reconciliation | **Done**: FATURA invoices, CORD receipts, cash matching, deduction validation |
| 3 | Agentic investigation | **Done**: investigator scored on held-out simulated ledgers; case screen; number-checked letters |
| 4 | Evaluation and production controls | **Done**: error budget enforced by the database, drift alarms, regression gate, CI |
| 5 | Forecasting and promotion analytics | **Done**: LightGBM vs classical baselines, intervals, promotion evidence, lost sales |
| 6 | Product polish and technical proof | **Done**: Impact page; free public showcase on GitHub Pages |

## What exists today

- **Canonical CPG data model** in Postgres: brands, retailers and distributors,
  stores, SKUs, invoices, payments, remittance lines, cash applications,
  deductions, deduction codes, promotions, sales observations.
- **Provenance on everything:** dataset versions (SHA-256), ingestion runs with
  code version, quarantined rows with reasons, source documents, evidence
  references, append-only calculations and audit events.
- **Ledger protection in the database:** the agent role cannot modify financial
  records; only the reviewer role can change decision statuses.
- **Exact money arithmetic** with no-lost-cent allocation.
- **Data contracts** with row quarantine and batch rejection on format drift.
- **Real M5 loader** that streams 46.9M rows within a fixed memory budget:
  daily rows to Parquet, weekly totals to Postgres, idempotent, provenance-preserving.
- **Published KeHE deduction codes** with a source link per row.
- **Read-only API** (FastAPI) over the schema: overview, datasets, ingestion
  runs, deductions, sales series. Money is returned as exact decimal strings.
- **Product shell** (Next.js) with the six sections of the plan: Overview,
  Documents, Finance, Planning, AI Investigation, Evaluation Lab. Every number is
  computed from the database; empty states say exactly what to load.
- **Tests against a real Postgres** plus web type checks and build, run in CI.

See [`docs/decisions.md`](docs/decisions.md) for the reasoning behind each choice.

## Phase 1 results (measured)

The full M5 dataset was loaded store by store in a 4-core, 3.9 GB Linux sandbox
with DuckDB capped at 1 GB, then recounted by independent code:

| Check | Series | Daily rows after pre-launch filter | Units |
|---|---|---|---|
| Independent Python recount | 30,490 | 46,881,677 | 66,927,173 |
| Parquet output (daily) | 30,490 | 46,881,677 | 66,927,173 |
| Postgres output (weekly, 6,719,161 rows) | 30,490 | | 66,927,173 |

- Rows quarantined: 0. Pre-launch days excluded: 12,299,413 (30,490 series x 1,941 days, minus loaded rows).
- Per-store load time: 35 to 46 seconds. Peak memory: 1.07 to 1.21 GB, flat across stores.
- Verified file fingerprints (SHA-256) for the M5 files used:
  - `calendar.csv` `568d0fe5f41790142379698732908e4e57432c1c6396f3f59fb880a9c2b54231`
  - `sell_prices.csv` `5c7cf045b1abbdc8d5007809c40b3682c5216075937f93e2cef01caddc4a30d9`
  - `sales_train_evaluation.csv` `c21a519596680feb86f27a9e62f6c8b583f8be60c2c195f080ae8ca2990af2b7`

Bugs found by running on real data, each with a regression test, are written up
in [`docs/decisions.md`](docs/decisions.md) (entries 14, 16, 17, 20).

### Phase 1 release checklist

| Check | Status |
|---|---|
| Every stored value traces to a source file version and loader code version | Done |
| Bad rows quarantined with reasons; format changes reject the batch | Done |
| Partial loads labeled partial everywhere | Done |
| Test data cannot be counted or stored as real data | Done, with tests |
| Ledger cannot be changed by the agent role (database-enforced) | Done, with tests |
| No hardcoded metrics in the UI | Done |
| CI runs backend tests, web type check, and web build | Done |
| Full real dataset processed within a fixed memory budget | Done (M5) |

## Phase 2a results: reconciliation (measured)

On a simulated ledger generated on real M5 sales and published KeHE terms
(1,040 invoices, 984 cash lines, 312 deductions; answer key hidden from the
engines by a database role). Details and caveats:
[`docs/phase2a_reconciliation.md`](docs/phase2a_reconciliation.md).

| | This engine | Baseline |
|---|---|---|
| Wrong automatic cash postings | **0 of 868** (95% CI 0.0% to 0.4%) | 5 of 876 (exact reference only) |
| Cash dollars posted correctly with no person | **89.5%** (90.2% before matches with a same-amount twin invoice went to a person, decision 72) | 88.4% |
| Cash lines left with no suggestion | **0** | 108 |
| Deductions on imperfect evidence (report region): invalid claims approved | **0 of 39** | |
| Valid claims disputed | 2 of 121 (calendar gaps the Phase 3 agent will read past) | |
| Recovered at 1 review a week | **$3,408.41 (all that unlimited reviews recover)** | $2,542.13 largest first, $214.14 oldest first |

Ledger generator 1.2 adds the two remittance patterns fix 5 handles: invoices paid net of a claim on the
same line, and claims taken twice. Scored in a side database (`make world-sidecar`) with the same
imperfect evidence as above, so the numbers compare like for like:

| Ledger 1.2 | This engine | Baseline |
|---|---|---|
| Short-pays explained on the remittance line | **33 of 33 posted automatically and right**, 0 wrong | |
| Wrong automatic cash postings | **0 of 861** | 10 of 868 |
| Cash dollars posted correctly with no person | **89.3%** | 87.0% |
| Held for a person because another open invoice has the same amount | 9 lines | |
| Duplicate claims (double-dips) rejected | **4 of 4**; each now lists the claim it repeats (decision 74; re-measure with `make real-run`) | |
| Valid claims disputed (report region) | 2 of 121, as in ledger 1.1 | |

The deduction checker is scored on deliberately imperfect evidence (missing
POS weeks, unscanned receipts, calendar typos), tuned on California stores
and reported on Texas and Wisconsin. The damage is an overlay decided by
business keys, so every machine gets the same damage and the same score
(ledger and damage fingerprints are printed to prove it).

```bash
make finance-world   # once per database, after make load-m5 (~20 s)
make reconcile       # cash application + deduction validation, as the engine role
make eval-recon      # replay both engines, score against the answer key, store the report
```

## Phase 3 so far: the investigation agent (measured)

A read-only agent goes through the engine's work and accepts, disputes with its arithmetic, or asks
the retailer for one named document. It sees only what a supplier really has (the damaged evidence,
invoices, terms, shelf prices), enforced by database grants, never the truth under the damage.
Designed on California; scored once on Texas and Wisconsin (report 28, investigator 1.1).

| Texas and Wisconsin, 170 claims | Agent | Engine alone |
|---|---|---|
| Valid claims disputed | **0 of 38** | 2 of 41 |
| Invalid claims approved | **0 of 119** | 0 of 119 |
| Disputes exact to the cent | **38 of 38** | |
| Claims left undecided | 13 named document requests (12 of those claims were valid) | 10 "needs evidence" |
| Cost | 1 real over-claim asked about instead of disputed (a slower dispute, not a lost one) | |

**Eight more held-out simulated ledgers** (report 37, `make agent-seeds`): the same frozen agent and engine on 8
simulated ledgers neither had seen, 2,946 claims, compared claim by claim.

| 8 held-out simulated ledgers, 2,946 claims | Agent | Engine alone |
|---|---|---|
| Valid claims disputed | **1 of 807** (0.12%, 95% CI 0.02 to 0.7%) | 24 of 833 (2.9%, 1.9 to 4.25%) |
| Invalid claims approved | 1 of 1,890 | 1 of 1,869 (the same claim) |
| Paired on the same claims | wrong where the engine was right: 1 | wrong where the agent was right: **24** |
| Exact McNemar test | **p = 0.000002** | |
| Cost | 5 real invalid claims asked about instead of disputed | |

All 24 engine false disputes became document requests, none an acceptance. The one claim both
approved and the agent's one false dispute are explained in decision 92; neither was tuned on, since
these simulated ledgers are now spent.

**Dispute and request letters** are drafted by a local model (qwen2.5-VL 7B through Ollama, no per-call
cost) and used only if two deterministic checks pass: every number and date must trace to the case,
and what the letter says about the dispute deadline must be true on the ledger date. Otherwise the
template letter is used and the case screen says why.

| 105 open dispute and request letters | Prompt 1.1 | Prompt 1.2 |
|---|---|---|
| Every number and date traceable | 105 of 105 | 105 of 105 |
| Deadline described truthfully | **93 of 105** (12 asked for action by a date already past) | **104 of 105** |
| Used as written | 93 | 104; the 1 failure falls back to the template |

Prompt 1.3 gives the model the one true deadline sentence to copy and rejects wording that echoes the
instructions: **105 of 105** letters pass all three checks.

Running live on the current ledger (`make letters-local`, model `ollama:qwen2.5vl:7b`, prompt 1.3.0,
letter-1.6.0's number-trace check): **135 of 135** open dispute and request letters passed every check,
none fell back to the template. The case screen shows which: "written by ollama:qwen2.5vl:7b" with every
number checked, or a named reason and the template, for every case, live.

**Reading deduction reasons** (addition 12). Free-text reasons decide which check runs; KeHE's IA code
covers shortages, late fees, and price differences alike. Generated from industry vocabulary with
abbreviations and keying errors; scored on phrase families no reader saw in training ("OTIF FINE" for a
late fee, "SWELL ALLOWANCE" for spoils). Generated text, not real remittances.

| Reader | Seen phrasings | Unseen set 1 (development) | **Unseen set 2** (written before any score, scored once) |
|---|---|---|---|
| Keyword rules | 84.8% | 26.5% | 27.6% (95% CI 24.6 to 30.8) |
| Character n-gram Naive Bayes | **100%** | 50.5% | 62.6% (59.2 to 65.9) |
| Local model qwen2.5-VL 7B, definitions only | 90.5% | 70.9% | 82.8% (80.0 to 85.2) |
| LoRA fine-tune of Qwen2.5-0.5B | 99.8% | 45.9% | not run: does not ship |
| **Hybrid: Naive Bayes when confident, else the 7B model** | **100%** | 72.9% | **85.2%** (82.6 to 87.5) |

The hybrid is the reader to use: perfect on familiar wording with no model call, and significantly
better than the 7B model on new wording. The intervals overlap, but paired on the same 800 phrasings
the hybrid was right where the 7B model was wrong 21 times and the reverse happened once (exact
McNemar p = 0.00001, `make codes-paired`). Its threshold was chosen
on unseen set 1; unseen set 2 was committed before any reader was scored on it. Set 2 is easier for
every reader (more of its words also appear in training), so compare readers within a column. The LoRA
fine-tune memorised the training phrasings (loss near zero by step 100 of 750) and is worse on unseen
wording than Naive Bayes; a 0.5B model lacks the domain knowledge the 7B model brings.

Both engine false disputes came from damaged records: a promotion missing from the calendar, and a
promotion end date keyed a week early. In both, the shelf price showed the promotion was running,
so the agent asked for the agreement instead of disputing. A price drop can stop a dispute; it can
never approve a claim. See [docs/phase3_agent.md](docs/phase3_agent.md).

### Retrieval, a collision fix, and a model-chosen agent loop (measured, decisions 123-127)

**Evidence retrieval** finds the record that decides a claim (a promotion, invoice, POS week, or
earlier claim) by searching text instead of joining on a foreign key that is missing or damaged. Hand-
rolled BM25 plus character n-gram fuzzy matching on a damaged invoice reference, both $0 and local.

| Texas and Wisconsin claims | Top-5 hit rate |
|---|---|
| Decisive record found, references undamaged | **99.2%** (121 of 122) |
| Decisive record found, reference itself damaged (typo, swap, missing prefix, blank) | **57.9%** (11 of 19) |
| Same, exact-match join only (today's agent) | 0% |
| Same, embeddings alone | 0% |

The "Evidence found" panel on each case (`web/app/investigation/[id]`) shows this same ranked,
kind-scoped search. See decisions 123-125.

**Closing an invoice-collision blind spot.** The engine's exact invoice match trusted whatever it
found; a corrupted reference occasionally landed on a different real invoice by coincidence, and the
engine computed a dispute's support from the wrong invoice. A consistency check (store, SKU, timing,
amount) now runs before anything is computed from a match. Shipped.

| 8 held-out simulated ledgers, 2,944 claims | Today's exact match | With the consistency check |
|---|---|---|
| False disputes (valid claims disputed) | 40/730 = 5.5% | **27/712 = 3.8%** |
| False approvals (invalid claims accepted) | 7/1,598 = 0.4% | 7/1,598 = 0.4%, unchanged |

Paired on the same claims, exact McNemar **p = 0.0002**: every claim the two methods disagreed on
favored the check, none favored today's engine. See decision 126.

**A model-chosen agent loop, tried and reported honestly as a loss.** In place of the fixed if/elif
playbook, a local model (`llama3.1:8b` through Ollama) picks which tool to call next, claim by claim,
under the same read-only guardrails and the same rule that a model never supplies a dollar figure.

| 2 held-out simulated ledgers, 349 claims not already valid | Today's playbook | Model-chosen loop |
|---|---|---|
| False disputes, of that method's own disputes | 0/176 = 0% | **4/78 = 5.1%**, worse |
| False approvals, of that method's own accepts | 0/6 | 0/6, tied |
| Mean tool calls per claim | 0 (fixed code) | 4.89 of a 5-step budget |

Every disagreement favored today's playbook. Reading the 4 wrong claims: 3 needed the specific check
that an overclaim past a promotion's recorded end is still valid if the shelf price stayed promotional
after it, and the model did not reliably make that two-hop inference from generic tool summaries. **Not
shipped**: `investigate()`'s default stays the fixed playbook. See decision 127.

**Entity reconciliation.** This project's own simulated ledger has exactly one retailer and one
distributor, so a disclosed, deterministic set of name and code variants (a typo, a legal suffix added
or dropped, a swapped word order, a transposed character) was built against a small directory of real,
publicly known retailer and distributor names and the real M5 product codes already in the database.
Four methods compared -- exact, normalized, character n-gram, and embeddings -- scored once on held-out
variants never used while choosing the method or its confidence threshold.

| Held-out variants | Precision | Auto-matched | Sent to a person |
|---|---|---|---|
| Retailer/distributor names (n=288), n-gram (shipped) | **100%** | 64.6% | 35.4% |
| Retailer/distributor names, exact match | n/a (0 accepted) | 0% | 100% |
| Product codes (n=900), n-gram (shipped) | **98.8%** | 53.8% | 45.6% |
| Product codes, exact match | 0% (0 of 3 accepted, all wrong) | 0.3% | 99.7% |

Character n-gram ships for both: on names it beats embeddings outright on the held-out set (64.6%
against 63.2%, both at 100% precision) with no model call needed; on codes it is the clear winner on
both precision and recall. Exact match is not shipped for either: on names it never matches disclosed
noise by construction, and on codes it is actively dangerous -- every one of its held-out auto-accepts
was confidently wrong, a single digit landing on a different real SKU. No method reaches 100%
precision on codes; that limit is reported, not threshold-tuned away. Shown on the Evaluation Lab page
with example "matched to" chips. Not yet wired into a live field: the one candidate in this project's
own pipeline, FATURA's extracted seller/buyer names, is unrelated template data, not a real retailer or
distributor name. See decision 129.

**Expected deductions from the plan -- tried, and honestly not shipped.** For each scan-back claim with a
real promotion on file, a $0 local forecast (SES, no training) estimates what the claim should be from
the promotion's terms, before any POS data or the claim itself exists; a claim far above the estimate is
flagged. Scored once against today's engine, unchanged, on 776 claims across 8 held-out simulated ledgers.

| 8 held-out simulated ledgers, 776 claims | Forecast-based flag |
|---|---|
| Valid claims wrongly flagged | **47.9%** (332/693) |
| Engine's own false-dispute rate, same claims, for comparison | 0.7% (5/693) |
| Precision | 10.75% (40/372) |
| Base rate of inflated claims (83 of 776), for comparison | 10.7% |
| Recall | 48.2% (40/83) |

Fails the pre-written criterion outright, on either reading: 47.9% of valid claims wrongly flagged against
the engine's own 0.7% is the direct, like-for-like comparison (both are a share of the same 693 valid
claims); precision and the false-dispute rate are not the same measure and should not be divided into each
other, but on its own terms the flag's precision (10.75%) is itself the tell -- it is statistically the
same as the base rate of inflated claims in this sample (10.7%), meaning the flag catches inflated claims
at almost exactly the rate blind guessing would. Checked for a bug before accepting the loss: the identical
flag logic against the engine's own real-POS number instead (descriptive only, not part of the ship
decision) scores 59% precision and 55% recall from the exact same join and margin code, ruling out a
shared plumbing problem.
Reading the actual false positives traced it to a specific, understood cause: several of the flagged
items have a run of zero-sale weeks right before the promotion starts, and the forecast's level decays
toward that zero and never recovers, so almost any real claim clears the margin -- SES is simply the
wrong local baseline for an intermittent-demand item, the same distinction this project's own Croston/SBA/
TSB family exists for (decision 103). **Not shipped**; shown on the Evaluation Lab page as a scored,
honest negative, with no "expected vs. claimed" bar and no "inflated before paid" card, since neither was
earned. See decision 130.

## Phase 4 so far: automatic posting only where it is earned (measured)

Addition 11. Like a new hire in accounts receivable: every match is checked at first, they post on their
own once enough checks come back clean, a manager keeps spot-checking, and mistakes put them back on full
checks. Each kind of automatic match is a lane. A lane posts with no person only when people's reviews of
its suggestions, for this engine version, put the 95% upper bound on its error rate under 1% (299 clean
reviews). Open lanes still send 1 in 5 to a person; a wrong posting a person reverses stops the lane; a new
engine version starts from zero. **Postgres enforces it** (migration 0021): the engine cannot post around
the gate, see which lines will be checked, or change the policy, and every policy change is audited.

The spot-check rate was chosen on the main simulated ledger by a rule written before any result (decision 94), then
scored once on 8 held-out simulated ledgers built for it (report 40). Each scenario is replayed 200 times with its own sample
and fault, because one replay is one roll of the dice. The reviewer is modelled as perfect.

| 8 held-out simulated ledgers, 7,019 lines the engine would post | Wrong postings, no gate | With the gate, typical (bad roll) |
|---|---|---|
| Healthy history | 0 | **0** (0) |
| A silent fault: 5% of the busiest lane turns wrong | 126 | **30** (49) |
| A silent fault: 20% turns wrong | 503 | **38** (56) |
| A bad release: new version, 10% wrong | 252 | **0** (0) |

The cost is real. With no gate, 89.5% of dollars post with no person on the main simulated ledger (and nothing checks that). With the gate,
44.7% do on healthy history across the held-out simulated ledgers (49.4% on the main simulated ledger), because each lane must first earn its 299 clean reviews: over a two-year
ledger, most of the human work is that earning, not the spot checks (on the main simulated ledger, raising the spot
check from 1% to 20% added about 100 reviews out of 868 lines). Two of the three lanes (explained short-pays,
one-keystroke typos) never see 299 lines in a ledger this size, so they stay fully checked; the evidence says
nothing about them yet, and the gate acts accordingly. A quiet 5% fault is still caught slowly at this
volume (all faulty lanes closed in 133 of 200 rolls, a median 71 lines after it starts): detection speed is
set by how many lines get checked, so at a real client's hundreds of lines a day the same fault closes the
lane in days. The budget counts lines, not dollars.

### Drift monitors: a smoke alarm on the inputs

Spot checks find a silent fault only after dozens of lines. Many faults show in the inputs first: a payer
quoting PO numbers instead of invoice numbers, a wave of short-pays, reasons worded in ways the reader has
never seen, a price war. Weekly, five signals that should hold steady whatever the business does
(reference format, how lines match, short-pays, whether the reason reader is sure, shelf-price drops) are
compared with the baseline, each value with an exact two-sample test. An open cash alarm sends every
would-be automatic posting to a person until someone clears it, with their name and what they checked;
the baseline then restarts after the change they accepted. The monitor role cannot clear alarms, post cash
or change policy.

Chosen on 8 development simulated ledgers by a rule written in advance (report 46), then scored once on 8 held-out simulated ledgers
(report 47). Each change was injected into the raw inputs and the real engine rerun on them, 80 rolls each.

| 8 held-out simulated ledgers | Result |
|---|---|
| False alarms on healthy history | **0** cash and **0** claims in about 9 ledger-years each; 2 on prices in 25 |
| Payer switches a quarter of lines to PO numbers | 80 of 80 caught, median 14 days (28 lines) |
| A wave of short-pays | 80 of 80, 21 days |
| Partial payments on 30% of lines | 77 of 80, 35 days |
| Half the reasons in wordings never seen | 76 of 80, 48 days |
| A price war on 30% of items | 80 of 80, at the first weekly check |

It passes its bar (95% caught within 120 days, at most one false alarm per stream per ledger-year) with two
changes at the edge (96% and 95%). It took four designs, and the first three are in the record: 1.0 alarmed in
one healthy cash week in four on held-out simulated ledgers; 1.1 rested on a wrong diagnosis and was no better; 1.2 fixed
the statistics (each value now tested exactly, the baseline treated as a sample) but missed the detection bar
on development simulated ledgers, so the scoring command refused to run. What changed in 1.3, all on development simulated ledgers:
signals that move with sales growth and promotion seasons (payment size, reason mix) moved to anomaly
detection, and the reference format kept its prefix, because invoice and PO numbers had looked identical. The
price false alarms come from the same real M5 weeks in every simulated ledger, so they are not independent, and the cash
and claim streams are generated and steadier than a real customer's: production will see more. See decisions
97 to 102.

### Many retailers at once: an ingestion load test (measured, decision 150)

Example: 20 simulated retailers each email 500 remittance advices and the bank sends 20 files with the matching
10,000 credits, all arriving at the same instant, with 200 advices and 2 bank files sent twice as a mail server or
bank would retry them. Afterwards SQL on the tables (not the loader's own answers) checks that every advice became
exactly one payment with its lines.

| Workers | Documents per minute | 95th percentile per document | Lost | Duplicates | Errors | Laptop CPU during run (mean / max) |
|---|---|---|---|---|---|---|
| **20 (scored run)** | **6,702** | **398 ms** | **0** | **0** | **0** | not recorded (harness 1.0.0) |
| 20 (repeat, only for CPU) | 6,803 | 484 ms | 0 | 0 | 0 | 82% / 100%, load 10.7 / 23.5 |
| 40 | 13,103 | 306 ms | 0 | 0 | 0 | 38% / 88%, load 4.0 / 4.4 |
| 80 | 11,232 | 520 ms | 0 | 0 | **3** | 38% / 76%, load 9.4 / 10.9 |
| 80, after fixing the advice race | 9,915 | 954 ms | 0 | 0 | 0 (1 bank re-send mislabelled) | 36% / 82%, load 3.9 / 4.5 |
| **80, after both fixes** (harness 1.2.0 also counts wrong answers) | **11,051** | **645 ms** | **0** | **0** | **0**, 0 wrong answers | 31% / 74%, load 8.6 / 10.2 |

- **What broke first:** at 80 workers, 3 re-sent advices returned an error (`UniqueViolation`) instead of "already
  loaded". The loader checked "is this file already here?" and then inserted it as two separate steps; when the
  original and its re-send reached two workers within milliseconds, both checks said no and the database's unique
  key refused the second insert. No document was lost or written twice: the constraint held. A second, quieter
  race in the same run: 2 re-sent bank files that arrived while the original was still loading were answered
  "previously rejected" instead of "already loaded" (wrong label, no data harm; the 20 and 40 worker runs had none).
- **Fixed, each with a test that failed first:** an advice is now inserted only if absent in one step, and a bank
  file re-sent while its first copy is still loading is answered "being loaded". 80 workers then passed every check,
  including a new one that every re-sent item gets the right answer. Each fix run is a separate labelled report.
- **Throughput stopped rising between 40 and 80 workers** (13,103 to 11,232 per minute). Postgres runs in a 2-CPU,
  4 GB Docker VM shared with another project's containers, so 80 connections mostly queue there.
- The slowest single document took up to 34 s at 80 workers (6 s at 20): waits for locks on the payment tables.
- CPU is the 1-minute load average and the sum of every process's CPU over 10 cores, sampled once a second. Both
  are smoothed averages, so for runs of 45 to 90 seconds they understate short peaks. Before each run the harness
  waited until no other heavy job was running (at 40 workers it waited 6 minutes).
- Run: `.venv/bin/python scripts/ingest_load.py --workers 20`; reports in `reports/ingest-load-*.json`.

### Live store features: what serving said is what training reads (measured, decision 151)

Example: on 2016-03-16 the latest known POS week is the week of 2016-03-07 (a week is known from its start + 9
days). Live serving that day reports store 2's units for that week and for its last 4 known weeks. A model trained
later "as of 2016-03-16" must read exactly those numbers, never the week of 2016-03-14, which arrives a week later.

- **Live:** each store-item week arrives as an event on a local Redpanda stream (Docker, opt-in). A consumer updates
  each store's features from the events in one transaction per batch and commits its stream position only after.
  Just before a store's next day of data, it copies the live row into history.
- **Training:** a separate SQL read recomputes the same features from the POS table for any store and day, using
  only weeks known by that day. It never reads the live tables.

| Check (62,400 events, 10 stores, 104 weeks, into a copy of the database) | Result |
|---|---|
| Live and history values equal to the training read for the same store and day | **1,040 of 1,040** |
| Training reads changed when every later week was inflated 1,000 times (rolled back) | **0 of 200** |
| POS table equal to the original, row for row | **62,400 rows, equal** |
| Whole stream replayed from the start | **0** events applied again, nothing changed |
| Seconds behind: publish to committed live feature | **0.039 s** p50, **0.065 s** p95, **0.177 s** max |

At 1,000 events a second (the rate tested, not the maximum) the consumer kept pace; laptop CPU 14% on average.
The same checks run in CI without a broker, including two negative controls: a training read that peeks one week
ahead, and a wrong live value, are both caught. Simulated POS data on real M5 sales; the existing demand forecaster
is not rewired to this read. Run: `make stream-setup stream-up live-features-run`.

### On-demand features: three sources in one call, the same as of any moment (measured, decision 153)

Example: on 2016-03-16 the forecaster asks for store CA_1. One call returns the warehouse's latest known week (from
Postgres), the live POS numbers (from the stream, decision 151) and California's public holidays for each of the
next 8 weeks (a free public API, cached for 24 hours, every answer saved with its fetch time). A training job asking
for CA_1 "as of" that moment gets the same numbers from separate code. The cash matcher gets the same call per
partner (bank holidays, next business day) as context for the reviewer; its decisions do not read it.

| Case | p50 | p95 |
|---|---|---|
| Normal, cache warm (2,000 calls) | 4.9 ms | 9.6 ms |
| API answers after 5 s (500 calls, all served stale) | 5.4 ms | 10.4 ms |
| API refuses connections (500 calls, all served stale) | 6.4 ms | 10.7 ms |

The call never waits more than 250 ms for the API. Found in #84 and fixed in decision 154: a down API was retried on
every call (614 failed calls per 500; now a backoff of 1 s doubling to 5 minutes: 2), and a new process with nothing
on file served no holidays on its first call (now it warms its cache at start and daily: first call fresh, 13 ms).
The holiday feature did not make the forecast better: held-out WRMSSE 0.8536 vs 0.8551, interval -0.0046 to
+0.0012; on holiday weeks of 4 earlier origins, interval -0.0051 to +0.0033. Not shipped. Run:
`make on-demand-latency on-demand-forecast`.

## Phase 5 so far: demand forecasting (measured, real data)

Real M5 sales as 30,490 item-store weekly series (52% smooth, 34% intermittent, 8% lumpy, 6% erratic),
forecast 8 weeks ahead. Rolling-origin backtests on 4 development origins, with the test weeks cut off in
code; the last 8 weeks (28 March to 22 May 2016) scored once, after the model and the rule for choosing it
were committed. Metric: M5's RMSSE, weighted by each series' dollar sales.

| Last 8 weeks, 30,490 series (scored once) | WRMSSE (lower is better) | Bias |
|---|---|---|
| Seasonal naive (same week last year) | 1.363 | -13.5% |
| Naive (last week) | 1.031 | -4.8% |
| Croston / SBA / TSB (intermittent-demand methods) | 0.917 / 0.920 / 0.898 | |
| Exponential smoothing, rate chosen per series | 0.894 | -3.5% |
| AutoARIMA / AutoETS / AutoTheta (`statsforecast`, 90.0% of series eligible) | 0.903 / 0.910 / 0.919 | |
| **Global LightGBM** (Tweedie; planned price, calendar, growth) | **0.855** | -3.5% |

LightGBM is 4.4% better than exponential smoothing (paired 95% bootstrap interval 3.6% to 5.2%), 4.7% better
than TSB, and 37% better than seasonal naive, and best in three of four demand classes (a combination edges it
on lumpy items). AutoARIMA, AutoETS, and AutoTheta joined the comparison in decision 128, scored once on the
same held-out weeks on the 90.0% of series with a complete recent history they need to fit at all (a series
with a gap gets no number from them, never a zero); LightGBM beat all three by 5.3% to 7.0%, a margin whose
confidence interval excludes zero in every case, so what ships did not change. Prophet (decision 132) was
scored the same way on a 3,000-series sample stratified by demand class: WRMSSE 1.264 against LightGBM's
0.863 on the same series (paired interval excludes zero), behind exponential smoothing too, so it is shown as a
comparison and not shipped. What the development origins
taught, before the test: per-series best-fit selection overfits (chosen on 24 weeks per series it lost to
using one method everywhere, 0.968 against 0.918); the gain over smoothing came from what a brand knows in
advance (its planned price and the calendar), not from the model alone; and the more elaborate selection
strategies were not proven better than one global model, so the simpler one ships. One function builds
features for training and forecasting, and tests prove no future sales reach a feature. Stated: M5's weekly
sell price stands in for a brand's promotion plan; Prophet was run on a sample, not all series; a small
under-forecast remains. See decisions 103, 128 and 132, and reports/forecast-1.1.0_test.json and
reports/prophet-1.0.0_test.json.

### Promotions: will a price cut pay back? (addition 10)

Before showing anyone a lift prediction, I tested whether one could be trusted. On 23,080 real M5 price cuts,
each compared with the same item at stores that did not cut that week (so holidays cancel), the typical cut
did nothing (median -2.3%, quartiles -51% and +78% for 10-15% cuts), and deep cuts mostly preceded zero sales
(clearances, stock-outs). The forecaster's price response predicted +13% where development cuts delivered
-8.7%. Scored once on the 167 cuts in the test weeks, by a rule committed first:

| Estimate of a cut's lift | Error on 167 unseen cuts |
|---|---|
| Assume no lift | 0.986 |
| Median of earlier cuts, same department and depth | 0.955 (not significantly better) |
| The ML forecaster | **1.035 (worse than assuming nothing)** |

So the Promotions page shows no lift prediction. It shows what a brand can trust: the break-even arithmetic
(at a 30% margin a 20% cut needs +200% units) drawn as a curve through every real controlled cut, and the
share of cuts like yours that cleared it (15% of 656 for 20% off at 30% margin in FOODS 3). Drag the cut and the
margin, tap a dot to simulate that item's next 8 weeks, tap weeks to promote them. Correlation in observational
price data is not a promotion response; a real one needs a brand's promotion calendar or an experiment.

### Lost sales: weeks the shelf was probably empty (addition 9)

A week an item is stocked, normally sells, and sells far less is usually an out-of-stock or phantom inventory.
Each stocked week gets a negative-binomial surprise score against the item's last 8 stocked weeks; the
threshold flags 1% of ordinary development weeks, fixed before scoring. Scored once on stock-outs planted in
the last 8 real M5 weeks:

| | Weeks flagged | Planted dollars caught |
|---|---|---|
| Zero-sales rule | 0.6% | 42.9% |
| **Negative binomial (shipped)** | **0.7%** | **50.9%** |

Items selling 1-3 a week: 0% caught, and no weekly test can do better, since their empty weeks are ordinary.
Over the last 52 weeks it flags 14,653 item-weeks, an estimated **$879K lost of $45.1M sold (2.0%)**. The Lost
sales page draws that as a store by week heat grid; tap a week for its items, an item for its flagged weeks.
It is an estimate: some flags are data problems, and weekly totals hide stock-outs shorter than a week.

### Impact: what deductions cost a brand like yours

The Impact page is a calculator a brand can try in ten seconds. Move annual gross sales and two rates, and it
shows what is deducted and what part of that is invalid, against the published ranges it came from: Inmar
(deductions are 5-15% of gross sales) and HighRadius (10-20% of revenue; 5-10% of deduction value invalid). A
$50M brand has $125K to $750K a year of invalid deductions at stake at Inmar's rates, $250K to $1M at
HighRadius's. Beside it sit this project's measured rates, as measurements, not multipliers. It claims no
company's revenue and no dollars recovered.

## Phase 2b so far: document intelligence (measured)

On FATURA (10,000 invoices, 50 layouts; 10 layouts held back and scored once):

| | Result |
|---|---|
| Answer key | 76,194 typed values, 0 unparsed, hidden from the engine role |
| Known layouts recognised, scan-like copies | **795 of 800**, 0 sent to a wrong layout |
| New layouts flagged as new, clean and scan-like | **4,000 of 4,000** |
| Tier 1 (OCR + rules), known layouts: precision / coverage | **99.2% / 99.1%** |
| Tier 1, never-seen layouts: precision / coverage | **98.1% / 84.0%** (seller names left to the models) |
| Full cascade on never-seen layouts: complete invoices with no human needed | **69.5%** of 210 (rule 1.4, round 5, scored once); all 90 invoices missing a required field sent to a person |
| Accepted values that were correct (round 5) | **3,662 of 3,666 (99.89%, CI 99.72-99.96%)**; $0.0044 per invoice |
| Rule 1.5 (accept names two models agree on) | **Rejected on evidence**: 728 of 732 right on development rounds, lower bound 98.6% below the 99.72% bar; the misses are the other party printed on the page (buyer vs bill-to), which a page check cannot catch (decision 73) |
| Fields a reviewer checks per invoice | 0.78 (was 0.98 under rule 1.3) |

On CORD (real photographed receipts, line items; rule frozen on validation, test scored once):

| | Result |
|---|---|
| Answer key | 998 receipts, 4,047 totals values, 2,570 line items; 2 duplicate photos dropped; labels add up on 947 of 986 |
| Receipts straight through (test) | **71 of 100** |
| Every amount right when accepted (test) | **65 of 71 (91.5%, 95% CI 83-96%)**; validation was 80 of 83 |
| Of the 6 wrong: | 1 hole in my check (fixed, untested on fresh data), 1 label error, 2 skipped payment lines, 2 answer-key gaps |

Details, rejected experiments, and caveats: [`docs/phase2b_documents.md`](docs/phase2b_documents.md).

## Data

All data comes from public sources, downloaded locally and never committed.

| Dataset | Used for | Origin |
|---|---|---|
| M5 (Walmart) | Forecasting | real |
| Corporacion Favorita | Forecasting, promotions | real |
| DocILE | Document AI, agent eval | real (gated, request form) |
| FATURA | Unseen-layout evaluation | template-generated |
| CUAD | Agreement clause extraction | real |
| Open Food Facts + USDA Branded Foods | Entity resolution ground truth (GTIN join) | real |
| dunnhumby Breakfast at the Frat, Complete Journey | Promotion analytics | real |
| KeHE deduction code prefixes | Deduction taxonomy | real, published |

**Known gap:** no public dataset links real remittances and deductions to real
invoices. Those events are generated on top of real documents, real sales, and
published deduction rules, labeled `real_anchored_generated`, and reported
separately.

## Quick start

Requirements: Python 3.10+, Docker (Colima or Docker Desktop), and for the UI Node 22
(pinned in `web/.nvmrc`; `make web` switches to it automatically if nvm is installed).
Run each line on its own; every command checks its prerequisites and says what to fix.

```bash
make setup        # creates .venv, installs packages, creates .env
make db           # starts Docker (Colima) if stopped, starts Postgres, applies migrations
make doctor       # checks everything and prints the exact fix for anything missing
```

Load real M5 (after reading the Kaggle terms):

```bash
echo "m5: true" >> data/license_acceptance.yaml
make download DATASET=m5    # ~50 MB, extracts the 3 files used
make load-m5                # one store at a time (~40s each); re-run resumes where it stopped
```

Each store writes a temporary file of about 250 MB while it loads.

Run the app (two terminals) and the tests:

```bash
make api          # http://localhost:8100/api/health
make web          # http://localhost:3100
make test
```

Ports default to 3100 (UI) and 8100 (API) because 3000 and 8000 are often taken,
for example by Grafana. Change them in `.env` (`CPGOS_WEB_PORT`, `CPGOS_API_PORT`);
`make web` and `make api` refuse to start on a busy port and name the program using it.

All Python commands run through the project's own `.venv`, so a conda or system
Python in your shell can't be picked up by accident. `make help` lists everything.

## Deductions API in Rails and Snowflake

[`deductions-api/`](deductions-api/README.md) is a Rails service over the 312 generated deduction claims:
aging, totals by store or code, and repeat offenders, read from SQLite or Snowflake with the same SQL.
`bin/rails snowflake:parity` checks that both warehouses give identical answers.

## Limitations (current)

- No learned models or agents yet: reconciliation is rules plus evidence, by
  design, so later model and agent work has a measured baseline to beat.
- Payments and deductions are generated (labeled `real_anchored_generated`);
  no public dataset links real remittances to real invoices.
- Several dataset licenses are flagged `license_verified: false` in the registry
  and must be read before use.

</details>
