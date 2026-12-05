"""Validate an existing development candidate without another LLM call."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.contracts.generation import BaselineGenerationBundle
from src.eeva.decision import ValidatedEvidenceBundle
from src.join_reasoning import JoinPlan
from src.query_intelligence.pipeline import QueryAnalysisResult
from src.sql_validation import validate_candidate
from src.text_to_sql.models import SQLCandidate

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts',type=Path,help='Directory containing candidate, analysis, bundle and join_plan JSON')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--live',action='store_true',help='Use the private DRIFTSQL_TEST_DSN environment variable for live preflight')
    args=parser.parse_args()
    directory=args.artifacts
    candidate=SQLCandidate.model_validate_json((directory/'candidate.json').read_text(encoding='utf-8'))
    analysis=QueryAnalysisResult.model_validate_json((directory/'analysis.json').read_text(encoding='utf-8'))
    raw=(directory/'bundle.json').read_text(encoding='utf-8')
    bundle=(BaselineGenerationBundle if json.loads(raw)['bundle_id'].startswith('B5-') else ValidatedEvidenceBundle).model_validate_json(raw)
    plan=JoinPlan.model_validate_json((directory/'join_plan.json').read_text(encoding='utf-8'))
    environment=None
    if args.live:
        dsn=os.environ.get('DRIFTSQL_TEST_DSN')
        if not dsn: parser.error('Set DRIFTSQL_TEST_DSN privately in your terminal before requesting live validation.')
        from src.data.adapters.olist import OlistAdapter
        from src.sql_validation.postgres import PostgresValidationEnvironment
        environment=PostgresValidationEnvironment(OlistAdapter(dsn,database_role=bundle.database_role),bundle.principal_id)
    result=validate_candidate(candidate,analysis.intent,bundle,plan,environment=environment)
    output=args.output or directory/'validation.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(result.model_dump_json(indent=2),encoding='utf-8')
    print('SQL validation: '+result.status)
    for diagnostic in result.diagnostics: print(diagnostic.code.value+': '+diagnostic.message)
    if result.normalized_sql: print('Normalized SQL:\n'+result.normalized_sql)
    print('Live checks: '+('performed' if result.live_checks_performed else 'not completed'))
    print('Database query execution: NOT PERFORMED')
    print('Validation artifact: '+str(output.resolve()))
    return 0 if result.structural_passed else 1

if __name__=='__main__': raise SystemExit(main())
