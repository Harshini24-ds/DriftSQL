# DriftSQL Month 3 handoff

Month 3 now includes hybrid QIM interpretation using the installed local Ollama model, followed by the existing evidence approval and recovery stage. The user reported 583 tests passing in the full local PostgreSQL suite; the separate agent-run offline suite passed 566 tests. The engineering test gate has passed; teammate review and publication remain open. See [Hybrid QIM](QIM_HYBRID.md) and [risk review](MONTH3_RISK_REVIEW.md) for scope and limitations.

The Master Blueprint defines research meaning. The Production Implementation Blueprint, especially Sections 45, 51 and 59, defines task order, ownership and implementation contracts. Paper-only synthetic benchmarks are separate artifacts and do not define production rules or acceptance thresholds.

## Verified behavior

| Check | Observed result | Scope |
|---|---|---|
| Current full local suite | 583 passed | User-reported PostgreSQL result after the hybrid upgrade |
| Current combined offline suite | 566 passed | Hybrid interpretation, typed comparisons and existing regression suite; excludes three live database modules |
| Offline scoring tests | 12 passed, included in the combined total | Missing/extra obligations, mandatory flags, canonical identity, duplicate guards, null denominators, gold/runtime separation and output preservation |
| Existing supported demo questions | 20 of 20 reached GENERATE | Saved catalog and simulated permissions, not held-out language accuracy |
| Current evidence | GENERATE, zero recovery cycles | Real EEVA modules with controlled catalog/context |
| Missing metadata | CLARIFY, then GENERATE after refresh | One completed recovery cycle |
| Conflicting metadata | CLARIFY, then GENERATE after fixture removal and approved-source refresh | Synthetic BRL/USD claims; no currency fact inferred |
| Permission denied | REJECT / PERMISSION_DENIED | No validated bundle |
| Unchanged recovery evidence | REJECT / RECOVERY_NO_PROGRESS / RECOVERY_EXHAUSTED | Stops after one failed cycle; two is a maximum |
| Delete orders | REJECT / UNSUPPORTED_OPERATION at QIM_PRECHECK | No evidence retrieval |
| Existing Gold R(q) comparison | 84 matched, zero extra, zero missing across 20 questions | Obligation precision, recall, F1 and mandatory recall all 1.0 on development annotations |
| Dropped customer/location conditions | CLARIFY with the original question retained | Follow-up regressions cover unfamiliar words, accented/non-Latin locations, multiple tables and extra qualifiers |
| Source refresh with an unparsed location | Remains CLARIFY after mandatory coverage reaches 100% | A metadata refresh does not stand in for user intent clarification |

The agent ran the 566-test offline suite. The user supplied the full 583-test PostgreSQL summary for the current hybrid and typed-comparison changes. Unit-test counts and demo outputs are not experimental accuracy measurements.

## Reproduce the checks

From the activated virtual environment in the DriftSQL repository root:

```powershell
python -m pytest tests -s -q
python scripts/month3_demo.py
python scripts/month3_demo.py --all-questions
python -m experiments.qim_metrics
```

The full suite prompts privately for the PostgreSQL password unless `DRIFTSQL_TEST_DSN` is already configured. Enter credentials only in the local terminal. Three modules require the live database: `test_olist_adapter.py`, `test_permissions.py` and `test_month2_flow.py` under `tests/integration/`.

An offline-only run can exclude those modules explicitly:

```powershell
python -m pytest tests -q --ignore=tests/integration/test_olist_adapter.py --ignore=tests/integration/test_permissions.py --ignore=tests/integration/test_month2_flow.py
```

The agent's sandbox run disabled bytecode/cache writes and used a workspace temporary directory with a Windows directory-permission workaround. Test assertions and runtime logic were unchanged. Normal local terminal runs should use the commands above.

The QIM report writes a new timestamped directory containing `results.csv`, `per_question.json` and `summary.json`. An optional `--output` selects a new directory; an existing directory is rejected. The report fingerprints the dataset, runtime source, schema and catalog inputs. Matching uses database ID, evidence type, canonical target and constraint type, as required by Blueprint Section 59.2. Mandatory recall additionally requires the predicted obligation to remain mandatory.

The supplied gold file is marked `APPROVED` and `runtime_use=false`. Reviewer identity is not established by this run. Scoring happens offline after runtime receives only the question and request context. Obligation scores do not establish complete intent understanding, correct filter values, SQL correctness or EEVA decision quality.

## Runtime boundary for Month 4

The current flow is QIM precheck -> R(q) -> retrieval/normalization -> evidence snapshot -> EEVA/conflict detection -> GENERATE, CLARIFY or REJECT.

- `start_clarification(analysis, snapshot, context)` starts evaluation using the actual conflict detector and EEVA.
- `advance_clarification(session, RecoveryUpdate(...))` accepts only server-normalized outcomes of approved actions, reruns EEVA and enforces progress and cycle limits.
- GENERATE provides a frozen `ValidatedEvidenceBundle`; its `evidence_snapshot()` returns a typed copy of approved evidence.
- CLARIFY returns a recovery plan. User input may resolve intent or choose an approved interpretation; it cannot override policy, schema, authority or verified facts.
- REJECT stops the production path before generation. Unsupported operations stop earlier at QIM_PRECHECK.

The future request controller must construct trusted `ValidationContext` and `SourceReference` data from authoritative current sources. It must not accept those records from user input or derive trust only from the evidence being assessed. The offline demo simulates catalog/permission checks and is not a live application controller.

## Supported scope and remaining risks

The network-free parser remains a bounded fast path. The hybrid entry point adds local-model interpretation and validated scalar/date predicates; unresolved or invalid output retains explicit uncertainty. General OR, ranking and unrestricted language interpretation remain limited. See [QIM scope](../src/query_intelligence/README.md). Keyword guards can over-reject, and undetected phrasing remains a language-coverage risk.

EEVA validates explicit structured evidence and same-predicate claims. General prose entailment, cross-key semantic equivalence and unrestricted natural-language conflict detection are outside its current implementation. Perfect controlled-fixture results do not establish those capabilities.

| Phase | Risk to address at that phase | Required evidence or control |
|---|---|---|
| Months 1 and 2 integration | Live schema/policy drift; incorrect business meanings; lost query conditions | Full PostgreSQL suite, current source comparison, reviewed annotations and visible unresolved intent |
| Month 3 handoff | Conflicting authorities, invalid provenance, optional evidence masking hard failures, unbounded recovery | Existing state/conflict/controller tests; agreed scope; source-specific currentness; material-progress and two-cycle limits |
| Month 4 | Unsafe SQL, wrong join cardinality, generation from unapproved evidence, ineffective correction | Bundle-only generation; verified joins; PostgreSQL AST/schema/policy checks; at most two corrections with full revalidation; read-only execution and limits |
| Month 5 | Label leakage, related questions crossing splits, unequal B5/B6 settings, tuning on held-out results | Group splits by base question; independent label review; frozen rules/prompts; same initial snapshot and downstream configuration |
| Month 6 | Reproducibility and unsupported generalization | Frozen artifacts, measured metrics, reproducible demo and separately reported Base-Lite results |

## Integration closure

1. Current hybrid upgrade verification: completed; the user reported `583 passed` for the full local PostgreSQL suite. The agent-run offline suite passed 566 tests. Rerun affected checks when executable code or integration inputs change.
2. Have the other member review QIM scope, current evidence approvals, Gold R(q) annotations and the Month 4 interface boundary. Stored approval fields alone do not document that review.
3. Review and stage the intended implementation, regression, demo and documentation files explicitly. Keep `evaluations/` and the preview paper PDF separate from this handoff.
4. Commit the reviewed changes. Fetch `origin`, compare `develop` with `origin/develop`, resolve any concurrent changes and rerun affected checks before pushing. No remote publication has been verified in this handoff.
5. Start Month 4 member branches from the verified local Month 3 checkpoint on `develop`. By the user's instruction, GitHub publication may wait until Month 4 is complete.

## Month 4 entry tasks

Follow [implementation ownership](implementation_ownership.md). Member 2 starts JOIN-001 using verified relationship evidence and an explicit JoinPlan, then GEN-001 with one versioned model/prompt. Member 1 starts VAL-001/002 with structural SQL parsing and PostgreSQL identifier/policy validation; both integrate bounded correction and controlled execution.

Agree on the common generation-bundle interface before connecting those components. Production/B6 uses a ValidatedEvidenceBundle only after GENERATE; the future B5 baseline preserves the same initial snapshot while bypassing EEVA. Join reasoning must not duplicate the EEVA rules. Preserve the blueprint's separate Stage 1 evidence and Stage 2 SQL validation boundaries.

Month 4 SQL generation, SQL validation, correction, execution orchestration and UI remain unimplemented. End-to-end execution accuracy and paired B5/B6 metrics become available after those components run; the current evidence-approval results cannot supply them.
