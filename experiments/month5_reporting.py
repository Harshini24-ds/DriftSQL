"""Review-gated file reporting for Month 5; scoring never runs the pipeline."""
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from experiments.month5_data import dataset_readiness
from experiments.month5_metrics import SCORER_VERSION, canonical, dataset_fingerprint, observation_from_pair, score_cases


def _reviewed(review):
    return isinstance(review, dict) and review.get('status') == 'APPROVED' and all(
        isinstance(review.get(k), str) and review[k].strip() for k in ('reviewed_by', 'reviewed_at'))


def scoring_readiness(data):
    readiness = dataset_readiness(data)
    blockers = list(readiness['blockers'])
    if data.get('scenario_materialization_ready') is not True:
        blockers.append('Controlled scenario materialization/fidelity review is incomplete')
    protocol = data.get('scoring_protocol', {})
    if not isinstance(protocol, dict):
        protocol = {}
    if (protocol.get('version') != SCORER_VERSION or protocol.get('status') != 'FROZEN'
            or not all(isinstance(protocol.get(k), str) and protocol[k].strip() for k in ('frozen_by', 'frozen_at'))
            or protocol.get('missing_prediction_policy') != 'incorrect_decision_unknown_error_rates'
            or type(protocol.get('bootstrap_resamples')) is not int or not 100 <= protocol['bootstrap_resamples'] <= 10000
            or type(protocol.get('bootstrap_seed')) is not int):
        blockers.append('Scoring protocol/version/uncertainty and missing-outcome policy is not reviewed and frozen')
    for case in data.get('cases', []):
        if case.get('gold', {}).get('status') != 'APPROVED' or not _reviewed(case.get('review')):
            blockers.append('Per-case gold annotation approval/provenance is incomplete')
            break
    questions = data.get('base_questions', [])
    if not questions or any(q.get('annotation_status') != 'APPROVED' or not _reviewed(q.get('review')) for q in questions):
        blockers.append('Base-question semantics/Gold R(q) review is incomplete')
    return dict(ready_for_recorded_decision_scoring=not blockers, blockers=sorted(set(blockers)),
        dataset_readiness=readiness,
        annotation_note='Checks documented claims only; code cannot prove a human review happened.',
        execution_accuracy_note='Reviewed, bound full-result equivalence is required separately; no EX is inferred from SQL PASS or EXECUTED.')


def status_report(data):
    return dict(scorer_version=SCORER_VERSION, status='READINESS_ONLY', dataset_id=data['dataset_id'],
        dataset_fingerprint=dataset_fingerprint(data), readiness=scoring_readiness(data),
        metrics_computed=False, model_calls=0, database_calls=0,
        unavailable_metrics={name:'No approved/frozen evaluation data and recorded run were scored.' for name in (
            'decision_accuracy', 'precision_recall_f1', 'macro_f1', 'far_frr_ci95',
            'condition_accuracy', 'conflict_detection', 'reason_accuracy', 'permission_detection',
            'recovery', 'latency', 'execution_accuracy')})


def score_run(data, index, *, split):
    readiness = scoring_readiness(data)
    if not readiness['ready_for_recorded_decision_scoring']:
        raise ValueError('Scoring blocked: ' + '; '.join(readiness['blockers']))
    if split not in ('train', 'development', 'held_out'):
        raise ValueError('Choose one frozen split explicitly; do not mix partitions')
    if index.get('dataset_fingerprint') != dataset_fingerprint(data) or index.get('split') != split:
        raise ValueError('Run index differs from the frozen dataset/split fingerprint')
    if index.get('configuration_frozen') is not True or index.get('predictions_accessed_gold') is not False:
        raise ValueError('Run configuration freeze and runtime gold isolation are not documented')
    selected = [c for c in data['cases'] if c['split'] == split]
    if not selected:
        raise ValueError('The chosen split has no cases')
    cases = {c['case_id']:c for c in selected}
    observations, seen_cases, seen_pairs = [], set(), set()
    entries = index.get('cases')
    if not isinstance(entries, list):
        raise ValueError('Run index must contain a cases list')
    expected_config = index.get('runtime_configuration_sha256')
    if not isinstance(expected_config, str) or len(expected_config) != 64 or any(c not in '0123456789abcdef' for c in expected_config):
        raise ValueError('The frozen run index needs a runtime configuration SHA256')
    for entry in entries:
        key = entry['case_id']
        if key not in cases or key in seen_cases:
            raise ValueError('Run index repeats a case or contains a case from another split')
        seen_cases.add(key)
        observation = observation_from_pair(cases[key], entry['pair_directory'])
        pair_root = Path(entry['pair_directory'])
        binding = json.loads((pair_root / 'case_binding.json').read_text(encoding='utf-8'))
        scenario_hash = sha256(canonical(cases[key]['scenario']).encode('utf-8')).hexdigest()
        if (binding.get('case_id') != key or binding.get('dataset_fingerprint') != index['dataset_fingerprint']
                or binding.get('scenario_sha256') != scenario_hash
                or binding.get('initial_snapshot_sha256') != observation['initial_snapshot_sha256']
                or binding.get('materialization_audit_passed') is not True
                or not isinstance(binding.get('materializer_version'), str) or not binding['materializer_version']):
            raise ValueError('Controlled scenario/case binding is absent or differs from this recorded observation')
        if observation['runtime_configuration_sha256'] not in (None, expected_config):
            raise ValueError('Runtime/model/configuration changed between recorded pairs')
        if observation['pair_id'] in seen_pairs:
            raise ValueError('One pair cannot be counted as several independent case observations')
        seen_pairs.add(observation['pair_id'])
        observations.append(observation)
    protocol = data['scoring_protocol']
    result = score_cases(selected, observations, resamples=protocol['bootstrap_resamples'], seed=protocol['bootstrap_seed'])
    result.update(dataset_id=data['dataset_id'], dataset_fingerprint=dataset_fingerprint(data),
        split=split, report_scope='held_out' if split == 'held_out' else 'development_not_held_out',
        status='RECORDED_RUN_SCORED' if len(entries) == len(selected) else 'PARTIAL_RUN_DIAGNOSTIC',
        selected_cases=len(selected), recorded_cases=len(entries), unrecorded_cases=len(selected) - len(entries),
        metrics_computed=True, model_calls_by_scorer=0, database_calls_by_scorer=0,
        generated_at=datetime.now(timezone.utc).isoformat(),
        caveat='Missing observations remain in decision denominators; partial diagnostics are not a completed benchmark.')
    return result


def write_report(report, output):
    """Write once, including missing observations rather than dropping CSV rows."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    summary = {k:v for k,v in report.items() if k != 'per_case'}
    (output / 'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    rows = report.get('per_case')
    if rows is not None:
        (output / 'results.jsonl').write_text(''.join(canonical(row) + '\n' for row in rows), encoding='utf-8')
        fields = ('case_id', 'base_question_id', 'condition', 'gold_decision', 'predicted_decision',
            'observation_present', 'final_eeva_decision', 'initial_reason_codes', 'final_eeva_reason_codes',
            'gold_reason_codes', 'gold_conflict', 'predicted_conflict', 'gold_permission_denied',
            'predicted_permission_denied', 'gold_recoverable', 'clarification_cycles', 'timings_ms', 'execution_equivalence')
        with (output / 'results.csv').open('x', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({k:canonical(v) if isinstance(v, (dict, list)) else v for k,v in row.items()})
    return output
