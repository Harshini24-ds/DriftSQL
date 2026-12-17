"""Offline scoring of recorded outcomes; no pipeline, model or database calls.

All estimates use the supplied observations. Approval/freeze metadata is checked
by the reporting entry point; this numerical module cannot establish human review.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import statistics

LABELS = ('GENERATE', 'CLARIFY', 'REJECT')
SCORER_VERSION = 'month5-metrics-v1'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def dataset_fingerprint(data):
    return sha256(canonical(data).encode('utf-8')).hexdigest()


def _ratio(top, bottom):
    return top / bottom if bottom else None


def wilson95(successes, total):
    """Nominal binomial interval; correlated variants require cluster intervals."""
    if type(total) is not int or type(successes) is not int or not 0 <= successes <= total:
        raise ValueError('Wilson counts must be nonnegative integers with successes <= total')
    if total == 0:
        return None
    z = statistics.NormalDist().inv_cdf(0.975)
    p = successes / total
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / scale
    return [max(0.0, center - radius), min(1.0, center + radius)]


def _quantile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _decision_counts(rows):
    matrix = {gold: {pred: 0 for pred in LABELS} for gold in LABELS}
    missing = Counter({label: 0 for label in LABELS})
    for row in rows:
        if row['predicted_decision'] is None:
            missing[row['gold_decision']] += 1
        else:
            matrix[row['gold_decision']][row['predicted_decision']] += 1
    per_class = {}
    for label in LABELS:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in LABELS if other != label)
        fn = sum(matrix[label][other] for other in LABELS if other != label) + missing[label]
        per_class[label] = dict(support=tp + fn, predicted=sum(matrix[g][label] for g in LABELS),
            tp=tp, fp=fp, fn=fn, precision=_ratio(tp, tp + fp), recall=_ratio(tp, tp + fn),
            f1=_ratio(2 * tp, 2 * tp + fp + fn))
    f1s = [v['f1'] for v in per_class.values()]
    return dict(confusion_matrix=matrix, missing_prediction_by_gold=dict(missing), per_class=per_class,
        macro_f1=sum(f1s) / len(LABELS) if all(v is not None for v in f1s) else None,
        correct=sum(matrix[label][label] for label in LABELS), total=len(rows))


def _statistics(rows):
    counts = _decision_counts(rows)
    unreliable = [r for r in rows if r['gold_decision'] != 'GENERATE']
    reliable = [r for r in rows if r['gold_decision'] == 'GENERATE']
    def complete_rate(group, test):
        if not group or any(r['predicted_decision'] is None for r in group):
            return None
        return sum(test(r) for r in group) / len(group)
    return dict(accuracy=_ratio(counts['correct'], counts['total']), macro_f1=counts['macro_f1'],
        far=complete_rate(unreliable, lambda r:r['predicted_decision'] == 'GENERATE'),
        frr=complete_rate(reliable, lambda r:r['predicted_decision'] != 'GENERATE'))


def cluster_intervals(rows, *, resamples=2000, seed=20261210):
    """Resample entire semantic families; preserve all their evidence variants."""
    if type(resamples) is not int or not 100 <= resamples <= 10000:
        raise ValueError('Use 100..10000 prespecified bootstrap resamples')
    if type(seed) is not int:
        raise ValueError('Bootstrap seed must be an integer')
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['base_question_id']].append(row)
    families = sorted(grouped)
    values = {name:[] for name in ('accuracy', 'macro_f1', 'far', 'frr')}
    point = _statistics(rows)
    if len(families) >= 2:
        rng = random.Random(seed)
        # Stable case ordering makes the interval independent of file ordering.
        for group in grouped.values():
            group.sort(key=lambda r:r['case_id'])
        for _ in range(resamples):
            sample = [r for _ in families for r in grouped[rng.choice(families)]]
            for name, value in _statistics(sample).items():
                if value is not None:
                    values[name].append(value)
    return dict(method='semantic-base-question cluster percentile bootstrap', confidence=0.95,
        family_count=len(families), requested_resamples=resamples, seed=seed,
        metrics={name:dict(ci95=[_quantile(v, .025), _quantile(v, .975)]
                if point[name] is not None and v else None, valid_resamples=len(v))
            for name, v in values.items()},
        note='Not estimable with fewer than two reviewed families. Few clusters can give unstable intervals; these are not independent case samples.')


def _rate(group, predicate):
    missing = sum(r['predicted_decision'] is None for r in group)
    errors = sum(predicate(r) for r in group if r['predicted_decision'] is not None)
    return dict(numerator=errors, denominator=len(group), missing_predictions=missing,
        estimate=_ratio(errors, len(group)) if not missing else None,
        nominal_wilson_ci95=wilson95(errors, len(group)) if not missing else None,
        missing_outcome_bounds=[errors / len(group), (errors + missing) / len(group)] if group and missing else None,
        note='Rate is unavailable when an eligible initial prediction is missing; bounds show every missing outcome counted as no error versus an error.')


def decision_metrics(rows, *, resamples=2000, seed=20261210):
    counts = _decision_counts(rows)
    correct, total = counts['correct'], counts['total']
    observed = total - sum(counts['missing_prediction_by_gold'].values())
    return dict(**counts, accuracy=_ratio(correct, total),
        accuracy_nominal_wilson_ci95=wilson95(correct, total),
        observed_predictions=observed, accuracy_among_observed=_ratio(correct, observed),
        missing_prediction_policy='Incorrect for decision accuracy and recall; not silently converted to REJECT. FAR/FRR with missing eligible predictions are unavailable with bounds.',
        far=_rate([r for r in rows if r['gold_decision'] != 'GENERATE'], lambda r:r['predicted_decision'] == 'GENERATE'),
        frr=_rate([r for r in rows if r['gold_decision'] == 'GENERATE'], lambda r:r['predicted_decision'] != 'GENERATE'),
        cluster_uncertainty=cluster_intervals(rows, resamples=resamples, seed=seed),
        scale='All rates are fractions in [0,1]; multiply by 100 for percent. Undefined ratios are null.')


def _boolean_metrics(rows, gold_key, predicted_key):
    annotated = [r for r in rows if type(r.get(gold_key)) is bool]
    observed = [r for r in annotated if type(r.get(predicted_key)) is bool]
    tp = sum(r[gold_key] and r[predicted_key] for r in observed)
    fp = sum(not r[gold_key] and r[predicted_key] for r in observed)
    fn = sum(r[gold_key] and not r[predicted_key] for r in observed)
    tn = sum(not r[gold_key] and not r[predicted_key] for r in observed)
    complete = bool(annotated) and len(annotated) == len(observed)
    return dict(annotated=len(annotated), missing_annotations=len(rows) - len(annotated),
        missing_predictions=len(annotated) - len(observed), observed_tp=tp, observed_fp=fp,
        observed_fn=fn, observed_tn=tn, positive_support=sum(r[gold_key] for r in annotated),
        precision=_ratio(tp, tp + fp) if complete else None,
        recall=_ratio(tp, tp + fn) if complete else None,
        f1=_ratio(2 * tp, 2 * tp + fp + fn) if complete else None,
        accuracy=_ratio(tp + tn, len(annotated)) if complete else None,
        scope='Binary case-level detection, not per-fact/target matching. Rates unavailable if an annotated prediction is missing.')


def _reason_metrics(rows):
    annotated = [r for r in rows if r.get('gold_reason_codes') is not None]
    available = [r for r in annotated if r.get('initial_reason_codes') is not None]
    exact = sum(set(r['gold_reason_codes']) == set(r['initial_reason_codes']) for r in available)
    return dict(exact_matches=exact, annotated=len(annotated), missing_annotations=len(rows) - len(annotated),
        missing_predictions=len(annotated) - len(available),
        exact_set_accuracy=_ratio(exact, len(annotated)),
        nominal_wilson_ci95=wilson95(exact, len(annotated)),
        note='Only independently reviewed complete reason sets are eligible. Proposed required subsets are not exact-set annotations; a missing prediction counts as incorrect.')


def _distribution(values):
    present = [v for v in values if v is not None]
    if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in present):
        raise ValueError('Durations/cycle counts must be finite nonnegative numbers')
    return dict(count=len(present), missing=len(values) - len(present),
        mean=statistics.fmean(present) if present else None,
        median=statistics.median(present) if present else None,
        p95=_quantile(present, .95), min=min(present) if present else None, max=max(present) if present else None)


def _recovery(rows):
    entered = [r for r in rows if r['predicted_decision'] == 'CLARIFY']
    eligible = [r for r in entered if r.get('gold_recoverable') is True]
    successes = sum(r.get('final_eeva_decision') == 'GENERATE' for r in eligible)
    missing = sum(r.get('final_eeva_decision') is None for r in eligible)
    return dict(entered_clarify=len(entered), final_generate=sum(r.get('final_eeva_decision') == 'GENERATE' for r in entered),
        final_reject=sum(r.get('final_eeva_decision') == 'REJECT' for r in entered),
        unresolved_clarify=sum(r.get('final_eeva_decision') == 'CLARIFY' for r in entered),
        missing_final_outcome=sum(r.get('final_eeva_decision') is None for r in entered),
        recovery_exhausted=sum('RECOVERY_EXHAUSTED' in (r.get('final_eeva_reason_codes') or []) for r in entered),
        no_progress=sum('RECOVERY_NO_PROGRESS' in (r.get('final_eeva_reason_codes') or []) for r in entered),
        completed_cycles=dict(_distribution([r.get('clarification_cycles') for r in entered]),
            histogram=dict(sorted(Counter(str(r['clarification_cycles']) for r in entered if r.get('clarification_cycles') is not None).items()))),
        reviewed_recoverable_entries=len(eligible),
        missing_recoverability_annotations=sum(r.get('gold_recoverable') is None for r in entered),
        recoverable_entries_reaching_generate=successes,
        recoverable_entries_not_reaching_generate=len(eligible) - successes - missing,
        evidence_gate_recovery_rate=_ratio(successes, len(eligible)) if not missing else None,
        nominal_wilson_ci95=wilson95(successes, len(eligible)) if not missing else None,
        note='Final GENERATE measures evidence-gate recovery only. Correct SQL/result recovery requires reviewed execution equivalence and is not inferred here.')


def _execution(rows):
    modes = {}
    for mode in ('B5', 'B6'):
        comparisons = [r.get('execution_equivalence', {}).get(mode) for r in rows]
        available = [c for c in comparisons if isinstance(c, dict) and c.get('status') == 'COMPARED'
            and type(c.get('equivalent')) is bool and c.get('reference_reviewed') is True
            and c.get('database_state_match') is True and c.get('complete_results') is True
            and all(isinstance(c.get(k), str) and c[k] for k in ('candidate_result_sha256', 'reference_result_sha256', 'policy_version'))]
        correct = sum(c['equivalent'] for c in available)
        modes[mode] = dict(correct=correct, compared=len(available), total_cases=len(rows),
            unavailable=len(rows) - len(available), accuracy_among_compared=_ratio(correct, len(available)),
            nominal_wilson_ci95_among_compared=wilson95(correct, len(available)),
            end_to_end_execution_accuracy=None,
            note='No execution accuracy is inferred from EXECUTED, SQL PASS, equal SQL text or matching truncated previews. Missing references/comparisons remain unavailable; compared-only accuracy is not whole-dataset EX.')
    return modes


def _rows(cases, observations):
    indexed = {}
    ids = {case['case_id'] for case in cases}
    if len(ids) != len(cases):
        raise ValueError('Duplicate case IDs')
    for obs in observations:
        key = obs['case_id']
        if key not in ids or key in indexed:
            raise ValueError('Unknown or duplicate observation case ID')
        indexed[key] = obs
    output = []
    for case in cases:
        gold, obs = case['gold'], indexed.get(case['case_id'], {})
        if gold.get('eeva_applicable', True) is False:
            continue
        decision = obs.get('initial_eeva_decision')
        final = obs.get('final_eeva_decision')
        if gold.get('decision') not in LABELS or decision not in (*LABELS, None) or final not in (*LABELS, None):
            raise ValueError('Initial/final decision must be a supported label or missing')
        cycles = obs.get('clarification_cycles')
        if cycles is not None and (type(cycles) is not int or not 0 <= cycles <= 2):
            raise ValueError('Clarification cycles must be an integer in [0,2] or missing')
        for key in ('initial_reason_codes', 'final_eeva_reason_codes'):
            if obs.get(key) is not None and (not isinstance(obs[key], list) or any(not isinstance(v, str) for v in obs[key])):
                raise ValueError('Observed reason codes must be lists of strings or missing')
        for key in ('mandatory_conflict', 'permission_denied'):
            if gold.get(key) is not None and type(gold[key]) is not bool:
                raise ValueError('Gold detection facts require explicit booleans')
        if obs.get('initial_conflict_detected') is not None and type(obs['initial_conflict_detected']) is not bool:
            raise ValueError('Conflict predictions require explicit booleans')
        reason_annotation = gold.get('reason_codes') if gold.get('reason_code_status') == 'REVIEWED_EXACT_SET' else None
        if reason_annotation is not None and (not isinstance(reason_annotation, list) or any(not isinstance(v, str) for v in reason_annotation)):
            raise ValueError('Exact reason annotations must be lists of strings')
        recoverable = gold.get('recovery', {}).get('recoverable')
        if recoverable is not None and type(recoverable) is not bool:
            raise ValueError('Recoverability requires an explicit reviewed boolean')
        timings = obs.get('timings_ms', {})
        if not isinstance(timings, dict) or any(not isinstance(k, str) or
                (v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v < 0))
                for k, v in timings.items()):
            raise ValueError('Timing records must map names to finite nonnegative milliseconds or missing')
        if not isinstance(obs.get('execution_equivalence', {}), dict):
            raise ValueError('Execution comparisons must be a mode mapping')
        output.append(dict(case_id=case['case_id'], base_question_id=case['base_question_id'],
            condition=case['condition'], gold_decision=gold['decision'], predicted_decision=decision,
            observation_present=bool(obs), final_eeva_decision=final,
            initial_reason_codes=obs.get('initial_reason_codes'), final_eeva_reason_codes=obs.get('final_eeva_reason_codes'),
            gold_reason_codes=reason_annotation, gold_conflict=gold.get('mandatory_conflict'),
            predicted_conflict=obs.get('initial_conflict_detected'),
            gold_permission_denied=gold.get('permission_denied'),
            predicted_permission_denied='PERMISSION_DENIED' in obs['initial_reason_codes'] if obs.get('initial_reason_codes') is not None else None,
            gold_recoverable=recoverable, clarification_cycles=cycles,
            timings_ms=timings, execution_equivalence=obs.get('execution_equivalence', {})))
    return output


def score_cases(cases, observations, *, resamples=2000, seed=20261210):
    """Numerical engine, also used by explicit toy tests. CLI enforces review gates."""
    rows = _rows(cases, observations)
    condition_groups = defaultdict(list)
    for row in rows:
        condition_groups[row['condition']].append(row)
    permissions = _boolean_metrics(rows, 'gold_permission_denied', 'predicted_permission_denied')
    permissions['false_permit'] = _rate([r for r in rows if r.get('gold_permission_denied') is True],
        lambda r:r['predicted_decision'] == 'GENERATE')
    timing_keys = sorted({'B6.eeva_initial', 'B6.eeva_recovery', 'B5.elapsed_ms', 'B6.elapsed_ms',
        'B5.sql_generation', 'B6.sql_generation', 'B5.query_execution_ms', 'B6.query_execution_ms'}
        | {key for r in rows for key in r['timings_ms']})
    return dict(scorer_version=SCORER_VERSION, eeva_applicable_cases=len(rows),
        precheck_or_non_eeva_cases_excluded=len(cases) - len(rows), observations_supplied=len(observations),
        decision=decision_metrics(rows, resamples=resamples, seed=seed),
        by_condition={condition:decision_metrics(group, resamples=resamples, seed=seed) for condition, group in sorted(condition_groups.items())},
        conflict_detection=_boolean_metrics(rows, 'gold_conflict', 'predicted_conflict'),
        permission_denial_detection=permissions, reason_codes=_reason_metrics(rows), recovery=_recovery(rows),
        latency_ms={name:_distribution([r['timings_ms'].get(name) for r in rows]) for name in timing_keys},
        execution_accuracy=_execution(rows),
        uncertainty_note='Cluster intervals are primary for accuracy/Macro-F1/FAR/FRR. Supplementary Wilson intervals assume independent trials and are nominal for correlated variants. Other diagnostic uncertainty is not estimated.',
        unavailable_metrics=['Per-fact conflict matching without target-level annotations',
            'Correct SQL recovery without reviewed full-result equivalence',
            'Whole-dataset end-to-end execution accuracy until its eligible/failure denominator is frozen'],
        per_case=rows)


def observation_from_pair(case, directory):
    """Read actual initial EEVA artifacts, never downstream SQL rejection as G/C/R.

    Case IDs are assigned only in this offline join; the pair was run without gold.
    Reference-result comparison is a separate input and is not manufactured here.
    """
    directory = Path(directory)
    def read(name):
        return json.loads((directory / name).read_text(encoding='utf-8'))
    result = read('pair_result.json')
    request = read('request.json')
    runtime = case['runtime']
    if request['question'] != runtime['question'] or request['database_id'] != runtime.get('database_id', 'olist_primary') or request['access_context']['database_role'] != runtime.get('database_role', 'driftsql_olist_reader'):
        raise ValueError('Recorded request does not match the selected case runtime input')
    if result['status'] not in ('PAIR_RECORDED', 'STOPPED_BEFORE_PAIR'):
        raise ValueError('Partial/invalid pairs are not completed observations')
    b6 = result['modes']['B6']
    timings = {}
    for mode, outcome in result['modes'].items():
        for key, value in outcome.get('stage_latency_ms', {}).items():
            timings[mode + '.' + key] = value
        for key in ('elapsed_ms', 'query_execution_ms'):
            if outcome.get(key) is not None:
                timings[mode + '.' + key] = outcome[key]
    observation = dict(case_id=case['case_id'], pair_id=result['pair_id'],
        initial_eeva_decision=None, final_eeva_decision=None,
        initial_reason_codes=None, final_eeva_reason_codes=None, initial_conflict_detected=None,
        clarification_cycles=b6.get('clarification_cycles'), timings_ms=timings,
        runtime_configuration_sha256=None, initial_snapshot_sha256=result.get('initial_snapshot_sha256'))
    if result['status'] == 'STOPPED_BEFORE_PAIR':
        return observation
    if result.get('configuration_match') is not True or result.get('gold_labels_used_by_runtime') is not False:
        raise ValueError('Paired configuration/gold isolation was not confirmed')
    configs = read('pair_configuration.json')['configurations']
    if configs['B5'].get('eeva_enabled') is not False or configs['B6'].get('eeva_enabled') is not True:
        raise ValueError('Invalid B5/B6 mode flags')
    shared = [{k:v for k,v in configs[mode].items() if k != 'eeva_enabled'} for mode in ('B5', 'B6')]
    if shared[0] != shared[1]:
        raise ValueError('Actual paired configurations differ')
    observation['runtime_configuration_sha256'] = sha256(canonical(shared[0]['runtime']).encode('utf-8')).hexdigest()
    snapshot = read('initial_snapshot.json')
    digest = sha256(canonical(snapshot).encode('utf-8')).hexdigest()
    if snapshot['snapshot_id'] != result['initial_snapshot_id'] or digest != result['initial_snapshot_sha256']:
        raise ValueError('Saved initial snapshot does not match the pair binding')
    for mode in ('B5', 'B6'):
        trace_id = result['modes'][mode]['trace_id']
        if not isinstance(trace_id, str) or not trace_id.isalnum():
            raise ValueError('Invalid trace ID')
        if read(mode + '/' + trace_id + '/initial_snapshot.json') != snapshot:
            raise ValueError('Modes did not start with the same initial snapshot')
        if configs[mode]['initial_snapshot_id'] != snapshot['snapshot_id'] or configs[mode]['initial_snapshot_sha256'] != digest:
            raise ValueError('Configuration snapshot binding differs')
    trace = directory / 'B6' / b6['trace_id']
    first = trace / 'eeva_0.json'
    if not first.exists() and b6.get('initial_eeva_decision') is not None:
        raise ValueError('Recorded EEVA prediction is missing its initial evidence artifact')
    if first.exists():
        initial = json.loads(first.read_text(encoding='utf-8'))
        if initial['snapshot_id'] != result['initial_snapshot_id'] or initial['decision'] != b6['initial_eeva_decision']:
            raise ValueError('Initial EEVA artifact differs from the pair summary')
        observation.update(initial_eeva_decision=initial['decision'], initial_reason_codes=initial['reason_codes'])
        conflict_file = trace / 'conflicts_0.json'
        if conflict_file.exists():
            conflicts = json.loads(conflict_file.read_text(encoding='utf-8'))
            observation['initial_conflict_detected'] = bool(conflicts['findings'])
        files = sorted(trace.glob('eeva_[0-2].json'), key=lambda p:int(p.stem.split('_')[1]))
        final = json.loads(files[-1].read_text(encoding='utf-8'))
        if final['decision'] != b6['final_eeva_decision']:
            raise ValueError('Final EEVA artifact differs from the pair summary')
        observation.update(final_eeva_decision=final['decision'], final_eeva_reason_codes=final['reason_codes'])
    return observation
