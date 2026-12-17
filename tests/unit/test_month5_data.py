"""Dataset gates and leakage controls using small independent toy annotations."""
from copy import deepcopy
import pytest
from experiments.month5_data import dataset_readiness,runtime_question,split_by_base_question


def cases():
    return [{'case_id':f'{base}-{variant}','base_question_id':base,
        'runtime':{'question':question},'condition':'clean','gold':{'decision':'GENERATE'}}
        for base,question in [('a','Count orders'),('b','Count customers'),('c','Count sellers'),
            ('d','Count products'),('e','Count reviews')]
        for variant in range(2)]


def reviewed():
    values=cases();split=split_by_base_question(values)
    for case in values: case['split']=split['case_splits'][case['case_id']]
    return {'dataset_id':'toy-only','kind':'held_out_evaluation','runtime_use':False,'split_frozen':True,
        'review':{'status':'APPROVED','reviewed_by':'toy-reviewer','reviewed_at':'2026-12-05',
            'annotation_version':'toy-v1','defined_without_runtime_outputs':True},'cases':values}


def test_all_variants_of_a_question_stay_in_the_same_split():
    values=cases();result=split_by_base_question(values)
    assert result==split_by_base_question(list(reversed(values)))
    for base in {case['base_question_id'] for case in values}:
        assert len({result['case_splits'][case['case_id']] for case in values if case['base_question_id']==base})==1


def test_split_does_not_depend_on_gold_labels():
    first=cases();other=deepcopy(first)
    for case in other: case['gold']['decision']='REJECT'
    assert split_by_base_question(first)==split_by_base_question(other)


def test_differently_named_groups_cannot_hide_duplicate_question_text():
    values=cases();values[2]['runtime']['question']=' COUNT ORDERS? '
    with pytest.raises(ValueError,match='Duplicate question'): split_by_base_question(values)


def test_case_ids_must_be_unique():
    values=cases();values[1]['case_id']=values[0]['case_id']
    with pytest.raises(ValueError,match='Duplicate case'): split_by_base_question(values)


def test_gold_changes_never_change_the_runtime_input():
    case=cases()[0];other=deepcopy(case)
    other['gold']={'decision':'REJECT','sql':'SELECT secret','obligations':['gold-only']}
    assert runtime_question(case)==runtime_question(other)
    assert set(runtime_question(case).model_dump())=={'question','database_id','database_role','columns'}


def test_labels_or_structured_gold_intents_inside_runtime_inputs_are_rejected():
    for field in ('gold_decision','gold_sql','intent','gold_obligations'):
        case=deepcopy(cases()[0]);case['runtime'][field]='forbidden'
        with pytest.raises(ValueError): runtime_question(case)


def test_draft_review_cannot_pass_the_gate():
    data=reviewed();data['review']['status']='DRAFT'
    result=dataset_readiness(data,minimum_base_questions=3,minimum_cases=3)
    assert not result['ready_for_decision_evaluation']
    assert any('review' in blocker for blocker in result['blockers'])


def test_declared_review_and_grouped_splits_pass_only_the_decision_gate():
    result=dataset_readiness(reviewed(),minimum_base_questions=3,minimum_cases=3)
    assert result['ready_for_decision_evaluation']
    assert not result['execution_accuracy_ready']
    assert result['case_count']==10 and result['base_question_count']==5


def test_cross_split_variants_are_blocked():
    data=reviewed();data['cases'][1]['split']='held_out' if data['cases'][0]['split']!='held_out' else 'train'
    result=dataset_readiness(data,minimum_base_questions=3,minimum_cases=3)
    assert 'Base-question variants cross splits' in result['blockers']


def test_default_minimum_tier_cannot_be_satisfied_by_toy_data():
    result=dataset_readiness(reviewed())
    assert not result['ready_for_decision_evaluation']
    assert 'Below minimum base-question tier' in result['blockers']


@pytest.mark.parametrize('data',[None,[],{'cases':[None]},{'cases':[{'case_id':[],
    'base_question_id':[],'split':[],'gold':[],'runtime':{},'condition':[]}]}])
def test_malformed_inputs_are_blocked_instead_of_becoming_ready(data):
    result=dataset_readiness(data)
    assert not result['ready_for_decision_evaluation'] and result['blockers']
