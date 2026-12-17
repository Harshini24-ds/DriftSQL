# Month 5 recorded-outcome scorer

The offline scorer reads recorded artifacts and produces a summary JSON plus case-level JSONL/CSV. It makes no QIM, EEVA, model or database calls. It does not approve annotations, freeze a split or generate predictions. The current 60-question/300-case draft is deliberately blocked from scoring.

Inspect readiness in the activated project terminal:

```powershell
python -B scripts/month5_score.py status
```

The command saves a new `experiments/results/month5_metrics/<id>/summary.json`. `READINESS_ONLY` and `metrics_computed=false` are expected until actual annotation review, scenario fidelity review, split/configuration freeze and recorded runs exist. Every unavailable metric is listed. No zero-valued accuracy is substituted for missing experiments.

## Implemented calculations

- Initial B6 EEVA confusion matrix, class support, precision/recall/F1, Macro-F1 and correct/total decision accuracy. B5 has no invented EEVA prediction. Unsupported gold precheck cases are excluded explicitly. Supported questions that fail before EEVA have missing predictions, not an invented REJECT.
- FAR = gold CLARIFY/REJECT predicted GENERATE divided by all gold CLARIFY/REJECT. FRR = gold GENERATE predicted CLARIFY/REJECT divided by all gold GENERATE. A missing eligible initial prediction makes that error-rate estimate unavailable; the report includes lower/upper missing-outcome bounds. Missing predictions remain incorrect for decision accuracy and recall.
- Nominal 95% Wilson intervals for proportions, including a nonzero upper bound when zero errors are observed. Primary accuracy/Macro-F1/FAR/FRR intervals resample complete reviewed semantic families using a seeded percentile bootstrap. Case variants are not independent trials. Requested/valid resample counts, family counts and the seed are recorded; fewer than two families cannot support a cluster interval. Diagnostic conflict/reason/recovery intervals beyond those explicitly returned are unavailable.
- Condition-wise decision metrics with actual denominators. Undefined class precision/recall/F1 is null; three-class Macro-F1 is unavailable if one class F1 is undefined. No absent-class value is silently filled to improve the macro average.
- Binary case-level conflict detection and active required-permission-denial detection; false permits use gold denials as their denominator. These do not measure target/fact-level conflict matching.
- Exact reason-set accuracy only where an independent complete reason set is reviewed. Draft required subsets cannot be used as complete labels.
- Observed CLARIFY entries, final GENERATE/REJECT/unresolved/missing outcomes, no-progress/exhaustion and completed-cycle distribution. The recovery denominator requires a separate reviewed `gold.recovery.recoverable` boolean. Reaching final GENERATE measures evidence-gate recovery, not correct SQL or a correct business answer.
- Measured stage/mode/query latency count, missing count, mean, median, p95 and range. Missing time is not filled with zero. B6 initial/recovery EEVA, SQL generation, full mode time and query execution remain separate; a single pair does not establish a speed advantage.

All rates are fractions; multiply by 100 for percentages. Exact reason sets, recoverability and detailed conflict facts still need annotation review. Whole-dataset end-to-end execution accuracy and correct-SQL recovery remain unavailable until reviewed reference SQL, complete bound result comparisons and the appropriate failure denominator are implemented/frozen. `EXECUTED`, SQL PASS, equal SQL text, equal answers from two modes and matching truncated previews do not establish execution accuracy. The numerical engine accepts separately bound full-result comparison records for future integration but does not run a reference query or manufacture such records.

## Artifact and review gates

Scoring requires the dataset-level review/split gate plus approved per-case labels/reviewer provenance, approved base-question semantics/Gold R(q), controlled scenario materialization readiness, and a frozen scoring protocol. These validate recorded claims; code cannot prove that human review happened. No flags are filled automatically.

The protocol object must name `version=month5-metrics-v1`, `status=FROZEN`, actual `frozen_by`/`frozen_at`, `missing_prediction_policy=incorrect_decision_unknown_error_rates`, an integer `bootstrap_resamples` in 100..10000, and an integer `bootstrap_seed`. Choose these before predictions. Do not edit the draft solely to satisfy these checks.

A future batch driver must write a run index with the frozen dataset fingerprint, explicit split, `configuration_frozen=true`, `predictions_accessed_gold=false`, frozen runtime configuration SHA256 and unique case-to-pair directory mappings. Each pair needs a `case_binding.json` associating case/dataset/scenario fingerprints with the materialized initial snapshot and reviewed materializer version/fidelity audit. These files are still a batch-driver task; they must describe actual materialization and cannot be reconstructed from desired gold outcomes.

The reader checks the recorded question/database/role, the actual shared B5/B6 configuration, initial snapshot content/hash in both modes, initial/final EEVA artifacts and configuration equality across pairs. Initial EEVA reasons are read from `eeva_0.json`; final downstream `SQL_UNRECOVERABLE` or `EXECUTED` is never used as an initial reason/class. Reusing one recorded pair for different cases or mixing split/configuration versions is rejected.

After the gates and a real recorded batch exist, the command shape is:

```powershell
python -B scripts/month5_score.py score --dataset <reviewed-dataset-directory> --run-index <recorded-run-index.json> --split held_out
```

Do not run that placeholder command as-is. The current packet has no valid recorded run index. Status checks are available now. A partial run is labeled `PARTIAL_RUN_DIAGNOSTIC`; missing cases stay visible in case outputs and denominators. Train/development reports are explicitly labeled as development, not held-out research results. New report directories are created without overwriting earlier results.
