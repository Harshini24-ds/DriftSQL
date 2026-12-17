"""Run one live development B5/B6 pair, or inventory existing offline datasets."""
import argparse
from datetime import datetime,timezone
from getpass import getpass
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--question')
    parser.add_argument('--inventory',action='store_true')
    parser.add_argument('--gate-only',action='store_true',help='No SQL model calls or result-query execution')
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--columns',nargs='+')
    parser.add_argument('--prompt-password',action='store_true')
    parser.add_argument('--role',choices=['driftsql_olist_reader','driftsql_orders_limited'],default='driftsql_olist_reader')
    parser.add_argument('--order',choices=['b5-first','b6-first'],default='b5-first')
    parser.add_argument('--no-recovery',action='store_true')
    parser.add_argument('--deterministic-qim',action='store_true')
    parser.add_argument('--max-rows',type=int,default=10)
    parser.add_argument('--host',default='localhost');parser.add_argument('--port',type=int,default=5432)
    parser.add_argument('--database',default='driftsql');parser.add_argument('--user',default='postgres')
    parser.add_argument('--output-root',type=Path,default=ROOT/'experiments/results/month5_pairs')
    args=parser.parse_args()
    os.chdir(ROOT)
    if args.inventory:
        from experiments.month5_data import inventory_existing
        report=inventory_existing(ROOT)
        target=args.output_root/('inventory-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        target.mkdir(parents=True,exist_ok=False)
        (target/'inventory.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2));print('Saved: '+str(target));return 0
    if not args.question: parser.error('--question is required without --inventory')
    if args.execute and args.gate_only: parser.error('--gate-only cannot be combined with --execute')
    from psycopg.conninfo import make_conninfo
    from experiments.b5_b6 import PairedRunner,PairOptions,PairGuardError
    from src.data.adapters.olist import OlistAdapter
    from src.execution import ExecutionLimits
    from src.execution.postgres import PostgresReadonlyBackend
    from src.orchestration.sources import ApprovedOlistSources
    from src.query_intelligence.models import QueryRequest,AccessContext
    from src.query_intelligence.qim import build_query_intent
    from src.query_intelligence.ollama import OllamaInterpreter
    from src.query_intelligence.precheck import precheck_query_intent,PrecheckDecision
    from src.sql_validation.postgres import PostgresValidationEnvironment
    from src.text_to_sql.ollama import OllamaSQLProvider
    request=QueryRequest(question=args.question,database_id='olist_primary',
        access_context=AccessContext(principal_id='local-paired-development',database_role=args.role))
    unsupported=precheck_query_intent(build_query_intent(request)).decision==PrecheckDecision.REJECT
    dsn=None if args.prompt_password else os.environ.get('DRIFTSQL_TEST_DSN')
    if not dsn and not unsupported:
        if not sys.stdin.isatty(): parser.error('Use an interactive terminal for the private password prompt')
        dsn=make_conninfo(host=args.host,port=args.port,dbname=args.database,user=args.user,
            password=getpass('PostgreSQL password (private, never saved): '),connect_timeout=5)
    try:
        limits=ExecutionLimits(max_rows=args.max_rows)
        adapter=OlistAdapter(dsn or 'dbname=driftsql connect_timeout=5',database_role=args.role)
        environment=PostgresValidationEnvironment(adapter,request.access_context.principal_id)
        provider=OllamaSQLProvider.from_config()
        runner=PairedRunner(sources=ApprovedOlistSources(adapter,ROOT),provider=provider,
            settings=provider.config.settings,output_root=args.output_root,root=ROOT,
            environment=environment,backend=PostgresReadonlyBackend(environment),limits=limits,
            intent_model=None if args.gate_only or args.deterministic_qim else OllamaInterpreter.from_config(),
            options=PairOptions(auto_recover=not args.no_recovery),
            on_event=lambda stage,outcome:print(stage+': '+outcome,flush=True))
        print('MONTH 5 LIVE DEVELOPMENT PAIR',flush=True)
        print('Same initial snapshot and shared downstream pipeline; B5 bypasses EEVA, B6 evaluates it.',flush=True)
        print('Raw development outcomes; no gold labels or research accuracy metrics.',flush=True)
        if not args.gate_only: print('Each mode can make a local CPU model call of several minutes.',flush=True)
        result=runner.run(request,execute=args.execute,gate_only=args.gate_only,columns=args.columns,
            order=('B5','B6') if args.order=='b5-first' else ('B6','B5'))
        print(json.dumps(result,indent=2));print('Artifacts: '+str(args.output_root/result['pair_id']))
        return 0
    except (OSError,ValueError,PairGuardError):
        print('Pair stopped: check private connection settings or the paired-configuration guard. No accuracy metric is available.')
        return 1


if __name__=='__main__': raise SystemExit(main())
