"""Bounded AST repair regressions; all provider/permission I/O are fixtures."""
import json
import pytest

from scripts import month3_demo as flow
from src.contracts.generation import make_baseline_bundle,prepare_initial_snapshot,require_validated_bundle
from src.join_reasoning import plan_joins
from src.query_intelligence.join_requirements import expand_join_requirements
from src.self_correction import correct_sql
from src.sql_validation import validate_candidate
from src.text_to_sql import generate_sql,GenerationSettings,ModelCompletion
from src.text_to_sql.models import SQLCandidate
from src.text_to_sql.record_count import derive_record_count

QUESTION='How many orders are there for each customer?'
SETTINGS=GenerationSettings(model='fixture',model_revision='fixed')
SOURCE=('SELECT c.customer_id,COUNT(o.order_id) AS order_count FROM olist_raw.customers c '
    'JOIN olist_raw.orders o ON c.customer_id=o.customer_id GROUP BY c.customer_id '
    'ORDER BY order_count DESC NULLS LAST')


@pytest.fixture
def parts():
    repository=flow.current_repository();adapter=flow.CatalogAdapter()
    analysis=expand_join_requirements(flow.make_analysis(QUESTION,repository),adapter.catalog)
    _,snapshot,context=flow.retrieve_snapshot(analysis,adapter,repository)
    session=flow.start_clarification(analysis,snapshot,context,timeout_seconds=3)
    bundle=require_validated_bundle(session.analysis,session.result)
    return analysis,bundle,plan_joins(analysis.intent,bundle)


def candidate(sql,parts):
    analysis,bundle,plan=parts
    class Provider:
        def complete(self,prompt,schema,settings):
            return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],
                selected_columns=[],assumptions=[])),model=settings.model,
                model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    return generate_sql(QUESTION,analysis.intent,bundle,plan,provider=Provider(),settings=SETTINGS)


class NoModel:
    def complete(self,*args): raise AssertionError('Unexpected model call')


@pytest.mark.parametrize('sql',[SOURCE,SOURCE.replace('COUNT(','pg_catalog.COUNT(')])
def test_explicit_derivation_preserves_raw_model_response_and_full_validation(parts,sql):
    analysis,bundle,plan=parts
    original=candidate(sql,parts)
    assert validate_candidate(original,analysis.intent,bundle,plan).status=='FAIL'
    derived=derive_record_count(original,analysis.intent,bundle,plan)
    assert derived and derived.derivation.source_candidate_id==original.candidate_id
    assert derived.raw_response_json==original.raw_response_json
    assert json.loads(derived.raw_response_json)['sql']==original.sql
    assert derived.sql!=original.sql and 'COUNT(*)' in derived.sql
    assert derived.model==original.model and derived.settings_json==original.settings_json
    assert derived.validation_status=='PENDING'
    reloaded=SQLCandidate.model_validate_json(derived.model_dump_json())
    checked=validate_candidate(reloaded,analysis.intent,bundle,plan)
    assert checked.status=='STRUCTURAL_PASS' and 'RECORD_COUNT_DERIVATION' in checked.checks_completed
    result=correct_sql(QUESTION,analysis.intent,bundle,plan,original,provider=NoModel(),settings=SETTINGS)
    assert result.status=='STRUCTURAL_ONLY' and len(result.attempts)==1
    assert result.attempts[0].kind=='RECORD_COUNT'


@pytest.mark.parametrize('sql',[
    SOURCE.replace('JOIN olist_raw.orders','LEFT JOIN olist_raw.orders'),
    SOURCE.replace('o.order_id','c.order_id'),
    SOURCE.replace('o.order_id','order_id'),
    SOURCE.replace('o.order_id','o.customer_id'),
    SOURCE.replace('o.order_id','DISTINCT o.order_id'),
    SOURCE.replace('o.order_id','COALESCE(o.order_id,0)'),
    SOURCE.replace(' GROUP BY'," WHERE o.order_id='x' GROUP BY"),
    SOURCE.replace('c.customer_id,COUNT','c.customer_id,COUNT(o.order_id),COUNT'),
    'DELETE FROM olist_raw.orders',
    'WITH x AS (SELECT customer_id FROM olist_raw.customers) '+SOURCE,
])
def test_unsupported_or_ambiguous_transformations_are_not_proposed(parts,sql):
    analysis,bundle,plan=parts
    assert derive_record_count(candidate(sql,parts),analysis.intent,bundle,plan) is None


@pytest.mark.parametrize('change',['sql','source_hash','source_id'])
def test_tampered_derivations_fail_context_binding(parts,change):
    analysis,bundle,plan=parts
    derived=derive_record_count(candidate(SOURCE,parts),analysis.intent,bundle,plan)
    if change=='sql':
        derived=derived.model_copy(update={'sql':derived.sql.replace('COUNT(*)','COUNT(1)')})
    else:
        field='source_sql_sha256' if change=='source_hash' else 'source_candidate_id'
        value='0'*64 if change=='source_hash' else 'forged-source'
        derived=derived.model_copy(update={'derivation':derived.derivation.model_copy(update={field:value})})
    checked=validate_candidate(derived,analysis.intent,bundle,plan)
    assert checked.status=='FAIL' and checked.diagnostics[0].code.value=='CONTEXT_MISMATCH'


@pytest.mark.parametrize(('sql','code'),[
    (SOURCE.replace('c.customer_id=o.customer_id','c.customer_id=o.order_id'),'JOIN_MISMATCH'),
    (SOURCE.replace(' GROUP BY'," WHERE o.customer_id='x' GROUP BY"),'FILTER_MISMATCH'),
    (SOURCE.replace('GROUP BY c.customer_id','GROUP BY o.customer_id'),'AGGREGATION_MISMATCH'),
])
def test_all_other_sql_contract_checks_still_apply(parts,sql,code):
    analysis,bundle,plan=parts
    original=candidate(sql,parts)
    derived=derive_record_count(original,analysis.intent,bundle,plan)
    # An extra use of the absent count field makes the rewrite ineligible.
    if derived is None:
        assert validate_candidate(original,analysis.intent,bundle,plan).status=='FAIL'
    else:
        checked=validate_candidate(derived,analysis.intent,bundle,plan)
        assert checked.status=='FAIL' and checked.diagnostics[0].code.value==code


def test_parent_grain_fanout_cannot_receive_the_record_count_repair(parts):
    analysis,bundle,_=parts
    intent=analysis.intent.model_copy(update={'entities':tuple(reversed(analysis.intent.entities))})
    analysis=analysis.model_copy(update={'intent':intent})
    prepared=prepare_initial_snapshot(analysis,bundle.evidence_snapshot(),
        can_read_evidence=lambda _:True,access_policy_version='fixture')
    baseline=make_baseline_bundle(analysis,prepared)
    parts=(analysis,baseline,plan_joins(intent,baseline))
    assert derive_record_count(candidate(SOURCE.replace('o.order_id','c.missing_id'),parts),
        intent,baseline,parts[2]) is None


def test_live_permission_denial_after_repair_never_produces_a_pass(parts):
    analysis,bundle,plan=parts
    class Denied:
        database_id=bundle.database_id
        database_role=bundle.database_role
        principal_id=bundle.principal_id
        def can_select(self,*args): return False
        def get_schema_snapshot(self): raise AssertionError('Must stop at permission denial')
        def explain_readonly(self,sql): raise AssertionError('Must not EXPLAIN')
    result=correct_sql(QUESTION,analysis.intent,bundle,plan,candidate(SOURCE,parts),
        provider=NoModel(),settings=SETTINGS,environment=Denied())
    assert result.status=='FAILED' and result.validation.diagnostics[0].code.value=='PERMISSION_FAILURE'
    assert len(result.attempts)==1 and result.attempts[0].kind=='RECORD_COUNT'


def test_zero_repair_budget_prevents_the_deterministic_correction_too(parts):
    analysis,bundle,plan=parts
    result=correct_sql(QUESTION,analysis.intent,bundle,plan,candidate(SOURCE,parts),
        provider=NoModel(),settings=SETTINGS,max_attempts=0)
    assert result.status=='FAILED' and result.attempts==()
