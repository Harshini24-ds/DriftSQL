"""Actual local SQLCoder after controlled retrieval/EEVA; never executes SQL."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter
import sys
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from scripts import month3_demo as flow
from src.contracts.evidence import EvidenceType
from src.contracts.generation import prepare_initial_snapshot, require_validated_bundle
from src.eeva.decision import Decision
from src.join_reasoning import plan_joins
from src.query_intelligence.join_requirements import expand_join_requirements
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.precheck import PrecheckDecision
from src.text_to_sql.gateway import generate_sql
from src.text_to_sql.ollama import OllamaSQLProvider
from src.sql_validation import validate_candidate


class RecordingProvider:
    def __init__(self,provider,output):
        self.provider,self.output=provider,output
    def complete(self,prompt,schema,settings):
        (self.output/'request.json').write_text(json.dumps({'prompt':prompt,'response_schema':schema,
            'settings':settings.model_dump(mode='json')},indent=2),encoding='utf-8')
        result=self.provider.complete(prompt,schema,settings)
        (self.output/'completion.json').write_text(result.model_dump_json(indent=2),encoding='utf-8')
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=('average','direct','multihop'),default='average')
    parser.add_argument('--scenario',choices=('current','missing','denied','unsupported'),default='current')
    parser.add_argument('--question')
    parser.add_argument('--output-root',type=Path,default=Path('experiments/results/month4_generation'))
    args=parser.parse_args()
    output=args.output_root/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+str(uuid4())[:8])
    output.mkdir(parents=True,exist_ok=False)
    summary={'case':args.case,'scenario':args.scenario,'model_called':False,'execution_called':False,
             'evidence_mode':'controlled offline catalog/permissions','sql_validation_performed':False}
    def finish():
        (output/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        print('Artifacts: '+str(output.resolve()),flush=True)
    print('MONTH 4 SQL GENERATION DEVELOPMENT DEMO',flush=True)
    print('Actual local model; controlled offline catalog and permissions. SQL is not executed.',flush=True)
    question=args.question or {'average':'What is the average order-item price?',
        'direct':'How many orders are there for each customer?',
        'multihop':'How many order items are associated with each customer?'}[args.case]
    if args.scenario=='unsupported': question='Delete orders'
    print('Question: '+question,flush=True)
    summary['question']=question
    repository=flow.current_repository()
    adapter=flow.CatalogAdapter(denied_targets=('olist_raw.orders','olist_raw.order_items') if args.scenario=='denied' else ())
    if args.case=='multihop' and not args.question and args.scenario!='unsupported':
        print('Multihop uses an explicitly specified structured intent; this is not a language-accuracy test.',flush=True)
        analysis=analyze_query_intent(QueryIntent(request_id='month4-multihop',database_id='olist_primary',
            operation='aggregate',entities=('olist_raw.order_items','olist_raw.customers'),measures=('count',),
            aggregation='count',dimensions=('olist_raw.customers.customer_id',)),
            access_context=AccessContext(principal_id='flow-user',database_role=flow.ROLE))
    else:
        analysis=flow.make_analysis(question,repository)
    print('QIM precheck: '+analysis.precheck.decision.value,flush=True)
    if analysis.precheck.decision==PrecheckDecision.REJECT:
        summary['decision']='REJECT'
        summary['decision_stage']='QIM_PRECHECK'
        print('Stopped before model call: unsupported operation.',flush=True)
        finish()
        return
    analysis=expand_join_requirements(analysis,adapter.get_schema_snapshot())
    _,snapshot,context=flow.retrieve_snapshot(analysis,adapter,repository)
    if args.scenario=='missing':
        kind=EvidenceType.METADATA if args.case=='average' else EvidenceType.RELATIONSHIP
        snapshot=snapshot.model_copy(update={'evidence_items':tuple(x for x in snapshot.evidence_items if x.type!=kind)})
    prepared=prepare_initial_snapshot(analysis,snapshot,can_read_evidence=lambda _:True,
                                         access_policy_version='controlled-demo-environment-v1')
    session=flow.start_clarification(analysis,prepared.evidence_snapshot(),context,timeout_seconds=3)
    summary['decision']=session.decision.value
    summary['initial_snapshot_id']=prepared.snapshot_id
    print('EEVA: '+session.decision.value,flush=True)
    if session.decision!=Decision.GENERATE:
        summary['reason_codes']=session.result.reason_codes
        print('Stopped before model call: '+', '.join(session.result.reason_codes),flush=True)
        finish()
        return
    bundle=require_validated_bundle(session.analysis,session.result)
    plan=plan_joins(session.analysis.intent,bundle)
    summary['join_status']=plan.status.value
    print('Join plan: '+plan.status.value+'; '+str(len(plan.edges))+' edge(s)',flush=True)
    if not plan.ready:
        print('Stopped before model call: '+plan.explanation,flush=True)
        finish()
        return
    provider=OllamaSQLProvider.from_config()
    (output/'analysis.json').write_text(session.analysis.model_dump_json(indent=2),encoding='utf-8')
    (output/'bundle.json').write_text(bundle.model_dump_json(indent=2),encoding='utf-8')
    (output/'join_plan.json').write_text(plan.model_dump_json(indent=2),encoding='utf-8')
    print('Calling '+provider.config.settings.model+' ...',flush=True)
    summary['model_called']=True
    model_started=perf_counter()
    try:
        candidate=generate_sql(question,session.analysis.intent,bundle,plan,
            provider=RecordingProvider(provider,output),settings=provider.config.settings)
    except (ValueError,OSError,TimeoutError,KeyError) as exc:
        summary['generation_error']=str(exc)
        summary['failed_attempt_elapsed_ms']=(perf_counter()-model_started)*1000
        finish()
        raise
    (output/'candidate.json').write_text(candidate.model_dump_json(indent=2),encoding='utf-8')
    validation=validate_candidate(candidate,session.analysis.intent,bundle,plan)
    (output/'validation.json').write_text(validation.model_dump_json(indent=2),encoding='utf-8')
    summary.update(candidate_id=candidate.candidate_id,model=candidate.model,model_revision=candidate.model_revision,
        elapsed_ms=candidate.elapsed_ms,prompt_tokens=candidate.prompt_tokens,output_tokens=candidate.output_tokens,
        validation_status=validation.status,sql_validation_performed=True)
    print('SQL candidate:\n'+candidate.sql,flush=True)
    print('Model time: '+str(round(candidate.elapsed_ms/1000,2))+' seconds',flush=True)
    print('SQL validation: '+validation.status+' (offline). Database execution: NOT PERFORMED.',flush=True)
    for diagnostic in validation.diagnostics:
        print(diagnostic.code.value+': '+diagnostic.message,flush=True)
    finish()


if __name__=='__main__':
    main()
