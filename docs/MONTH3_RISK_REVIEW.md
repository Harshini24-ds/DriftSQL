# DriftSQL Month 1 through 3 risk review

The reported condition-loss gaps are addressed by the bounded fast path, and a subsequent hybrid upgrade adds real local-model interpretation plus schema/type/calendar validation. The user reported 583 tests passing in the full PostgreSQL suite after the hybrid upgrade; the separate agent-run offline suite passed 566 tests. Teammate review and publication remain pending.

This review follows Master Blueprint Sections 25, 37, 45 and 47 and Production Blueprint Sections 20, 25, 45 and 59. It distinguishes tested engineering controls from remaining language, annotation and research uncertainty. It does not certify that every possible risk has been eliminated.

## Closed implementation gaps

QIM now accounts for schema phrases used by the interpreted intent and a bounded request grammar. Words that remain unaccounted for produce an `unparsed_detail` marker containing the original question. Accented and non-Latin words are retained. A multi-table request also needs a supported grouping or verified lookup-presence pattern. Schema evidence establishes identifiers; it does not establish the meaning of an arbitrary user qualifier.

The recognized delivered-status predicate can remain in the partial intent while an additional customer condition remains unresolved. The controller therefore cannot approve a broader question simply because evidence for that partial intent passes.

| Observed gap | Current behavior | Regression evidence |
|---|---|---|
| Delivered orders belonging to customer abc | CLARIFY; delivered filter preserved and extra condition retained | QIM and actual-controller integration checks |
| Orders from Sao Paulo, São Paulo or non-Latin location text | CLARIFY; original question retained | Unicode and location scope checks |
| Unparsed distinctness, account qualifiers, extra grouping or unbound table combinations | Explicit unresolved detail | QIM checks across count, select and aggregate requests |
| Evidence refresh after a partially interpreted request | Remains CLARIFY even after required metadata is refreshed and mandatory coverage reaches 100% | Retrieval -> controller recovery integration check |
| Unresolved wording plus a permission denial | REJECT / PERMISSION_DENIED takes precedence | Actual-controller integration check |

The fix adds 33 QIM regression cases, 13 controller integration cases and one provenance regression case. These 47 tests extend the previous 468-test offline suite. They are engineering regressions, not a held-out benchmark.

## Risk status through Month 3

| Area | Current evidence and control | Status and remaining action |
|---|---|---|
| Month 1 data/schema foundation | Existing dataset audit, raw-file inventory, schema hash, verified relationships and adapter/permission integration tests | The current full 583-test run passed, as reported by the user. Raw data, migrations and adapters remain unchanged. |
| Intent details silently lost | Explicit temporal/comparison/ambiguity guards plus follow-up vocabulary coverage | Reported gaps closed for tested scope. General natural-language interpretation remains limited. |
| Unsupported writes/admin requests | Scope precheck rejects recognized verbs before retrieval; regression checks require no obligations | Covered for recognized input forms. Month 4 SQL validation and DB permissions remain independent enforcement controls. |
| Retrieval and schema drift | Exact schema/policy checks, deterministic keyword fallback, drift detection and immutable-refresh tests | Supported prototype fallback matches the sprint plan. Embedding/vector retrieval is not implemented or claimed. |
| Incorrect or circular Gold R(q) | Existing 20-question file marked APPROVED and offline-only; all 84 canonical obligations match; runtime-access guard tests pass | Agreement is measured. Independent reviewer identity and broader held-out coverage are not established by these results. |
| Invalid provenance and missing authority | Trusted-context/source-reference validation, source hashes, version/effective-date checks, scoped permissions and rejection tests | Covered by existing hard-rule tests plus optional-provenance follow-up. Actual deployment must construct trust context from independent authoritative sources. |
| Cross-source conflicts | Current/stale source, source-category precedence, tampered authority, ambiguity and complete-value-domain tests | Explicit structured-claim scope covered. General prose entailment or cross-key semantic equivalence is not implemented. |
| Optional context affects hard decisions | Restricted optional context is excluded; missing optional evidence can be nonblocking; invalid provenance is an INVALID hard failure under Master Algorithm 37.C | Retain the blueprint rule. The paper challenge's discard-invalid-optional assumption is not used to change production policy. |
| Malformed evidence | Existing detector tests reject malformed atomic facts with ValueError | Module boundary fails closed. The future application controller must turn validation exceptions into structured responses before any generation call. |
| Recovery loops and user overrides | At most two cycles; material-progress checks; unchanged/repeated state rejection; role/policy/identity constraints; user cannot override authoritative facts | Covered by controller tests. New integration check proves source refresh alone cannot clear an unparsed condition. |
| Test and Git closure | Current hybrid full local suite: 583 passed; offline suite: 566 passed; paper benchmarks and gold data unchanged | Test gate complete; teammate review and verified publication remain pending. |

## Scope limits that remain

The coverage guard is conservative. It may clarify unfamiliar harmless phrasing and is not a formal semantic parser. Recognizing a vocabulary sequence does not prove that every arrangement of those words has been interpreted correctly. Unsupported general filters, dates, ranking and business meanings must remain unresolved until deliberately implemented and reviewed.

Business definitions and gold labels still need review by someone responsible for their meaning. Stored APPROVED flags are not evidence of reviewer identity. The historical paper percentages have not been reproduced from original case-level records. The paper datasets remain separate from the blueprint development workflow.

Research uncertainty remains until independently reviewed, grouped-by-base-question held-out evaluation and fair paired B5/B6 experiments are performed. Neither passing unit tests nor perfect controlled scenarios establish enterprise-wide accuracy or demonstrate that EEVA improves execution accuracy.

## Month 4 readiness

The full PostgreSQL test gate for the hybrid upgrade has passed. Review the changed parser/controls with the other member. Start Month 4 from a verified local Month 3 commit; the user chose to postpone publication until Month 4 is complete. The engineering gaps listed above are addressed in the tested implementation; broader language coverage remains an explicit scope limit.

Month 4 then adds verified join planning, one frozen model/prompt, bundle-only generation, structural SQL validation, bounded correction and controlled read-only execution. Structured exception handling, generator/executor call traces and the common generation-bundle contract must be connected at that stage. Month 5 handles the frozen held-out B5/B6 experiment, and Month 6 handles reproducibility and separately reported Base-Lite evaluation.

## Hybrid interpretation follow-up

The subsequent hybrid upgrade adds real local-model interpretation, constrained proposals and server-side literal/field/calendar validation. The user reported 583 tests passing in the upgraded full PostgreSQL suite; the separate agent-run offline suite passed 566 tests. The small model made mistakes during live development checks; failed proposals were retained, and unresolved meaning remains blocked. See [Hybrid QIM](QIM_HYBRID.md). This section supersedes earlier verification status and the bounded-parser-only capability descriptions above.
