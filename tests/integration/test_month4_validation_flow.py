"""Actual QIM/retrieval/EEVA/planner/gateway/validator with a fixture provider."""
import json
from scripts import month3_demo as flow
from src.contracts.generation import require_validated_bundle
from src.join_reasoning import plan_joins
from src.sql_validation import validate_candidate
from src.text_to_sql import generate_sql,GenerationSettings,ModelCompletion

def test_clean_controlled_pipeline_reaches_structural_pass_without_executing():
    session,_,_=flow.start_flow('What is the average order-item price?',flow.current_repository())
    bundle=require_validated_bundle(session.analysis,session.result)
    plan=plan_joins(session.analysis.intent,bundle)
    class Provider:
        def complete(self,prompt,schema,settings):
            return ModelCompletion(content=json.dumps(dict(sql='SELECT AVG(price) FROM olist_raw.order_items;',
                selected_tables=['olist_raw.order_items'],selected_columns=['olist_raw.order_items.price'],assumptions=[])),
                model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    candidate=generate_sql('What is the average order-item price?',session.analysis.intent,bundle,plan,
        provider=Provider(),settings=GenerationSettings(model='fixture',model_revision='fixture'))
    result=validate_candidate(candidate,session.analysis.intent,bundle,plan)
    assert result.status=='STRUCTURAL_PASS' and not result.passed
    assert result.bundle_id==bundle.bundle_id and result.join_plan_id==plan.plan_id
    assert candidate.validation_status=='PENDING'
