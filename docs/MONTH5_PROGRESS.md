# Month 5 progress

Working branch: `codex/month5-member`. The verified Month 4 checkpoint is `0d53d372104ddea3b59dd56919b9be2cce47d1e6`, retained by local develop and codex/month4-member2. Main was not changed. Month 5 changes remain uncommitted; no push is part of this implementation step.

## First implementation stage

- `experiments/b5_b6.py` prepares QIM/R(q), retrieval, the common environment-access filter and one immutable INITIAL snapshot once. B5 builds the baseline bundle without EEVA validation, conflict, authority, coverage, G/C/R or recovery calls. B6 runs the actual clarification/EEVA controller and admits generation only through the actual validated bundle on GENERATE.
- Both modes call the same join planner, versioned SQL gateway, full SQL/live validator, maximum-two correction controller and read-only executor with the same dependency objects and settings. Configuration and source fingerprints are compared before and after each mode; only eeva_enabled differs in the initial mode configurations.
- Initial snapshot ID/content, analysis/context identities, model revision/decoding, provider timeout, runtime code/input hashes, prompt versions, correction/recovery bounds and execution caps are retained. B6 recovery snapshots are logged separately; they never replace B5's initial data. Either mode can run first; the chosen order is recorded.
- Raw outcomes distinguish initial EEVA prediction, final EEVA decision and downstream SQL/execution status. B5 has no invented EEVA prediction. Per-mode JSON/CSV and immutable stage/model artifacts retain actual calls, repairs, recovery cycles and per-stage timings. No accuracy metric is calculated without independent gold data.
- The common SQL prompt projection now omits audit-only bundle/snapshot/request/previous-candidate IDs. The complete IDs remain in the candidate, context hash, bundles and trace. This prevents random run IDs or condition-bearing request IDs from becoming different model cues. Prompt versions were advanced for generation and repair in all supported profiles. Every supplied evidence record/value/source field remains preserved by the same formatting in both modes.
- `experiments/month5_data.py` inventories existing datasets, separates runtime question fields from annotations, assigns all variants of a base question to one seeded split, blocks duplicate text under inconsistent family IDs and checks review/split/readiness metadata. It never creates approved labels or calls EEVA to assign gold.
- `scripts/month5_pair.py` exposes live development pairs and the read-only dataset inventory. Gate-only mode uses actual live evidence and EEVA but makes no model or result-query calls. Full mode uses actual local models when needed and executes only when explicitly requested through the existing read-only backend.

## Verification

The paired-runner stage passed **1,047 offline tests in 45.10 seconds**, excluding three interactive PostgreSQL modules. Checks cover configuration drift, identical prompt presentation for identical facts despite different bundle IDs, B5 bypass, B6 recovery and exhaustion, access filtering/denial, unsupported precheck, both mode orders, fresh execution-time validation, timing records, grouped splits and label separation. Model/database dependencies in these engineering tests are explicit fixtures. The latest checkpoint verification appears below.

The actual new CLI rejected Delete orders at QIM_PRECHECK for both modes, with zero model calls and no source/result-query execution. This required no credential prompt. The earlier full 1,024-test PostgreSQL result belongs to the Month 4 checkpoint.

The user subsequently completed live gate-only pair `320faf63155543c1835a1ee09c8819fd` and actual generation/execution pair `17c834c3c83249d0ad3028bc4062702a`. Both execution modes shared initial snapshot `f7e2dacf-87eb-42f7-af32-6187b1229f07`, passed configuration equality and SQL validation, and returned the same average item price, `120.6537390146471372`. Each mode made one SQL model call with no repair or clarification cycle. B6's initial/final EEVA decision was GENERATE, and its initial EEVA work took 12.50 ms. B5 mode time was 140.74 seconds and B6 mode time 79.32 seconds; one known clean development pair cannot establish execution accuracy or a causal speed advantage. The respective model prompts contained 3,689 and 1,495 tokens because B5 retained 15 prepared records and B6 selected 5 validated records. These are measured raw development observations, not research metrics.

## Draft review packet

The new offline packet in `datasets/month5/olist_challenge_draft_v1/` contains 60 proposed base questions and 300 evidence scenarios. It preserves the existing development/paper material. Every reference query resolves against the actual saved Olist schema and uses verified strict relationships. Reference SQL is a proposal and has not been independently reviewed or executed. All annotations remain DRAFT, reviewer fields are blank, and every split remains UNASSIGNED.

There are 28 scenario profiles, including irrelevant defects, duplicates, authority disagreements, effective-date boundaries and failed/no-progress/exhausted recovery. Each question has five variants; not every question covers all eight evidence conditions. Nearest exposed development questions are listed for manual semantic-family review. The packet does not claim 60 independent unseen families merely because IDs or wording differ. A blank review worksheet omits author class labels, reference SQL and predictions.

`python -B scripts/month5_review.py audit` validates the structure and reports why the corpus is not ready for research evaluation. Preparing and auditing this packet uses no QIM/EEVA predictions, model calls or database execution. The offline recorded-outcome scorer is now implemented and tested; the controlled scenario materializer, resumable batch runner and reference-result comparison remain pending. See [MONTH5_DATASET_REVIEW.md](MONTH5_DATASET_REVIEW.md) and [MONTH5_METRICS.md](MONTH5_METRICS.md).

The review-tool phase passed 50 focused checks in 2.34 seconds and 1,046 offline tests in 73.58 seconds. The broader run excluded the three private-password PostgreSQL modules and `tests/unit/test_retrieval_engine.py`, whose preexisting import edit contains stray `we can` text. That edit was preserved while the user's correction choice remained pending. These counts are software verification, not benchmark observations. Hash checks confirmed all 85 protected production/evidence/earlier-dataset files remained unchanged during this phase; the active branch and Month 4 HEAD also remained unchanged.

## Existing data inventory

| Source | Actual contents | Current use |
| --- | --- | --- |
| datasets/gold_obligations/month2_gold_rq.json | 20 development questions; declared APPROVED and runtime_use=false; reviewer provenance is not recorded in this file | Existing development R(q) checks, not a new held-out set |
| evaluations/month3 | 60 base questions and 300 synthetic cases; annotation text explicitly says independent human review pending | Preserve as the earlier paper/development benchmark |

The 300 existing cases are 38 clean, 38 missing, 38 stale, 38 ambiguous, 37 conflicting, 37 relationship-change, 37 permission-denied and 37 combined. Their structured-intent evaluation does not measure the complete current QIM/retrieval/SQL pipeline. No existing paper dataset, log or reported metric was changed.

## What remains

1. Independently review the draft question meaning, Gold R(q), initial decisions, source/recovery conditions, reason/conflict/permission annotations and reference SQL. Record actual reviewer provenance; complete exact reason sets and resolve semantic-family overlap before assigning splits. Existing APPROVED text alone does not establish review or held-out status.
2. Implement the controlled case materializer, resumable batch driver and full reference-result equivalence integration. The offline arithmetic and recorded-artifact scoring tools are implemented; formal scoring still requires approved labels, frozen settings and actual batch observations. Semantic user-answer recovery requires an explicit approved-answer protocol; the current paired runner automatically performs approved source reloads only and records unresolved user clarification as CLARIFY.
3. Freeze the research dataset/configuration and error/denominator/uncertainty policy before running held-out cases. Then compute actual condition-wise decision and execution metrics, recovery/correction behavior and latency. Historical paper values are not targets to tune toward.

The paired orchestration and readiness tools are implemented. Month 5 research evaluation is **not complete or ready for reported results**. See [MONTH5_PROTOCOL.md](MONTH5_PROTOCOL.md).

## December 15 checkpoint verification

The current offline suite passed **1,088 tests in 34.16 seconds**. Only the three interactive PostgreSQL modules were excluded: test_olist_adapter.py, test_permissions.py and test_month2_flow.py. The previously excluded retrieval test is included again. The new numerical scorer, missing-outcome handling, uncertainty calculations, reason/conflict/recovery diagnostics and review gates passed their explicitly synthetic engineering examples. No research metric was measured by this test run.

The actual `scripts/month5_score.py status` command also completed, reporting READINESS_ONLY, metrics_computed=false and all expected annotation/materialization/split/protocol blockers. It made no model or database calls. The output directory was placed in the writable workspace because the default Desktop results directory was outside the current write grant. No draft label or approval flag changed.

This is an in-progress Month 5 checkpoint. See [CHECKPOINT_2026-12-15.md](CHECKPOINT_2026-12-15.md) before publication or removing the local Ollama installation.
