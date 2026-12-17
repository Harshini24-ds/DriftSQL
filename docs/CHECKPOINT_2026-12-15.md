# Local checkpoint prepared on December 15, 2026

This document records the verified local state before the user performs publication. It is not a GitHub push receipt. Main remains unchanged by this preparation.

## Completed and in-progress work

| Phase | Verified state |
| --- | --- |
| Months 1-3 | Database/evidence foundation, QIM/retrieval, EEVA, conflict detection and bounded clarification implemented. Latest local Month 3 checkpoint: `4df13d250f6789dabd66b3cd4f05c84d3bed4bc3`. |
| Month 4 | Supported Olist join/generation/validation/read-only execution/UI core implemented and live-checked. Local checkpoint: `0d53d372104ddea3b59dd56919b9be2cce47d1e6`, retained by develop and codex/month4-member2. Scope limits remain in MONTH4_HANDOFF.md. |
| Month 5 | In progress on codex/month5-member. Paired runner/configuration guards, a 60-question/300-case draft review packet and offline recorded-outcome scoring tools are implemented. Annotation review, controlled materialization, grouped split/configuration freeze, batch execution and complete reference-result comparison remain pending. No new held-out research metrics are available. |
| Month 6 | Separate final validation and Base-Lite evaluation, final integration and reporting remain planned. |

The current offline suite passed **1,088 tests in 34.16 seconds** using the existing virtual environment, with bytecode/cache writes disabled and temporary files stored outside the project. The three private-password PostgreSQL integration modules were excluded. Model/database dependencies in the engineering tests are fixtures. The previous user-run Month 4 full PostgreSQL result was 1,024 passed in 38.75 seconds; that is a separate historical run.

The scoring status command completed without model/database calls and correctly kept the draft unapproved and unscored. The old synthetic paper benchmark and its historical percentages do not establish current held-out performance.

## Publication scope

Keep the completed Month 3 and Month 4 history, then commit Month 5 as an explicitly in-progress checkpoint on its separate branch. Publication order is latest Month 3, Month 4, then the Month 5 checkpoint. Do not merge the incomplete Month 5 work into develop or main merely to back it up.

The selected Month 5 source/test/docs files and draft annotation packet belong in the checkpoint. Include `evaluations/month3/base_questions.json` only as the small exposed-question provenance source used by the new packet's overlap/hash checks. Its annotation status remains unchanged. This does not publish the old paper benchmark cases/results or reproduce its claims.

Leave out the virtual environment, credentials, raw database data, local model weights, logs, ignored run artifacts, old paper benchmark cases/results, temporary test directories and the untracked preview PDF. Stage only the explicit reviewed path list. Do not stage the whole untracked evaluations directory.

## If Ollama is uninstalled

The source code and pinned model configuration remain useful and can be pushed without storing Ollama or model weights in Git. The current configured SQL provider depends on a running local Ollama service and the expected SQLCoder model digest. New SQL generation and the full model-backed UI request flow will stop at the dependency stage while that provider is unavailable. Hybrid QIM also requires its configured local model when it needs model assistance. No cloud or alternative provider is substituted automatically.

These checks do not call a model:

```powershell
python -B scripts/month3_demo.py --deterministic
python -B scripts/month5_review.py audit
python -B scripts/month5_score.py status
```

The Month 3 deterministic demo uses actual QIM/retrieval/EEVA/recovery logic with a simulated catalog and permissions; it does not generate SQL or query PostgreSQL. Month 5 gate-only live checks still need PostgreSQL and approved sources, but make no model call.

Ollama is not the PostgreSQL database or Python virtual environment. A GitHub source push is not a database backup and does not include ignored saved runs. Preserve any required database dump, research-run artifacts and existing model files separately before removing local installations or storage. Whether model files remain after an uninstall is not assumed here.

To resume full local generation later, restore the configured provider and the exact expected models/digests, start its service and repeat live dependency checks. Any new model/provider configuration needs separate verification and a new frozen experiment configuration.
