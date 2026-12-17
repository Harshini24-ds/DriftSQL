"""Independent arithmetic examples; not DriftSQL benchmark measurements."""
from copy import deepcopy
import csv
import json
from pathlib import Path

import pytest

from experiments.month5_metrics import cluster_intervals, observation_from_pair, score_cases, wilson95
from experiments.month5_reporting import scoring_readiness, score_run, status_report, write_report
from experiments.month5_review import read_corpus

ROOT = Path(__file__).resolve().parents[2]


def examples():
    # Six hand-countable observations: rows gold, columns predicted.
    # G:[1,0,1], C:[1,1,0], R:[0,1,1]. No implementation labels are used.
    gold = ['GENERATE', 'GENERATE', 'CLARIFY', 'CLARIFY', 'REJECT', 'REJECT']
    pred = ['GENERATE', 'REJECT', 'GENERATE', 'CLARIFY', 'CLARIFY', 'REJECT']
    cases = [dict(case_id=str(i), base_question_id='family-' + str(i // 2), condition='toy',
        gold=dict(decision=label, permission_denied=label == 'REJECT', mandatory_conflict=label == 'CLARIFY',
            reason_code_status='REVIEWED_EXACT_SET', reason_codes=['gold-' + label], recovery={'recoverable':label == 'CLARIFY'}))
        for i, label in enumerate(gold)]
    observations = [dict(case_id=str(i), initial_eeva_decision=label, final_eeva_decision=label,
        initial_reason_codes=['gold-' + gold[i]], final_eeva_reason_codes=[],
        initial_conflict_detected=i in (2, 4), clarification_cycles=0,
        timings_ms={'B6.eeva_initial':float(i)}) for i, label in enumerate(pred)]
    return cases, observations


def score(cases, observations):
    return score_cases(cases, observations, resamples=100, seed=7)


def test_confusion_precision_recall_f1_and_error_rate_denominators():
    cases, observations = examples()
    decision = score(cases, observations)['decision']
    assert decision['correct'] == 3 and decision['total'] == 6
    assert decision['accuracy'] == .5 and decision['macro_f1'] == .5
    assert decision['confusion_matrix']['GENERATE'] == {'GENERATE':1,'CLARIFY':0,'REJECT':1}
    for label, result in decision['per_class'].items():
        assert result['support'] == 2
        assert result['precision'] == result['recall'] == result['f1'] == .5
    assert decision['far']['numerator'] == 1 and decision['far']['denominator'] == 4
    assert decision['far']['estimate'] == .25
    assert decision['frr']['numerator'] == 1 and decision['frr']['denominator'] == 2
    assert decision['frr']['estimate'] == .5


def test_missing_prediction_remains_in_support_and_is_not_a_reject():
    cases, observations = examples()
    observations.pop(0)
    result = score(cases, observations)['decision']
    assert result['total'] == 6 and result['correct'] == 2
    assert result['accuracy'] == pytest.approx(2 / 6)
    assert result['missing_prediction_by_gold']['GENERATE'] == 1
    assert result['confusion_matrix']['GENERATE']['REJECT'] == 1
    assert result['per_class']['GENERATE']['support'] == 2
    assert result['per_class']['GENERATE']['recall'] == 0
    assert result['frr']['estimate'] is None
    assert result['frr']['missing_outcome_bounds'] == [.5, 1]
    assert result['far']['estimate'] == .25


def test_missing_unreliable_prediction_does_not_become_zero_far():
    cases, observations = examples()
    observations = [o for o in observations if o['case_id'] != '2']
    result = score(cases, observations)['decision']['far']
    assert result['estimate'] is None and result['nominal_wilson_ci95'] is None
    assert result['missing_outcome_bounds'] == [0, .25]


def test_zero_denominators_and_unrepresented_class_are_unavailable():
    cases, observations = examples()
    result = score(cases[:1], observations[:1])['decision']
    assert result['accuracy'] == 1
    assert result['far']['estimate'] is None
    assert result['per_class']['CLARIFY']['precision'] is None
    assert result['per_class']['CLARIFY']['f1'] is None
    assert result['macro_f1'] is None
    assert result['cluster_uncertainty']['metrics']['accuracy']['ci95'] is None


def test_zero_observed_error_does_not_have_a_zero_width_wilson_interval():
    low, high = wilson95(0, 10)
    assert low == pytest.approx(0) and .27 < high < .28
    assert wilson95(0, 0) is None
    assert wilson95(10, 10)[0] < 1


@pytest.mark.parametrize('successes,total', [(1, 0), (-1, 1), (1.0, 2), (True, 2)])
def test_invalid_interval_counts_are_rejected(successes, total):
    with pytest.raises(ValueError):
        wilson95(successes, total)


def test_cluster_intervals_are_deterministic_under_input_reordering():
    cases, observations = examples()
    first = score(cases, observations)['decision']['cluster_uncertainty']
    second = score(list(reversed(cases)), list(reversed(observations)))['decision']['cluster_uncertainty']
    assert first == second
    assert first['family_count'] == 3
    assert first['metrics']['accuracy']['valid_resamples'] == 100


def test_condition_metrics_keep_their_actual_counts():
    cases, observations = examples()
    for case in cases[:2]:
        case['condition'] = 'other'
    report = score(cases, observations)
    assert report['by_condition']['other']['total'] == 2
    assert report['by_condition']['toy']['total'] == 4


def test_unsupported_precheck_gold_is_excluded_without_inventing_eeva_prediction():
    cases, observations = examples()
    cases[0]['gold']['eeva_applicable'] = False
    report = score(cases, observations)
    assert report['precheck_or_non_eeva_cases_excluded'] == 1
    assert report['decision']['total'] == 5


def test_reason_code_subsets_cannot_be_reported_as_exact_set_accuracy():
    cases, observations = examples()
    cases[0]['gold']['reason_code_status'] = 'PROPOSED_SUBSET_NOT_EXACT_SET'
    report = score(cases, observations)['reason_codes']
    assert report['annotated'] == 5 and report['missing_annotations'] == 1
    assert report['exact_set_accuracy'] == 1


def test_missing_reason_prediction_counts_as_incorrect():
    cases, observations = examples()
    del observations[0]['initial_reason_codes']
    report = score(cases, observations)['reason_codes']
    assert report['annotated'] == 6 and report['exact_matches'] == 5
    assert report['exact_set_accuracy'] == pytest.approx(5 / 6)


def test_conflict_binary_counts_and_missing_values_are_explicit():
    cases, observations = examples()
    report = score(cases, observations)['conflict_detection']
    assert (report['observed_tp'], report['observed_fp'], report['observed_fn'], report['observed_tn']) == (1, 1, 1, 3)
    assert report['precision'] == report['recall'] == report['f1'] == .5
    del observations[0]['initial_conflict_detected']
    report = score(cases, observations)['conflict_detection']
    assert report['missing_predictions'] == 1 and report['f1'] is None


def test_permission_false_permit_uses_gold_denials_not_all_rejects():
    cases, observations = examples()
    observations[4]['initial_eeva_decision'] = 'GENERATE'
    observations[5]['initial_reason_codes'] = ['PERMISSION_DENIED']
    report = score(cases, observations)['permission_denial_detection']
    assert report['positive_support'] == 2
    assert report['recall'] == .5
    assert report['false_permit']['numerator'] == 1
    assert report['false_permit']['denominator'] == 2


def test_recovery_gate_outcomes_do_not_claim_correct_sql():
    cases, observations = examples()
    observations[3].update(final_eeva_decision='GENERATE', clarification_cycles=2)
    observations[4].update(final_eeva_decision='REJECT', clarification_cycles=1,
        final_eeva_reason_codes=['RECOVERY_NO_PROGRESS','RECOVERY_EXHAUSTED'])
    report = score(cases, observations)['recovery']
    assert report['entered_clarify'] == 2 and report['final_generate'] == report['final_reject'] == 1
    assert report['reviewed_recoverable_entries'] == 1
    assert report['evidence_gate_recovery_rate'] == 1
    assert report['recovery_exhausted'] == report['no_progress'] == 1
    assert report['completed_cycles']['histogram'] == {'1':1, '2':1}
    assert 'Correct SQL/result recovery' in report['note']


def test_cycles_and_timings_are_not_filled_with_synthetic_zero():
    cases, observations = examples()
    observations[3]['clarification_cycles'] = None
    observations[0]['timings_ms'] = {}
    report = score(cases, observations)
    assert report['recovery']['completed_cycles']['missing'] == 1
    assert report['latency_ms']['B6.eeva_initial']['count'] == 5
    assert report['latency_ms']['B5.query_execution_ms']['mean'] is None


@pytest.mark.parametrize('change', [dict(clarification_cycles=3), dict(clarification_cycles=True),
    dict(timings_ms={'B6.eeva_initial':float('nan')}), dict(timings_ms={'B6.eeva_initial':-1}),
    dict(initial_conflict_detected='false'), dict(initial_eeva_decision='PASS')])
def test_invalid_observation_values_are_rejected(change):
    cases, observations = examples()
    observations[0].update(change)
    with pytest.raises(ValueError):
        score(cases, observations)


def test_duplicate_or_unknown_case_observations_cannot_inflate_support():
    cases, observations = examples()
    with pytest.raises(ValueError, match='duplicate'):
        score(cases, observations + observations[:1])
    observations[0]['case_id'] = 'not-a-case'
    with pytest.raises(ValueError, match='Unknown'):
        score(cases, observations)


def test_execution_success_is_not_execution_accuracy():
    cases, observations = examples()
    observations[0]['execution_status'] = 'EXECUTED'
    report = score(cases, observations)['execution_accuracy']
    for mode in report.values():
        assert mode['compared'] == 0 and mode['accuracy_among_compared'] is None
        assert mode['end_to_end_execution_accuracy'] is None


def test_unreviewed_or_partial_execution_comparisons_are_not_counted():
    cases, observations = examples()
    base = dict(status='COMPARED', equivalent=True, reference_reviewed=False,
        database_state_match=True, complete_results=True,
        candidate_result_sha256='a'*64, reference_result_sha256='b'*64, policy_version='toy-v1')
    observations[0]['execution_equivalence'] = {'B5':base}
    assert score(cases, observations)['execution_accuracy']['B5']['compared'] == 0
    base.update(reference_reviewed=True, complete_results=False)
    assert score(cases, observations)['execution_accuracy']['B5']['compared'] == 0
    base['complete_results'] = True
    result = score(cases, observations)['execution_accuracy']['B5']
    assert result['correct'] == result['compared'] == 1
    assert result['end_to_end_execution_accuracy'] is None


def test_current_draft_cannot_be_scored_or_approved_by_the_reporting_tool():
    corpus = read_corpus(ROOT / 'datasets/month5/olist_challenge_draft_v1')
    before = deepcopy(corpus)
    report = status_report(corpus)
    assert not report['metrics_computed']
    assert not report['readiness']['ready_for_recorded_decision_scoring']
    with pytest.raises(ValueError, match='blocked'):
        score_run(corpus, {}, split='held_out')
    assert corpus == before


def test_global_approval_flag_does_not_approve_draft_case_or_base_annotations():
    corpus = read_corpus(ROOT / 'datasets/month5/olist_challenge_draft_v1')
    corpus['review'].update(status='APPROVED', reviewed_by='toy-only', reviewed_at='toy-date')
    result = scoring_readiness(corpus)
    assert not result['ready_for_recorded_decision_scoring']
    assert any('Per-case' in b for b in result['blockers'])
    assert any('Base-question' in b for b in result['blockers'])


def test_json_and_csv_include_all_missing_observations_without_overwriting(tmp_path):
    cases, observations = examples()
    report = score(cases, observations[1:])
    target = tmp_path / 'report'
    write_report(report, target)
    with (target / 'results.csv').open(newline='', encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 6
    assert rows[0]['predicted_decision'] == '' and rows[0]['observation_present'] == 'False'
    assert 'per_case' not in json.loads((target / 'summary.json').read_text())
    with pytest.raises(FileExistsError):
        write_report(report, target)


def test_loading_actual_pair_uses_initial_eeva_not_downstream_rejection(tmp_path):
    # Small synthetic trace files test the reader's boundary, not model performance.
    from hashlib import sha256
    from experiments.month5_metrics import canonical
    root = tmp_path
    snapshot = {'snapshot_id':'s', 'evidence_items':[]}
    digest = sha256(canonical(snapshot).encode()).hexdigest()
    request = {'question':'toy question', 'database_id':'olist_primary',
        'access_context':{'database_role':'driftsql_olist_reader'}}
    common = dict(initial_snapshot_id='s', initial_snapshot_sha256=digest, runtime={'model':'toy'})
    modes = {mode:dict(trace_id=mode.lower(), stage_latency_ms={}, clarification_cycles=0,
        initial_eeva_decision='GENERATE' if mode == 'B6' else None,
        final_eeva_decision='GENERATE' if mode == 'B6' else None,
        status='REJECTED', reason_codes=['SQL_UNRECOVERABLE']) for mode in ('B5','B6')}
    result = dict(pair_id='p', status='PAIR_RECORDED', modes=modes,
        configuration_match=True, gold_labels_used_by_runtime=False,
        initial_snapshot_id='s', initial_snapshot_sha256=digest)
    def save(name, value):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
    save('request.json', request)
    save('pair_result.json', result)
    save('pair_configuration.json', {'configurations':{
        mode:dict(common, eeva_enabled=mode == 'B6') for mode in ('B5','B6')}})
    for name in ('initial_snapshot.json', 'B5/b5/initial_snapshot.json', 'B6/b6/initial_snapshot.json'):
        save(name, snapshot)
    save('B6/b6/eeva_0.json', {'decision':'GENERATE','snapshot_id':'s','reason_codes':['ALL_MANDATORY_EVIDENCE_PASS']})
    save('B6/b6/conflicts_0.json', {'findings':[]})
    case = {'case_id':'toy', 'runtime':{'question':'toy question'}}
    observation = observation_from_pair(case, root)
    assert observation['initial_eeva_decision'] == 'GENERATE'
    assert observation['initial_reason_codes'] == ['ALL_MANDATORY_EVIDENCE_PASS']
    assert observation['initial_conflict_detected'] is False
    case['runtime']['question'] = 'different'
    with pytest.raises(ValueError, match='request'):
        observation_from_pair(case, root)
