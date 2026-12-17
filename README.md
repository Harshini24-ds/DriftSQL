# DriftSQL

DriftSQL is an Enterprise Query Intelligence and Validation System. It is being developed in stages according to the frozen Master and Production Implementation Blueprints, which remain the authority for project scope and implementation.

## Current project status

- **Month 1:** Completed.
- **Month 2:** Completed and merged into the `develop` branch.
- **Month 2 verification:** 116 tests passed.
- **Implemented Month 2 flow:** Query Intelligence Module (QIM) classifies supported and unsupported requests, creates required evidence obligations, retrieves and normalizes enterprise evidence, and builds an `EvidenceSnapshot` for supported requests.
- **Month 3:** EEVA core, conflict detection, recovery planning, and bounded clarification implemented and integrated locally into `develop`.
- **Month 3 verification:** The hybrid-QIM upgrade passed 583 tests in the user's full local PostgreSQL run. The separate agent-run offline suite passed 566 tests. Real local-model calls were checked separately; these counts are software tests, not research accuracy.
- **QIM obligation report:** `python -m experiments.qim_metrics` compares runtime obligations with the existing 20-question development annotations and saves per-question CSV/JSON and a summary under `experiments/results/`. The December 1 run matched all 84 annotated obligations. This measures development-set obligation agreement.
- **Month 3 demo:** `python scripts/month3_demo.py` displays query inputs, evidence states, decisions, reason codes, and controlled recovery scenarios. Use `--interactive` to enter questions or `--all-questions` to inspect the 20 base questions.
- **Month 4:** Core implementation and live verification completed for the supported Olist scope: evidence-backed joins, actual pinned SQLCoder generation, SQL/live validation, bounded correction, read-only execution and Streamlit UI.
- **Month 4 verification:** The user's full PostgreSQL suite passed **1,024 tests in 38.75 seconds**; the separate agent-run offline suite passed 1,007 tests. Recorded live checks cover two- and three-table queries, explicit-column clarification, unsupported-precheck rejection and EEVA permission denial. These are engineering checks, not held-out accuracy metrics.
- **Month 5:** In progress on `codex/month5-member`. Paired B5/B6 orchestration, configuration guards, draft-review tools and an offline recorded-outcome scorer are implemented. The first live development pair passed SQL validation and read-only execution in both modes with the same initial snapshot and returned value; this is not a held-out accuracy result. A separate 60-question/300-case draft annotation packet is available. Human review, controlled scenario materialization, grouped split/configuration freeze, batch execution and reference-result scoring remain pending. The December 15 offline suite passed **1,088 tests in 34.16 seconds**, excluding three interactive PostgreSQL modules; this is engineering verification. See [the review guide](docs/MONTH5_DATASET_REVIEW.md) and [scoring guide](docs/MONTH5_METRICS.md). Formal evaluation results are not yet available.

The implemented flow is QIM precheck -> required evidence obligations -> retrieval/normalization -> EEVA -> approved bundle -> join planning -> SQL generation -> SQL/live validation and bounded correction -> read-only execution. CLARIFY answers and approved recovery return through retrieval and EEVA. GENERATE approves evidence; the later SQL and execution checks determine whether a database query can run. Unchanged evidence, exhausted recovery or failed downstream checks stop the request.

The Month 3 demo uses the actual QIM, retrieval, EEVA, conflict detector, and clarification controller with simulated catalog and permission checks. Its BRL-versus-USD claims are synthetic conflict fixtures, not verified currency facts. The saved evidence date is November 7, 2026. The demo does not exercise live PostgreSQL or automatically prove business definitions correct.

## Git branch workflow

- `main` remains the stable baseline.
- `develop` is the local integration branch. Month 3 was checkpointed at `4df13d2` before Month 4 started.
- `codex/month4-member2` preserves the tested Month 4 checkpoint. Fast-forward local `develop` to that checkpoint before beginning Month 5.
- `codex/month5-member` is the Month 5 working branch; its name has no member number.
- Remote publication remains a separate action, in the agreed order: latest Month 3 first, then Month 4. The local checkpoint does not push or change `main`.

See [the December 15 checkpoint](docs/CHECKPOINT_2026-12-15.md) for the verified local state, selected publication scope and Ollama dependency. Publishing an in-progress Month 5 branch does not mark Month 5 complete or merge it into develop.

## Safety and preservation

- `.venv/` is machine-specific and should not be committed.
- Raw Olist CSV files are excluded from Git by `.gitignore`.
- No passwords, API keys, or database credentials should be committed.
- Credential examples must remain placeholders.
- Implementation should follow the approved project blueprints and be tested before integration.

## Data and implementation milestones

- DATA-001: Completed.
- DATA-002: Completed.
- DATA-003: Relational verification, adapter, registry, tests, and schema snapshot completed.
- Month 2: QIM, evidence retrieval and normalization, value facts, schema-drift checks, evidence snapshots, and the Month 2 evaluation dataset completed.
- Month 3: Evidence states, deterministic validation, mandatory/optional coverage, source conflict detection, reason codes, G/C/R decisions, frozen validated evidence bundles, approved recovery plans, two-cycle control, and no-progress rejection implemented.
- Month 4: Supported strict joins, pinned local LLM SQL generation, Stage 2 validation, maximum-two SQL correction, bounded read-only execution, trace artifacts and Streamlit UI implemented and functionally verified.

See the project blueprints in `docs/blueprints/` for the authoritative architecture and roadmap.

See [Month 3 handoff](docs/MONTH3_HANDOFF.md) for verification, remaining integration work, supported QIM scope and Month 4 entry tasks. [Implementation ownership](docs/implementation_ownership.md) follows Production Blueprint Section 59.6. Paper-only experiments under `evaluations/` remain separate from these integration checks.

See the [Month 4 handoff](docs/MONTH4_HANDOFF.md) for live-run evidence, the supported profile and Month 5 prerequisites. The [UI guide](docs/MONTH4_UI.md) launches the current local interface on port 8502. Non-strict lookups, richer SQL profiles and hosted company authentication remain outside the enabled scope.

The [Month 5 progress](docs/MONTH5_PROGRESS.md) and [paired-evaluation protocol](docs/MONTH5_PROTOCOL.md) describe the new runner, existing-data inventory, private live-development commands and remaining research gates. Month 4 is preserved in local checkpoint `0d53d37`.

The [Month 1 through 3 risk review](docs/MONTH3_RISK_REVIEW.md) records the remaining scope limits and the follow-up fix for conditions such as customer identifiers and locations being dropped from an interpreted request.

The [hybrid QIM guide](docs/QIM_HYBRID.md) describes the active local Ollama interpreter, pinned `qwen3:4b-instruct` model, structured filter/date handling and remaining limitations. The demo enables hybrid mode by default; `--deterministic` selects the bounded parser alone.

The [December 17 publication plan](docs/GITHUB_BACKUP_2026-12-17.md) adds the separate month-branch sequence, the earlier paper-development archive, and the final review presentation to the selected backup. It records prepared files rather than claiming that a push or PR merge has completed.
