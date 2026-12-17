# Month 5 paired evaluation protocol

Status: development tooling implemented; annotation and research-configuration review pending. This protocol follows Production Blueprint Section 59. The current development model is SQLCoder, as recorded in the Month 4 handoff; it is not a reproduction of a historical paper configuration using another model.

## Runtime comparison

Use the same original question, request/access identity, predicted R(q) and prepared INITIAL EvidenceSnapshot for B5 and B6. Common format and mandatory environment-access filtering occur before the split. B5 preserves the complete prepared baseline evidence and bypasses EEVA. B6 uses real EEVA and logs every recovery snapshot as a later treatment output. Gold decisions, Gold R(q), reference SQL and condition labels are not passed to either runtime entry point.

The common downstream path is join planning -> actual SQL generation -> full Stage 2/correction -> optional controlled execution. Both modes use the same provider/decode settings, source/input versions, prompt construction, planner/validator/corrector code, correction bound, execution environment and limits. Fingerprints are compared before and after each mode. A configuration drift invalidates the pair; a partly written run is not a completed observation.

Common access filtering removes protected facts even for B5. It does not simulate an EEVA decision. B5 may still propose a candidate from incomplete evidence, while Stage 2 and fresh live permissions remain mandatory before execution. B6's earlier permission rejection and generator-not-called behavior are recorded separately.

The same prompt construction does not mean forcing treatment-produced evidence to be identical. B6 can select validated evidence or recover current facts; B5 retains its baseline payload. Literal prompts and response schemas are saved for inspection. When the supplied facts are identical, model prompts must be identical despite different audit IDs; a regression checks this. Audit-only run IDs are omitted in the common model-facing projection, while full trace/context bindings remain intact. Evidence values and source/version/authority fields are not removed from the baseline to improve its results.

Both execution orders are supported. Preregister a balanced order/seed before held-out runs to avoid assigning cold-start/cache cost to one mode systematically. Keep the database contents and role policies stable during a pair and record the database/schema/source versions. Per-pair shared preparation time is measured once and reported separately from measured mode/stage times. It must not silently be charged to only one mode. For externally preprepared development inputs, preparation time is unknown, not a measured zero.

## Commands

From the activated project terminal:

```powershell
python -B scripts/month5_pair.py --inventory
python -B scripts/month5_pair.py --question "What is the average order-item price?" --gate-only --prompt-password
```

The second command prompts privately for PostgreSQL credentials and checks real common preparation/EEVA without any model or result-query call. A healthy clean case should show B5 BASELINE_READY with no EEVA prediction, and B6 EVIDENCE_READY with GENERATE. This is not a confusion-matrix observation without an independently reviewed gold label.

For an actual live development generation/execution pair:

```powershell
python -B scripts/month5_pair.py --question "What is the average order-item price?" --execute --max-rows 5 --prompt-password
```

Each ready mode can make a several-minute local CPU model call. Repairs share the same maximum-two bound. `--order b6-first` changes the logged order, and `--no-recovery` is a development/ablation setting that must be frozen before a study. Row requests require explicit columns or remain unresolved. The CLI supports the existing optional QIM model for full runs; `--deterministic-qim` disables it and gate-only mode always makes no model calls.

Outputs are under experiments/results/month5_pairs/<pair_id>/ unless --output-root is supplied. Files include the original request/interpretation, predicted analysis, prepared/initial snapshot and independent validation context, paired configurations/order, B5 and B6 trace directories, raw results.csv and pair_result.json. B6 directories include initial/recovery EEVA results, conflicts/plans and recovery snapshots. Generated candidates remain PENDING objects; separate validation/execution artifacts determine approval.

Connections, passwords and driver exception text are not serialized. The supplied local role presets and existing read-only execution controls remain in force. No automatic inference retry, paid fallback or model download is added.

## Dataset and annotation entry gate

The existing 20-question Gold R(q) set and 60-base/300-case synthetic benchmark are development material already examined during implementation. Preserve their provenance and results. Do not rename them held-out, treat engineering tests as evaluation cases or repeat them to reach an arbitrary sample size.

The blueprint's minimum expanded corpus is 60-80 base questions and approximately 300-400 variants; choose and freeze the tier explicitly. Corpus size and held-out size must be reported separately. All variants/paraphrases of a semantic base-question family belong to one split. Exact normalized text must not be hidden behind different base IDs. Automatic text checks do not detect every paraphrase; family review is still required. Development/tuning partitions do not imply that this project fine-tunes the pretrained LLM.

The offline review gate expects:

- Dataset ID, kind=held_out_evaluation, runtime_use=false, split_frozen=true and a documented annotation version.
- A review object with status APPROVED, reviewed_by/reviewed_at provenance and defined_without_runtime_outputs=true. Code validates these supplied claims but cannot prove that an independent human review took place.
- Case ID, base_question_id, frozen train/development/held_out split and evidence-condition label.
- A runtime object containing only question, database_id, an allowed database_role and optional explicit columns. Case IDs, gold labels, gold structured intents, gold obligations and reference SQL are not runtime fields.
- Separate gold annotations for the initial EEVA decision, reviewed Gold R(q), conflict/reason/permission facts and reference SQL/accepted interpretations where applicable. Gold facts must be justified from the schema, approved source policy and independently documented scenario, not copied from an observed EEVA prediction.

The current gate checks decision-label/readiness metadata and grouped splits. The offline recorded-outcome scorer is implemented and tested, with additional per-case/base review and scoring-protocol gates. Reference-result equivalence and the batch condition driver are not implemented yet; execution accuracy remains unavailable without independently reviewed complete results. Approval flags are never generated automatically by the runner. See [MONTH5_METRICS.md](MONTH5_METRICS.md).

The separate packet `datasets/month5/olist_challenge_draft_v1/` now proposes 60 questions and 300 cases for review. It has no approved labels, frozen split, runtime predictions or materialized scenario inputs. `python -B scripts/month5_review.py audit` checks its structure without a model/database call. Follow [MONTH5_DATASET_REVIEW.md](MONTH5_DATASET_REVIEW.md) to review meanings, independent labels/SQL, source scenarios, recovery and overlap with exposed development families. The authoring tool refuses to overwrite an existing packet and cannot grant review approval.

## Measurement policy to review and freeze

- EEVA confusion matrices use the reviewed initial gold decision and B6's initial EEVA decision. Final post-recovery EEVA results, downstream SQL rejections and QIM-precheck rejections are separate outcomes. B5 has no EEVA class prediction.
- Report support, correct/total counts, errors/abstentions and denominators. Specify FAR/FRR and error handling before looking at held-out outcomes; do not silently drop failures. Permission-denial detection and unsafe-generation flags require independent gold policy facts.
- Record initial CLARIFY entries, actual successful source/user-answer recovery, exhausted/unresolved cases and completed cycles. The current automatic recovery path uses approved source reloads; it does not manufacture a user answer from gold intent or override denied permissions/source facts.
- Execution accuracy requires independently reviewed reference SQL or accepted results on the same database state and a defined equivalence policy. Matching a truncated preview is not full execution accuracy. Missing references, unsupported equivalence or incomplete/truncated results must be reported as unavailable rather than correct.
- Retain condition-wise outcomes, conflict/reason-code assessments, SQL repair counts and per-stage latency. The recorded EEVA timing covers actual clarification/EEVA work; SQL validation/repair timing includes any repair-model calls. Query execution time is separate from execution-stage fresh validation and from total mode latency.
- Variants of a base question are correlated. Review paired base-question-cluster resampling for comparisons and confidence intervals; identify any supplementary case-level Wilson intervals as nominal. Report undefined metrics/zero denominators explicitly.

No historical Macro-F1, FAR/FRR, recovery percentage or execution-accuracy value is a target. Report measured outcomes after the independent-data and freeze gates pass, including negative results and remaining scope limits.
