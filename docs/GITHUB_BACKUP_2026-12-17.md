# GitHub publication preparation, December 17, 2026

This records a prepared backup and publication plan, not a confirmed push or PR merge. The user runs Git commands in their VS Code terminal. No Git history or author attribution has been rewritten.

## Project snapshots to publish

| Branch to publish | Contents |
| --- | --- |
| month3-member | Saved latest Month 3 checkpoint 4df13d250f6789dabd66b3cd4f05c84d3bed4bc3, including the later hybrid-QIM/filter-validation changes. |
| month4-member | Saved supported Month 4 core checkpoint 0d53d372104ddea3b59dd56919b9be2cce47d1e6. This is the current local codex/month4-member2 branch under a neutral publication name. |
| month5-member | A new commit containing the current implemented Month 5 tooling and project backups. Month 5 remains in progress: no approved held-out results are claimed. |

Publish the branches first. If integrating all current work into develop, create and merge PRs in Month 3, Month 4, Month 5 order using **Create a merge commit** so the existing ancestry is retained. Name the Month 5 PR as a tooling/checkpoint update, not completion of the research phase. Main remains outside this publication sequence. Old branch names or author attribution may remain in existing history.

The implemented Month 5 code passed 1,088 offline tests on December 15 in both the original project and a clean source snapshot. The three interactive PostgreSQL modules were excluded. On December 17, file hashes still matched that tested checkpoint before this documentation/backup packaging step. No production code or model configuration changed during packaging, and no additional model calls or research measurements were made.

## Included backup artifacts

- Current reviewed production changes, Month 5 source/tests/docs and the 60-question/300-case **draft** review packet.
- The exposed older question list needed by the draft packet's overlap/hash checks.
- evaluations/backups/month3_paper_development_backup_2026-12-17.zip: 13 original paper/development files, including the earlier cases, scripts, manifest, traces and reports. Original annotation status and results are preserved. The archive has per-file SHA256 values and an explanatory README. This is an earlier synthetic development benchmark, not the new Month 5 held-out evaluation or a reproduction of historical paper percentages.
- The final 15-slide review presentation and speaking notes, under docs/reviews/2026-12-11/. They retain the December 11 review date and status rather than being presented as a new December 17 evaluation report.

Temporary test folders, bytecode caches, virtual environments, credentials, local model weights, the preview paper PDF and ignored application-run outputs remain outside this selected Git commit. The standalone old paper files remain on disk after their archive is added. A clean git status is therefore not expected while those deliberately excluded untracked files remain. Do not use git add . to replace the selected path list.

GitHub source publication is not a PostgreSQL database dump. Existing saved application runs under experiments/results/ remain local and ignored, with measured development examples described in the handoff documents. Keep that folder and any needed database backup separately.

## Ollama removal

Once GitHub confirms the desired branches and PR merges, the Ollama application can be uninstalled from Windows Settings, Apps, Add or remove programs. See https://github.com/ollama/ollama/blob/main/docs/windows.mdx for the official Windows instructions. This plan does not delete models, a PostgreSQL database or the DriftSQL source directory.

Removing the local model service makes the currently configured local SQL generator and model-assisted QIM unavailable. The deterministic Month 3 demo and offline review/scoring checks can still run without Ollama. The full model-backed UI request flow needs the configured provider/models restored or a separately implemented and verified replacement. No automatic cloud fallback is configured.
