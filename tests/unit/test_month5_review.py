"""Annotation-tool checks; these are not performance observations."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest
import sqlglot
from sqlglot import exp

from experiments.month5_data import runtime_question
from experiments.month5_review import audit_corpus, draft_corpus, read_corpus, write_review_packet

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def corpus():
    return draft_corpus(ROOT)


def test_actual_schema_resolves_every_reference_sql_table_column_and_grouping(corpus):
    schema = json.loads((ROOT / 'artifacts/schema_snapshot.json').read_text())
    columns = {t['table_name']: {c['column_name'] for c in t['columns']} for t in schema['tables']}
    for question in corpus['base_questions']:
        tree = sqlglot.parse_one(question['reference_sql'], read='postgres')
        assert isinstance(tree, exp.Select)
        aliases = {t.alias_or_name: t.name for t in tree.find_all(exp.Table)}
        assert all(t.db == 'olist_raw' and t.name in columns for t in tree.find_all(exp.Table))
        for column in tree.find_all(exp.Column):
            assert column.table in aliases
            assert column.name in columns[aliases[column.table]]
        assert not list(tree.find_all(exp.Star))
        assert len(list(tree.find_all(exp.Join))) == len(question['semantics']['join_edges'])
        groups = tree.args.get('group')
        if question['semantics']['dimension']:
            assert len(groups.expressions) == 1
            assert groups.expressions[0].sql() == question['semantics']['dimension'].removeprefix('olist_raw.')
        else:
            assert groups is None


def test_draft_has_all_eight_conditions_without_claiming_metrics_or_approval(corpus):
    report = audit_corpus(corpus, ROOT)
    assert report['structural_audit_passed']
    assert report['base_question_count'] == 60 and report['case_count'] == 300
    assert report['condition_counts'] == dict(clean=38, missing=38, stale=38, ambiguous=38,
        conflicting=37, **{'relationship-change':37, 'permission-denied':37, 'combined':37})
    assert report['evaluation_metrics'] == 'NOT_COMPUTED'
    assert not report['readiness']['ready_for_decision_evaluation']
    assert corpus['review']['status'] == 'DRAFT' and not corpus['split_frozen']
    assert not corpus['scenario_materialization_ready'] and not corpus['predictions_generated']


def test_each_condition_contains_counterexamples_to_condition_label_shortcuts(corpus):
    profiles = corpus['scenario_profiles']
    for condition in ('missing', 'stale', 'ambiguous', 'conflicting', 'relationship-change', 'permission-denied', 'combined'):
        decisions = {p['proposed_decision'] for p in profiles if p['condition'] == condition}
        assert 'GENERATE' in decisions and len(decisions) > 1
    used = {c['scenario']['profile_id'] for c in corpus['cases']}
    assert used == {p['profile_id'] for p in profiles}


def test_labels_are_offline_and_runtime_input_cannot_smuggle_scenarios(corpus):
    case = deepcopy(corpus['cases'][0])
    original = runtime_question(case)
    case['gold']['decision'] = 'REJECT'
    case['scenario'] = {'arbitrary_gold_leak':'do not forward'}
    assert runtime_question(case) == original
    case['runtime']['scenario'] = case['scenario']
    with pytest.raises(ValueError):
        runtime_question(case)


def test_gold_authoring_does_not_import_or_invoke_runtime_modules():
    code = """
import sys
from pathlib import Path
from experiments.month5_review import draft_corpus
draft_corpus(Path.cwd())
bad=[name for name in sys.modules if name.startswith(('src.query_intelligence','src.eeva','src.clarification','src.retrieval','src.text_to_sql'))]
assert not bad,bad
"""
    run = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_authoring_does_not_relabel_known_questions_as_unseen(corpus):
    for q in corpus['base_questions']:
        assert q['novelty_review']['status'] == 'PENDING'
        assert q['novelty_review']['candidate_old_overlaps']
        assert q['review']['reviewed_by'] is None
    assert {case['split'] for case in corpus['cases']} == {'UNASSIGNED'}


def test_recovery_annotations_do_not_count_initial_clarify_as_success(corpus):
    profiles = {p['profile_id']: p for p in corpus['scenario_profiles']}
    assert profiles['F3']['proposed_decision'] == 'CLARIFY'
    assert profiles['F3']['recovery']['expected'] == 'no_progress_rejects'
    assert profiles['X3']['recovery']['proposed_completed_cycles'] == 2
    assert profiles['A2']['recovery']['expected'] == 'unresolved_without_answer'
    assert profiles['P0']['recovery']['expected'] == 'not_needed'


def test_missing_required_relationship_is_not_injected_into_single_table_queries(corpus):
    bases = {q['question_id']:q for q in corpus['base_questions']}
    for case in corpus['cases']:
        if case['condition'] == 'relationship-change' and not bases[case['base_question_id']]['semantics']['join_edges']:
            assert case['scenario']['profile_id'] == 'L2'
            assert case['gold']['decision'] == 'GENERATE'


def test_packet_roundtrip_and_no_silent_overwrite(tmp_path):
    path = tmp_path / 'review'
    result = write_review_packet(ROOT, path)
    loaded = read_corpus(path)
    assert audit_corpus(loaded, ROOT)['condition_counts'] == result['condition_counts']
    blind = json.loads((path / 'blind_review.json').read_text())
    assert all(c['independent_initial_decision'] is None and 'gold' not in c for c in blind['cases'])
    assert all(q['independent_reference_sql'] is None and 'reference_sql' not in q for q in blind['questions'])
    before = (path / 'cases.jsonl').read_bytes()
    with pytest.raises(ValueError, match='overwrite'):
        write_review_packet(ROOT, path)
    assert (path / 'cases.jsonl').read_bytes() == before


def test_audit_detects_an_invented_field_and_label_in_runtime(corpus):
    data = deepcopy(corpus)
    data['base_questions'][0]['semantics']['measure'] = 'olist_raw.order_items.invented_price'
    data['cases'][0]['runtime']['gold_decision'] = 'GENERATE'
    result = audit_corpus(data, ROOT)
    assert not result['structural_audit_passed']
    assert any('unknown field' in e for e in result['errors'])
    assert any('contaminated runtime' in e for e in result['errors'])
