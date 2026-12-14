# CPG Intelligence OS and Confido: what they do, what the roles ask, what this project adds

Independent analysis, November 2026. Every fact below is from a public source linked at the end. Estimates are
labelled as estimates and show their inputs. Nothing here is Confido's internal data.

## 1. What Confido is today (public facts)

- **What it sells:** "the AI operating system that runs cash application, deductions, trade and planning in one
  place for CPG brands." Ten modules: cash application, deduction management, auto-disputes, trade promotion
  management, sales forecasting, demand planning, supply planning, sales analytics, plus foodservice (planned).
- **Scale:** 250+ brands (divisions of Unilever, Mars and Nestlé; OLIPOP, Simple Mills, Daisy, Feastables, DUDE
  Wipes), "$30B+" of retail sales planned on the platform, 5x year-on-year growth in 2025.
- **Funding:** $55M Series B led by Insight Partners, $77M raised in total. Stated uses: "agentic, zero-click
  workflows" (agents that chase backup, file disputes and re-plan against new forecasts), the planning cycle,
  foodservice, and hiring.
- **Strategy in the CEO's words:** "one system where the sales forecast, the trade spend, the deductions, and the
  supply plan all agree."
- **How it makes money:** quoted per brand on annual retail revenue and integration scope; modules bought singly
  or as a suite. So revenue grows when a brand buys more modules, renews, or grows, and when new brands sign.
- **What it claims for customers:** 99% extraction accuracy and 85% less time on cash application; 85% less time on
  deductions; 3x faster dispute resolution; Feastables recovered "close to $500,000" of invalid and duplicate
  charges; Rebel Creamery flagged "over $100,000" of duplicates; DUDE Wipes a "$300k headcount saving".
- **Production stack (from the MLOps posting):** Python, Ruby/Rails, AWS, Terraform, Kubernetes, GitHub Actions,
  Snowflake, Aurora/RDS, Redis, Kafka; model quality measured "through online evals and human-in-the-loop review,
  not just uptime."

## 2. What the two roles ask, line by line, and where the project stands (re-read 2026-11-25)

Both postings share the same five responsibilities; they differ in seniority. Applied AI/ML Engineer: 3+ years
applied ML with production systems, STEM master's, $200K to $250K. Senior ML/AI Engineer: 5+ years applied ML
(its skills box also says 6+ years of production software engineering), $250K to $300K. Both are in-office in
New York with relocation.

| Responsibility (both postings) | Evidence in this project | Score | What would close the gap |
|---|---|---|---|
| LLM systems turning messy financial documents into typed, validated data | Three-reader invoice cascade (OCR, on-premises and hosted vision models), confidence routing, human review, a regression gate that replays every correction; 99.89% of accepted values right on held-out layouts | 9/10 | More layouts (dozens today, hundreds in production) |
| Agentic workflows over fragmented systems, with eval harnesses and guardrails | Investigation agent with database-enforced roles (it cannot change a ledger value); hybrid BM25 + character n-gram fuzzy retrieval over promotion, POS, and invoice evidence, shipped as the production path when an exact key doesn't match (57.9% of damaged invoice references found vs. 0% by exact match, decisions 123-125); an invoice-consistency check that cut false disputes 5.5% to 3.8% on fresh held-out worlds (exact paired test, p = 0.0002, decision 126); a model-chosen tool loop built and scored on fresh worlds against the fixed playbook, and honestly not shipped because it disputed more valid claims, not fewer (decision 127); error budget and drift alarms | 9/10 | Give the model loop the one specific cross-reference decision 127 found it was missing, then re-score |
| Forecasting thousands of intermittent series; classical and boosted; rolling-origin backtests | 30,490 real M5 series; SES, Croston, SBA, TSB, LightGBM, AutoARIMA/AutoETS/AutoTheta (decision 128), and Prophet on a stratified 3,000-series sample (decision 132, lost to LightGBM by 32%); 4 rolling origins; 4.4% lower WRMSSE than smoothing on test weeks scored once; calibrated 80% ranges (79.5%) | 9/10 | Hierarchy reconciliation |
| Baselining, outlier and anomaly detection, entity reconciliation, heterogeneous ingestion | Lost-sales detector (negative binomial, 50.9% of test stock-out value at a 0.7% flag rate); drift monitors with exact tests; cash matching; four real datasets with contracts and quarantine; fuzzy entity reconciliation of retailer/distributor names and product codes, scored once on held-out variants (decision 129); dbt staging and mart models over the ledger with 107 tests in CI, run as a role that cannot read verified labels (decision 134); a store-wide gap gate for lost sales, asked for by a tester, scored once on new seeds and not shipped because the real data has no such gap (decision 140) | 9/10 | Wire the shipped matcher into a live field once one exists in this project's own pipeline |
| Eval datasets, benchmarks and monitoring for systems without one right answer | Rules written before scoring, held-out data scored once, paired tests, CI, error budget enforced by the database; a model-chosen agent loop scored and correctly not shipped when it measured worse (decision 127); a forecast-based inflated-claim flag scored and correctly not shipped, checked for a bug (not one) before accepting the loss (decision 130); every model call traced (self-hosted Phoenix) and an outside LLM judge measured against our own number check on planted errors, reported under the registered rule and an added check side by side (decision 135); an outside tester's report traced finding by finding and fixed in four PRs, including a real counting bug (65 shown, 4 true) and a letter error the number check could not see (decisions 136-140); traces optionally to LangSmith (decision 141) | 10/10 | Strongest part |
| Required: evaluation habits, leakage and train/serve skew | Leakage tests; one feature function for training and serving (tested) | 10/10 | |
| Required: product sense, simpler wins | Smoothing kept where it wins; LoRA rejected (45.9% on unseen wording); promotion model not shipped because it lost to a no-lift baseline; a model-chosen agent loop not shipped because it disputed more valid claims (decision 127); an expected-deductions flag not shipped because it wrongly flagged half of valid claims (decision 130) | 10/10 | |
| Nice to have: RAG or retrieval in production | Hybrid BM25 + character n-gram fuzzy matching over promotion, POS, and invoice records, shipped as the production path for an invoice reference that doesn't match exactly, measured on a held-out reference-damage set (decisions 123-125) | 8/10 | Retrieval over literal contract and backup documents, not only structured records rendered as text |
| Nice to have: startup pace | Shipped solo, with CI, a public copy, and a decision log past 140 entries; an outside tester's report turned into four merged fix PRs within a day | 8/10 | |

**Honest overall.** For the Applied AI/ML Engineer role the project covers every responsibility. The two gaps
named in the last review are both closed with measured, honest results, not claims: retrieval is shipped and
measured (decisions 123-125), and a model-chosen agent loop was built, scored on fresh worlds against today's
fixed playbook, and correctly not shipped because it measured worse, not merely not-better (decision 127) --
exactly the evaluation discipline the role asks for. AutoARIMA, AutoETS, and AutoTheta joined the forecasting
backtest the same way (decision 128): all three were scored once on the held-out final 8 weeks and LightGBM beat
every one of them, by a margin whose confidence interval excludes zero, so what ships did not change -- another
honest result, not a claim. Entity reconciliation (decision 129) closes the fourth planned gap the same way:
character n-gram matching of retailer/distributor names and product codes against a held-out variant set, with the
one real limit stated plainly rather than hidden -- no method reaches 100% precision on product codes, because a
single-digit typo of one real SKU can land on a different real SKU. An expected-deductions pre-flag (decision 130)
was scored the same way and honestly lost -- checked for a bug before the loss was accepted, since the identical
logic against the engine's own real-POS number scored well, pointing to the forecast itself, not the plumbing.
Decisions 132-141 added Prophet (scored on a stratified sample, lost to LightGBM by 32%), dbt models tested in CI
under a read-only role, tracing of every model call, and an outside LLM judge measured against the project's own
number check on planted errors (the number check stays the gate; the judge is advisory at best). The first outside
tester's report was answered finding by finding: four fix PRs, one real counting bug, one letter error a number
check could not see, and one hypothesis (store-wide zero weeks) tested on new seeds and found not to hold. The
scores above did not change; what changed is how much of each one is measured rather than claimed.
For the Senior role the project shows the skills, but no project can supply the years
of production experience the posting requires; present it as evidence of senior-level judgement and apply to
both, leading with the Applied role.

## 3. What would add the most value for a Confido customer, and why

Ranked by measured or sourced customer value, and by how directly each maps to a Confido module and to the
company's stated roadmap.

1. **Anomaly detection on real sales: find lost sales.** A week an item is on the shelf, normally sells, and
   sells nothing is usually an out-of-stock or a phantom-inventory problem. On M5 this can be measured on real
   data: flag such runs, estimate the units lost from the forecaster, and score the detector on injected
   anomalies it never saw, then on the real flags by how often they match a price-and-stock pattern. Maps to the
   demand-planning module and to Founding Staff project 4.
2. **Connected plan: expected deductions before they arrive -- tried, and reported honestly as a loss.**
   From the promotion calendar and a $0 local forecast, predict what each scan-back claim should be before
   any POS data or the claim itself exists; flag a claim far above its expectation. Scored once against
   today's engine on 776 claims across 8 held-out simulated ledgers: it wrongly flagged 47.9% of genuinely
   valid claims against the engine's own 0.7% false-dispute rate -- the like-for-like comparison, both a
   share of the same valid claims. Its precision (10.75%) is a different measure and should not be divided
   against the false-dispute rate, but is itself damning: statistically the same as the base rate of
   inflated claims in the sample (10.7%), so no lift over guessing. Checked for a bug before accepting the
   loss -- the identical logic against the engine's own real-POS number scores well (59% precision), ruling
   out a shared plumbing problem; the forecast itself (SES, a plain local baseline with no promotion
   awareness) is the specific weak point, shown concretely on real examples (decision 130). Not shipped;
   shown as a scored, honest negative on the Evaluation Lab page
   only, not wired into any claim or Today-page UI.
3. **Retrieval and a model-chosen agent loop for disputes -- tried, and reported honestly either way.**
   Evidence retrieval (hybrid BM25 + fuzzy matching over promotion, POS, and invoice records) is shipped as the
   production path when a key doesn't match exactly, and measured: 57.9% of damaged invoice references found
   against 0% by exact match (decisions 123-125). A model-chosen tool loop -- the model picks which tool to
   call next (promotions, pos, invoice, earlier claims, retrieval) instead of a fixed playbook -- was built and
   scored against today's agent on fresh, unseen claims; it disputed more valid claims, not fewer, so it was
   not shipped (decision 127). Maps to Auto-Disputes and to "zero-click"; the honest result is the point, not a
   forced win.
4. **An impact model, inside the app.** A brand enters its annual gross sales; the page multiplies by sourced
   industry ranges and by this project's measured rates, and shows dollars and hours as ranges, with every input
   adjustable and every source linked.
5. **Ship it: a container and a hosted demo,** deployed by GitHub Actions, so anyone can open it.

## 4. How the impact model works (and what it will not claim)

For a brand with annual gross sales S:

- Deductions taken = S x d, where d is 5% to 15% of gross sales (Inmar) or 10% to 20% of revenue (HighRadius).
- Invalid share of deduction value = v, 5% to 10% (HighRadius).
- Recoverable dollars at stake = S x d x v. For S = $50M: $50M x 5% x 5% = $125K at the low end, to
  $50M x 15% x 10% = $750K at the high end, per year.
- What this project's engine and agent change is measured, not assumed: closing one blind spot in the engine's
  invoice match (decision 126) took false disputes of valid claims from 5.5% to 3.8% on 8 unseen worlds (p =
  0.0002), with false approvals unchanged, and evidence retrieval (decisions 123-125) now surfaces the record
  that actually decides a claim 57.9% of the time in the top 5, including when that record itself is damaged.
  The model will apply only measured rates.
- Analyst time: HighRadius reports about 20 deductions resolved per analyst per day; the share of work the system
  settles with no person is measured per module (for example 88.2% of payment lines posted with no person, 0 wrong).

It will not claim Confido revenue, Confido margins, or any customer's results. It shows a brand what its own
numbers would look like, as a range, with the arithmetic visible.

## 5. A note on the numbers

Industry deduction benchmarks are mostly published by vendors (HighRadius, Inmar) and disagree with each other;
that is why the model uses ranges and names the source of each one. Confido's own customer metrics are its
marketing claims; they are quoted as such, not verified.

## Sources

- Confido, "Confido Raises $55M Series B": https://www.confidotech.com/blogs/confido-raises-55m-series-b-to-scale-the-ai-operating-system-for-cpg-brands
- Confido, product and pricing summary: https://www.confidotech.com/llms.txt
- Confido, Deduction Management: https://www.confidotech.com/products/deduction-management
- Applied AI/ML Engineer posting: https://www.builtinboston.com/job/applied-ai-ml-engineer/10695861
- Senior ML/AI Engineer posting: https://builtin.com/job/senior-ml-ai-engineer/9275582
- Founding Staff ML/AI Engineer posting (Y Combinator): https://www.ycombinator.com/companies/confido/jobs/8Bspwx4-founding-staff-ml-ai-engineer
- Senior ML Ops Engineer posting (Y Combinator): https://www.ycombinator.com/companies/confido/jobs/y9OiAc1-senior-ml-ops-engineer
- HighRadius, "Deductions Metrics that Matter": https://www.highradius.com/insights/finsider/deduction-metrics-enterprises/
- Inmar, "The Hidden Cost of CPG Chargebacks": https://www.inmar.com/blog/insights/martech/hidden-cost-cpg-chargebacks-what-manufacturers-overlook
