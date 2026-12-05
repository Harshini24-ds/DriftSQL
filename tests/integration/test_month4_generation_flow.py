"""Actual route expansion/retrieval/EEVA/planning, with fixture model output."""
import json

import pytest

from scripts import month3_demo as flow
from src.contracts.evidence import EvidenceType
from src.contracts.generation import GenerationBoundaryError, make_baseline_bundle, prepare_initial_snapshot, require_validated_bundle
from src.eeva.decision import Decision
from src.join_reasoning import plan_joins
from src.query_intelligence.join_requirements import expand_join_requirements
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent
from src.text_to_sql.gateway import generate_sql
from src.text_to_sql.models import GenerationSettings, ModelCompletion


def start(adapter=None, *, stale=False):
    adapter=adapter or flow.CatalogAdapter()
    intent=QueryIntent(request_id='multihop-generation',database_id='olist_primary',operation='aggregate',
        entities=('olist_raw.order_items','olist_raw.customers'),measures=('count',),aggregation='count',
        dimensions=('olist_raw.customers.customer_id',))
    analysis=expand_join_requirements(analyze_query_intent(intent,access_context=AccessContext(
        principal_id='demo-user',database_role=flow.ROLE)),adapter.catalog)
    _,snapshot,context=flow.retrieve_snapshot(analysis,adapter,flow.current_repository())
    if stale:
        snapshot=snapshot.model_copy(update={'evidence_items':tuple(
            item.model_copy(update={'source_version':'controlled-old'}) if item.type==EvidenceType.RELATIONSHIP else item
            for item in snapshot.evidence_items)})
    prepared=prepare_initial_snapshot(analysis,snapshot,can_read_evidence=lambda _:True,access_policy_version='controlled-test')
    session=flow.start_clarification(analysis,prepared.evidence_snapshot(),context,timeout_seconds=3)
    return analysis,prepared,session


def test_actual_multihop_route_reaches_generate_with_all_intermediate_permissions():
    analysis,_,session=start()
    assert session.decision==Decision.GENERATE
    bundle=require_validated_bundle(session.analysis,session.result)
    plan=plan_joins(analysis.intent,bundle)
    assert plan.ready and len(plan.edges)==2
    assert 'olist_raw.orders' in plan.tables
    assert any(x.type==EvidenceType.PERMISSION and x.key=='olist_raw.orders' for x in bundle.evidence_snapshot().evidence_items)


@pytest.mark.parametrize('denied',['olist_raw.orders','olist_raw.orders.order_id','olist_raw.orders.customer_id'])
def test_intermediate_table_or_key_denial_stops_production(denied):
    _,_,session=start(flow.CatalogAdapter(denied_targets=(denied,)))
    assert session.decision==Decision.REJECT
    with pytest.raises(GenerationBoundaryError):
        require_validated_bundle(session.analysis,session.result)


def test_stale_route_edge_clarifies_before_production_generation():
    _,_,session=start(stale=True)
    assert session.decision==Decision.CLARIFY
    with pytest.raises(GenerationBoundaryError):
        require_validated_bundle(session.analysis,session.result)


def test_b5_b6_use_same_initial_and_generator_settings():
    analysis,prepared,session=start()
    b5=make_baseline_bundle(analysis,prepared)
    b6=require_validated_bundle(session.analysis,session.result)
    assert b5.snapshot_id==b6.snapshot_id==prepared.snapshot_id
    plans=[plan_joins(analysis.intent,bundle) for bundle in (b5,b6)]
    assert plans[0].edges==plans[1].edges
    settings=GenerationSettings(model='fixture-model',model_revision='fixture-version')
    class Provider:
        def __init__(self): self.calls=[]
        def complete(self,prompt,schema,settings):
            self.calls.append(settings)
            return ModelCompletion(content=json.dumps(dict(sql='SELECT 1;',selected_tables=[],selected_columns=[],assumptions=[])),
                model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    provider=Provider()
    candidates=[generate_sql('How many order items per customer?',analysis.intent,bundle,plan,
                provider=provider,settings=settings) for bundle,plan in zip((b5,b6),plans)]
    assert len(provider.calls)==2 and provider.calls[0]==provider.calls[1]
    assert candidates[0].prompt_version==candidates[1].prompt_version
    assert all(x.validation_status=='PENDING' for x in candidates)
