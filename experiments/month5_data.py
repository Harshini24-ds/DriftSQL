"""Offline dataset inventory and review gates; no annotations enter runtime."""
from collections import Counter,defaultdict
from hashlib import file_digest
import json
from pathlib import Path
import random
import re
import unicodedata

from pydantic import BaseModel,ConfigDict
from typing import Literal


class RuntimeQuestion(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    question: str
    database_id: str='olist_primary'
    database_role: Literal['driftsql_olist_reader','driftsql_orders_limited']='driftsql_olist_reader'
    columns: tuple[str,...] | None=None


def runtime_question(case):
    """No case ID, gold decision/SQL/obligations or condition label is forwarded."""
    value=RuntimeQuestion.model_validate(case['runtime'])
    if not value.question.strip(): raise ValueError('Question must be nonempty')
    return value


def question_key(question):
    return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',question).casefold()))


def split_by_base_question(cases,*,seed=20261205,development_fraction=.2,held_out_fraction=.2):
    """Labels are unused. One entire base-question family belongs to one split."""
    if not 0<development_fraction<1 or not 0<held_out_fraction<1 or development_fraction+held_out_fraction>=1:
        raise ValueError('Split fractions must reserve all three partitions')
    ids=[case['case_id'] for case in cases]
    if len(ids)!=len(set(ids)): raise ValueError('Duplicate case IDs')
    groups=sorted({case['base_question_id'] for case in cases})
    if len(groups)<3: raise ValueError('At least three base-question groups are needed')
    owners={}
    for case in cases:
        key=question_key(runtime_question(case).question)
        if key in owners and owners[key]!=case['base_question_id']:
            raise ValueError('Duplicate question text has different base-question IDs')
        owners[key]=case['base_question_id']
    random.Random(seed).shuffle(groups)
    n_dev=max(1,round(len(groups)*development_fraction))
    n_test=max(1,round(len(groups)*held_out_fraction))
    if n_dev+n_test>=len(groups): raise ValueError('Not enough groups for a training partition')
    assignment={group:'development' if i<n_dev else 'held_out' if i<n_dev+n_test else 'train'
        for i,group in enumerate(groups)}
    return {'seed':seed,'assignment':dict(sorted(assignment.items())),
        'case_splits':{case['case_id']:assignment[case['base_question_id']] for case in cases},
        'group_counts':dict(Counter(assignment.values())),
        'meaning':'development/tuning partitions; this split does not imply LLM fine-tuning or independent gold review'}


def dataset_readiness(dataset,*,minimum_base_questions=60,minimum_cases=300):
    """Validate documented review/split claims; never manufacture approval."""
    if not isinstance(dataset,dict):
        return {'ready_for_decision_evaluation':False,'blockers':['Dataset must be an object'],
            'execution_accuracy_ready':False}
    blockers=[];cases=dataset.get('cases',[])
    if not isinstance(dataset.get('dataset_id'),str) or not dataset['dataset_id'].strip():
        blockers.append('Dataset ID is missing')
    if dataset.get('runtime_use') is not False: blockers.append('Gold data must have runtime_use=false')
    if dataset.get('kind')!='held_out_evaluation': blockers.append('Dataset is not declared for held-out evaluation')
    review=dataset.get('review',{})
    if not isinstance(review,dict): review={}
    if (review.get('status')!='APPROVED' or not all(isinstance(review.get(key),str) and review[key].strip()
            for key in ('reviewed_by','annotation_version','reviewed_at'))
            or review.get('defined_without_runtime_outputs') is not True):
        blockers.append('Independent annotation review/provenance is incomplete')
    if dataset.get('split_frozen') is not True: blockers.append('Split manifest is not frozen')
    if not isinstance(cases,list) or not cases:
        return {'ready_for_decision_evaluation':False,'blockers':[*blockers,'No cases'],
            'execution_accuracy_ready':False,'reason':'Reference SQL and result-equivalence scoring are not implemented in this gate'}
    if any(not isinstance(case,dict) for case in cases):
        return {'ready_for_decision_evaluation':False,'blockers':[*blockers,'Invalid case object'],
            'execution_accuracy_ready':False}
    ids=[case.get('case_id') for case in cases]
    if any(not isinstance(value,str) or not value.strip() for value in ids) or len(ids)!=len(set(ids)):
        blockers.append('Missing or duplicate case IDs')
    family_splits=defaultdict(set);text_families=defaultdict(set);conditions=Counter();gold=Counter();splits=Counter()
    for case in cases:
        if not isinstance(case,dict):
            blockers.append('Invalid case object');continue
        family=case.get('base_question_id')
        if not isinstance(family,str) or not family.strip():
            blockers.append('Missing base-question ID');family=None
        split=case.get('split')
        if not isinstance(split,str) or split not in {'train','development','held_out'}:
            blockers.append('Unknown split');split='INVALID'
        splits[split]+=1
        family_splits[family].add(split)
        try:
            question=runtime_question(case)
            text_families[question_key(question.question)].add(family)
        except (ValueError,KeyError,TypeError): blockers.append('Invalid or label-contaminated runtime input')
        annotation=case.get('gold',{})
        decision=annotation.get('decision') if isinstance(annotation,dict) else None
        if not isinstance(decision,str) or decision not in {'GENERATE','CLARIFY','REJECT'}:
            blockers.append('Missing reviewed gold EEVA decision');decision='UNSPECIFIED'
        condition=case.get('condition')
        if not isinstance(condition,str) or not condition.strip():
            blockers.append('Missing evidence condition');condition='UNSPECIFIED'
        gold[decision]+=1;conditions[condition]+=1
    if any(len(values)>1 for values in family_splits.values()): blockers.append('Base-question variants cross splits')
    if any(len(values)>1 for values in text_families.values()): blockers.append('Duplicate text has conflicting base-question IDs')
    if len(family_splits)<minimum_base_questions: blockers.append('Below minimum base-question tier')
    if len(cases)<minimum_cases: blockers.append('Below minimum case tier')
    if set(splits)!={'train','development','held_out'}:
        blockers.append('All three split partitions are required')
    return dict(ready_for_decision_evaluation=not blockers,blockers=sorted(set(blockers)),
        case_count=len(cases),base_question_count=len(family_splits),condition_counts=dict(conditions),
        gold_support=dict(gold),split_counts=dict(splits),
        execution_accuracy_ready=False,
        execution_accuracy_note='Reviewed reference SQL, allowed interpretations and a result-equivalence scorer are still required',
        review_note='This gate checks supplied review metadata; it cannot prove that a human review actually occurred')


def _hash(path):
    with path.open('rb') as handle: return file_digest(handle,'sha256').hexdigest()


def inventory_existing(root):
    """Preserve existing datasets, reporting their declared scope and provenance."""
    root=Path(root);records=[]
    gold_path=root/'datasets/gold_obligations/month2_gold_rq.json'
    if gold_path.exists():
        data=json.loads(gold_path.read_text(encoding='utf-8'))
        records.append(dict(path=gold_path.relative_to(root).as_posix(),sha256=_hash(gold_path),
            case_count=len(data.get('cases',[])),declared_status=data.get('annotation_status'),
            scope='existing development Gold R(q); not an unseen held-out set',
            reviewer_provenance_present=bool(data.get('review') or data.get('reviewed_by')),
            runtime_use=data.get('runtime_use')))
    directory=root/'evaluations/month3'
    if (directory/'manifest.json').exists():
        manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
        questions=json.loads((directory/'base_questions.json').read_text(encoding='utf-8'))
        counts=Counter();case_count=0
        with (directory/'cases.jsonl').open(encoding='utf-8') as handle:
            for line in handle:
                if line.strip():
                    case=json.loads(line);case_count+=1
                    counts[case.get('condition','UNSPECIFIED')]+=1
        records.append(dict(path='evaluations/month3',base_question_count=len(questions.get('questions',[])),
            case_count=case_count,condition_counts=dict(counts),scope=manifest.get('dataset_kind'),
            annotation_status=questions.get('annotation_status'),gold_independence=manifest.get('gold_independence'),
            sha256={name:_hash(directory/name) for name in ('manifest.json','base_questions.json','cases.jsonl')},
            suitable_as_new_held_out_set=False))
    return dict(existing_sources=records,new_held_out_dataset_ready=False,
        next_required=['independent annotations with review provenance','base-question grouped frozen splits',
            'reference SQL/result equivalence and metric protocol'],
        existing_files_modified=False)
