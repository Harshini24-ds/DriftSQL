# Month 4 core handoff

Date: December 5, 2026. Month 4 checkpoint branch: `codex/month4-member2`, based on Month 3 commit `4df13d250f6789dabd66b3cd4f05c84d3bed4bc3`. The user authorized a local Month 4 commit, a fast-forward of local `develop` and creation of `codex/month5-member` before Month 5 implementation. The agreed remote-publication order remains latest Month 3 first, then Month 4; publication is separate from this local checkpoint.

## Acceptance status

The supported Month 4 core gate has passed: an Olist question can pass through QIM, retrieval, EEVA, explicit join planning, actual pinned SQLCoder generation, full SQL/live checks and bounded read-only execution, with the lifecycle visible in Streamlit. Clarification and both precheck and evidence-level rejection paths have been checked. This acceptance covers the bounded profile below. Formal held-out research execution is not ready until the evaluation prerequisites are completed.

| Blueprint task | Implemented behavior and verification |
| --- | --- |
| JOIN-001 | Evidence-backed relationship graph; direct, multi-hop and composite-key planning; missing/ambiguous route tests; live two- and three-table queries. |
| GEN-001 | Bundle-only, versioned SQL generation using the actual pinned local provider; raw prompts/completions and model identity recorded; no generator call after rejection. |
| VAL-001 | PostgreSQL AST and statement/function allowlists; tests block DDL, DML, multi-statements and unsupported constructs. |
| VAL-002 | Physical identifier/CTE lineage, exact join keys, requested filters, projections, aggregates/grouping and row-grain checks; successful live paths and negative tests. |
| VAL-003 | Live permission/catalog recheck and read-only EXPLAIN; restricted-role integration tests and an actual EEVA permission denial. |
| CORR-001 | At most two SQL repairs, same intent/evidence/plan/settings, full revalidation and no-progress stops. Explicit record-count derivations preserve the original model response and consume the same repair budget. |
| EXEC-001 | Fresh live validation before execution; read-only runtime role/transaction, rollback, query/lock/fetch deadlines and row/byte caps. Live bounded results and integration tests passed. |
| UI-001 | Streamlit displays intent/evidence, G/C/R stages, joins, SQL/repair diagnostics, results and trace links. The live projection clarification returned through EEVA before generation. |
| AUDIT-001 (SHOULD) | Local immutable stage artifacts, actual model request/completion records and parent/root trace links; credentials excluded from traces. |

The blueprint's optional API endpoint and hosted company authentication are not part of this local interface acceptance.

## Test evidence

- Full suite, run by the user in the activated project terminal: **1,024 passed in 38.75 seconds**, including the PostgreSQL adapter, permission and Month 2 integration modules. This is the user's supplied terminal summary; an agent-run full-suite JUnit report is not claimed.
- Latest agent-run offline suite: **1,007 passed in 13.31 seconds**. The three interactive PostgreSQL modules were excluded from that run. Native Streamlit AppTest checks use explicitly labelled model/database fixtures.
- Test counts and the development examples below are engineering acceptance evidence. They are not decision accuracy, execution accuracy, Macro-F1 or paper-result measurements.

## Verified live examples

Artifact links below refer to local saved runs under experiments/results; those results are separate from source publication.

| Case | Outcome | SQL model calls / repairs | Database query time | Total request time |
| --- | --- | --- | --- | --- |
| Orders per customer: [6f24b111](../experiments/results/month4_ui/6f24b111de024358a5b2722dcae0ce5c/result.json) | GENERATE, both validations PASS, EXECUTED; 10 rows, truncated | 1 / 1 recorded count correction | 294.05 ms | 128.85 s |
| Order items per customer: [c5704653](../experiments/results/month4_ui/c57046532a304808896b134369a4532f/result.json) | Two relationship edges; GENERATE, both validations PASS, EXECUTED; 10 rows, truncated | 1 / 0 | 925.95 ms | 190.26 s |
| Show order items, after selecting order_id and price: [87dac960](../experiments/results/month4_ui/87dac96020d94dbbb38dd5d5a91738fb/result.json) | One clarification cycle; GENERATE, both validations PASS, EXECUTED; 10 rows, truncated | 1 / 0 | 49.95 ms | 93.61 s for continuation |

The projection request began at [6c873bc5](../experiments/results/month4_ui/6c873bc5280540e6a7ae13fa7fc1e1cc/result.json) with CLARIFY and zero SQL model calls. Its continuation retained the request identity, retrieved fresh evidence and obtained GENERATE before the model call.

Two rejection paths are separately verified:

- [Unsupported Delete orders](../experiments/results/month4_ui/3bcadfa274d74655993e49daca13055c/result.json): REJECTED at QIM_PRECHECK with UNSUPPORTED_OPERATION. EEVA was not evaluated; SQL model calls were zero and no query executed.
- [Restricted-role average price](../experiments/results/month4_requests/45898b92170d4e0b9d2733e64c627721/result.json): the live catalog/permission request under driftsql_orders_limited passed QIM precheck and reached EEVA REJECT with PERMISSION_DENIED. SQL model calls were zero and no generated query executed. Unsupported-precheck rejects must remain separate from EEVA three-class metrics.

Earlier live single-table count, average-price and delivered-order row runs are recorded in [MONTH4_PROGRESS.md](MONTH4_PROGRESS.md). Existing failures and timeouts remain preserved alongside successful retries.

## Current local configuration

- UI: <http://127.0.0.1:8502>. See [MONTH4_UI.md](MONTH4_UI.md) for launch instructions, private password entry and clarification controls. The old listener on 8501 retained earlier imported modules; use the updated port.
- SQL provider: `hf.co/defog/sqlcoder-7b-2:Q5_K_M`, digest `8412599a099c0921865df7fb55f970d4345ca32a8271c63ca207b06aa5dedc2c`; temperature 0, seed 42, context 8192, maximum output 512 tokens.
- SQL HTTP timeout: 300 seconds, with no automatic inference retry. The exact earlier timed-out three-table prompt completed in a development replay in 209.06 seconds under this bound. Raising the timeout does not accelerate inference.
- QIM: existing hybrid fast path plus optional pinned local interpreter; its configured timeout remains 90 seconds, with a 180-second maximum. No larger SQL timeout is inherited by QIM.
- Validator: postgres-ast-validator-v4. SQL corrections: at most two attempts, including deterministic record-count corrections. Clarification: at most two cycles with the existing no-progress/exhaustion guards.
- Default executor caps: 5 seconds, 500 rows and 1 MB retained JSON. UI examples above used a ten-row cap. SQL AST LIMIT/OFFSET remains outside the intent contract; the trusted executor applies the result cap.

These are development configuration records. The SQLCoder development configuration differs from the model named in the historical paper and does not reproduce its reported metrics.

## Supported scope and open limits

Supported execution uses the approved Olist evidence, explicit strict relationship keys, explicit row projections or supported direct aggregates, preserved conjunctive filters and the documented PostgreSQL AST profile. Richer analytical intents, arbitrary SQL, windows, set operations, preaggregated/computed CTEs and unrepresented language constraints remain outside the enabled profile and must stop or clarify.

Non-strict geolocation/category-translation lookups remain blocked until an approved strategy specifies cardinality, deduplication and coverage semantics. Missing or ambiguous paths are not guessed. This boundary is retained in the core handoff rather than enabling an unsupported join.

The demonstrated customer-grouping requests use customer_id. Repeat-shopper analysis using customer_unique_id requires an explicit supported business interpretation; the examples do not establish that the two identifiers have the same meaning.

The local UI uses trusted local principal/runtime-role configuration. Hosted authentication, company data connectors and additional hosted model providers require separate implementation and verification. CPU inference latency remains material, as the measured examples show. Passing these cases does not establish unrestricted natural-language correctness.

## Next: Month 5 evaluation entry work

1. Implement experiments/b5_b6.py and its shared-configuration assertions. Both modes must start from the same prepared INITIAL EvidenceSnapshot after common format/access handling. B5 must bypass EEVA while preserving its baseline evidence; B6 uses actual EEVA and records recovery snapshots separately. Freeze and verify the common model/version, prompt construction, decoding, joins, Stage 2, correction bound and execution configuration.
2. Review Gold R(q), independent decision/SQL annotations and base-question grouped train/development/held-out splits. Keep existing paper-only synthetic benchmarks distinct from a newly reviewed held-out evaluation. Runtime modules must not receive gold labels or gold obligations.
3. Freeze the research configuration, run the actual paired system and required evidence conditions, and retain per-case decisions, SQL/results, failures, recovery/correction cycles and timings. Calculate only supported metrics, with clear denominators and uncertainty intervals. Historical paper numbers remain unverified unless their source data/settings can be reproduced.

The paired runner and formal experiment configuration assertions remain prerequisites before the first research run; existing bundle/planner contract tests do not replace that runner. Final Month 6 Olist and Base-Lite reporting remains separate work under the blueprint.
