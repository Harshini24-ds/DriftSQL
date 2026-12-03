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
- **Month 4:** Not started. Join planning, LLM SQL generation, SQL validation, bounded correction, and controlled execution remain to be implemented.

The implemented flow is QIM precheck -> required evidence obligations -> retrieval/normalization -> EEVA -> GENERATE, CLARIFY, or REJECT. Approved recovery returns through evidence validation; unchanged evidence or exhausted recovery rejects the request. GENERATE approves evidence for downstream SQL generation; it does not produce SQL or query results yet.

The Month 3 demo uses the actual QIM, retrieval, EEVA, conflict detector, and clarification controller with simulated catalog and permission checks. Its BRL-versus-USD claims are synthetic conflict fixtures, not verified currency facts. The saved evidence date is November 7, 2026. The demo does not exercise live PostgreSQL or automatically prove business definitions correct.

## Git branch workflow

- `main` remains the stable baseline.
- `develop` is the integration branch. Save the tested Month 3 work in a local commit before starting Month 4. The user chose to push after Month 4.
- `codex/month3-member2` includes both members' Month 3 implementation commits.
- Start Month 4 member branches from the verified local Month 3 checkpoint on `develop`.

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

See the project blueprints in `docs/blueprints/` for the authoritative architecture and roadmap.

See [Month 3 handoff](docs/MONTH3_HANDOFF.md) for verification, remaining integration work, supported QIM scope and Month 4 entry tasks. [Implementation ownership](docs/implementation_ownership.md) follows Production Blueprint Section 59.6. Paper-only experiments under `evaluations/` remain separate from these integration checks.

The [Month 1 through 3 risk review](docs/MONTH3_RISK_REVIEW.md) records the remaining scope limits and the follow-up fix for conditions such as customer identifiers and locations being dropped from an interpreted request.

The [hybrid QIM guide](docs/QIM_HYBRID.md) describes the active local Ollama interpreter, pinned `qwen3:4b-instruct` model, structured filter/date handling and remaining limitations. The demo enables hybrid mode by default; `--deterministic` selects the bounded parser alone.
