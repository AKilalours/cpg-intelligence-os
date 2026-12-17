# CPG Intelligence OS: results on one page

An AI operating layer for a consumer-goods brand's back office: it reads invoices, matches retailer payments,
investigates deductions, forecasts demand, and finds lost sales. Built solo by Akila Lourdes Miriyala Francis on
public data (Walmart M5 sales, FATURA invoices, CORD receipts). Not affiliated with any company.

**Click around:** https://akilalours.github.io/cpg-intelligence-os/

**Rule behind every number:** the method is fixed and written down first, then scored once on data it never saw,
with the uncertainty shown. Where a model lost, it was not shipped, and the page says so.

| What it does | Measured on unseen data | Compared with |
|---|---|---|
| Reads invoice fields | **99.89%** of values it accepted were right (3,662 of 3,666); 69.5% of invoices needed no person | A regression gate replays every human correction on each new rule |
| Matches retailer payments to invoices | **88.2%** posted with no person, **0 wrong** (868 of 984 lines) | The rest go to a person, ranked by money at risk |
| Investigates deduction claims (agent) | Wrongly disputed **1** valid claim | The rules engine wrongly disputed **24**, same claims, 8 held-out simulated ledgers (p = 2e-6) |
| Finds the record that decides a claim (retrieval) | **99.2%** top-5 hit rate (121 of 122); **57.9%** (11 of 19) even when the reference itself is damaged | Exact-match join alone: **0%** on damaged references; embeddings alone: 4.5% |
| Catches a deduction matched to the wrong invoice | False disputes of valid claims: **3.8%**, down from 5.5% | Same claims, 8 held-out simulated ledgers, false approvals unchanged (p = 0.0002) |
| Stops automation when it starts failing (error budget) | A silent 5% fault: **30** wrong postings | **126** with no gate; a bad release: **0** against 252 |
| Watches its inputs for drift | **98%** of injected changes caught (393 of 400), 0 false alarms on cash and claims | 8 held-out simulated ledgers, exact statistical tests |
| Forecasts demand, 30,490 real series | **4.4%** lower error (WRMSSE 0.855) | Exponential smoothing 0.894; the 80% ranges held 79.5% of real weeks |
| ARIMA-family baselines in the same backtest | **Not shipped**: LightGBM beat AutoARIMA, AutoETS, and AutoTheta by 5.3% to 7.0% | Paired bootstrap, same held-out series, confidence interval excludes zero |
| Analytics models over the ledger (dbt) | **16** models, **107** tests pass on the real database; the deduction mart agrees with the review queue on **312 of 312** cases | Runs as a role that cannot read verified labels or write the ledger; a test caught -$38K of mislabelled "unmatched" cash while building |
| Outside judge vs our number check (planted errors in real letters) | Number check: **60/60** invented numbers, 0 false alarms; judge (registered rule): 1/60 | Judge, any sentence below 0.5: 65% of invented claims the number check cannot see, but 11.7% false alarms on real letters |
| Tracing every model call | One span per call (model, build, tokens, latency, replayed) under a span with the verification result | Self-hosted Phoenix, off unless enabled; checked end to end. LangSmith also, only when a key is set (decision 141) |
| First outside tester's report (issue #50) | Every finding traced to its cause; fixed in #51, #53, #54, #56 | "Agent and engine differ" 65 → 4 (61 were agreement); a letter that called the whole claim "disputed" now refused (letter 1.7.0); two cash totals reconciled to the cent |
| Lost sales: store-wide gap gate (tester's question) | **Not shipped**: hid 0 of 89,245 planted stock-outs (new seeds 3-10), removed nothing | No real store-wide gap in 52 weeks (lowest 69% of usual); the tester's week sold 118% of usual |
| Spend ledger accuracy | A test had written 220 fake rows ($0.704) into the real budget ledger; removed after a backup | Tests now get their own ledger, and the run fails if the real one changes (#55) |
| Prophet in the same backtest (3,000 series stratified by demand class) | **Not shipped**: WRMSSE 1.264 vs LightGBM's 0.863 on the same series | Paired 95% interval excludes zero; Prophet also behind exponential smoothing (0.909) |
| Finds lost sales (likely empty shelves) | **50.9%** of planted lost dollars caught, flagging 0.7% of real weeks | Est. **$879K** lost of $45.1M sold over 52 real weeks |
| Reads deduction reason codes | **85.3%** right on wordings no reader trained on (682 of 800) | Hybrid: small classifier when confident, local 7B model otherwise |
| Matches a messy retailer/distributor name to its canonical record | **100%** precision, **64.6%** auto-matched, rest sent to a person | Exact match: 0% auto-matched; embeddings: same accuracy, more review load |
| Matches a messy product code to its canonical SKU | **98.8%** precision, **53.8%** auto-matched | Exact match: confidently wrong on 3 of 3 it accepted (digit collisions) |

**Load:** 20 retailers x 500 emailed advices arriving at one instant on a laptop: 6,702 documents per minute, 95th percentile 398 ms per document, 0 lost, 0 duplicates. First to break: at 80 workers a check-then-insert race on re-sent advices returned 3 errors (the unique key kept 0 duplicates) and 2 re-sent bank files were mislabelled "previously rejected"; both fixed, each with a test, and 80 workers then passed with 0 errors and 0 wrong answers; throughput peaked at 40 workers (13,103 per minute). Decision 150.

**Live features:** per-store features updated from a local Redpanda stream equal the as-of training read for the same moment in 1,040 of 1,040 cases, no future week moved a training read (0 of 200), and live features ran 0.065 s behind at the 95th percentile at 1,000 events a second on a laptop. Decision 151.

**On-demand features:** one call collects warehouse history, the live stream features and US public holidays from a free public API; served values equal the as-of training read for the same moment on every replayed day; the full call takes 4.9 ms p50 and 9.6 ms p95, and with the API hanging or down it serves the last saved holidays marked stale at 10.4 to 10.7 ms p95. The holiday feature did **not** improve the forecast (held-out difference -0.0015, interval -0.0046 to +0.0012; holiday weeks -0.0007, interval includes zero), so it was not shipped. Decision 153. After the follow-up (decision 154), a down API costs 2 failed calls per 500 instead of 614 (backoff 1 s doubling to 5 minutes), and a new process warms its cache at start and daily, so its first call served fresh holidays in 13 ms instead of none.

**Four honest negatives, kept on purpose:**
- Predicting promotion lift: on 167 real price cuts the ML model's error (1.035) was worse than assuming no lift
  (0.986). The Promotions page shows break-even arithmetic and real evidence instead of a prediction.
- Fine-tuning a 0.5B model with LoRA: 99.8% on seen wording, 45.9% on unseen wording. Not shipped.
- A local model choosing its own next tool instead of today's fixed playbook: wrongly disputed valid claims
  5.1% of the time against 0% for the fixed playbook, same unseen claims, 2 held-out simulated ledgers. Not shipped; the
  fixed playbook stays the default.
- A forecast-based flag for inflated scan-back claims, checked before the promotion's own POS data exists:
  wrongly flagged 47.9% of genuinely valid claims against the engine's own 0.7%, on 776 claims across 8
  held-out simulated ledgers. Its precision (10.75%) is statistically the same as the base rate of inflated
  claims in the sample (10.7%): no lift over guessing. Checked for a bug first -- the identical logic
  against real POS instead of the forecast scored 59% precision, so the join and the margin were sound; the
  forecast itself (a plain local baseline with no promotion awareness) was the problem. Not shipped; shown
  on the Evaluation Lab page as a scored negative, not wired into any claim or Today-page UI.

**What a brand gets out of it (Impact page):** a $50M brand loses $125K to $750K a year to invalid deductions at
Inmar's published rates, $250K to $1M at HighRadius's. The calculator shows the arithmetic and links the sources;
it claims no recovered dollars.

**Engineering:** Postgres with database-enforced roles (the agent cannot change a ledger value), FastAPI, Next.js,
LightGBM, local models through Ollama, a paid-model budget cap, 560+ tests in CI, a free public showcase published
by GitHub Actions. Every design choice and its evidence: [docs/decisions.md](decisions.md).

**Next:** a demand-class-aware forecast (Croston or SBA for intermittent series, the same split the shipped
forecaster already makes) in place of the plain local baseline that lost decision 130, scored once on a fresh
seed range never used here.
