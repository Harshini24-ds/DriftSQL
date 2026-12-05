"""Run one new question through live Stage 1 and the Month 4 pipeline."""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--question', required=True)
    parser.add_argument('--execute', action='store_true', help='Fetch results after full validation')
    parser.add_argument('--check-only', action='store_true', help='Check live evidence and EEVA without any model call or SQL generation')
    parser.add_argument('--prompt-password', action='store_true', help='Enter a fresh password using the connection flags; ignore DRIFTSQL_TEST_DSN')
    parser.add_argument('--columns', nargs='+', help='Explicit row-output columns, canonical names or unique short names')
    parser.add_argument('--interactive', action='store_true', help='Answer server-issued clarification prompts in this terminal')
    parser.add_argument('--max-rows', type=int, default=500, help='Maximum returned rows (1..10000)')
    parser.add_argument('--role', choices=('driftsql_olist_reader', 'driftsql_orders_limited'), default='driftsql_olist_reader')
    parser.add_argument('--deterministic-qim', action='store_true', help='Disable the optional QIM model fallback')
    parser.add_argument('--host', default='localhost')
    parser.add_argument('--port', type=int, default=5432)
    parser.add_argument('--database', default='driftsql')
    parser.add_argument('--user', default='postgres')
    parser.add_argument('--output-root', type=Path, default=ROOT/'experiments/results/month4_requests')
    args = parser.parse_args()
    if args.execute and args.check_only:
        parser.error('--check-only cannot be combined with --execute')
    os.chdir(ROOT)  # Existing QIM loaders resolve the approved project catalogs here.
    from psycopg.conninfo import make_conninfo
    from src.data.adapters.olist import OlistAdapter
    from src.execution.postgres import PostgresReadonlyBackend
    from src.orchestration import QueryController, ClarificationAnswer
    from src.orchestration.sources import ApprovedOlistSources
    from src.query_intelligence.models import AccessContext, QueryRequest
    from src.query_intelligence.ollama import OllamaInterpreter
    from src.sql_validation.postgres import PostgresValidationEnvironment
    from src.text_to_sql.ollama import OllamaSQLProvider
    from src.execution import ExecutionLimits
    try:
        limits = ExecutionLimits(max_rows=args.max_rows)
    except ValueError:
        parser.error('--max-rows must be between 1 and 10000')
    request = QueryRequest(database_id='olist_primary', question=args.question,
        access_context=AccessContext(principal_id='local-demo-user', database_role=args.role))
    dsn = None if args.prompt_password else os.environ.get('DRIFTSQL_TEST_DSN')
    connection_source = 'DRIFTSQL_TEST_DSN environment variable' if dsn else 'private password prompt'
    # Early unsupported requests never need a DB connection or credential prompt.
    from src.query_intelligence.qim import build_query_intent
    from src.query_intelligence.precheck import precheck_query_intent, PrecheckDecision
    rejected = precheck_query_intent(build_query_intent(request)).decision == PrecheckDecision.REJECT
    if rejected:
        connection_source = 'not needed for the unsupported-operation precheck'
    if not dsn and not rejected:
        if not sys.stdin.isatty():
            parser.error('Use an interactive terminal for the private PostgreSQL password prompt, or set DRIFTSQL_TEST_DSN privately.')
        password = getpass('PostgreSQL password (entered privately, never saved): ')
        dsn = make_conninfo(host=args.host, port=args.port, dbname=args.database,
            user=args.user, password=password, connect_timeout=5)
    # An unused placeholder is enough for the unsupported precheck path; it is
    # never connected, logged or persisted.
    adapter = OlistAdapter(dsn or 'dbname=driftsql connect_timeout=5', database_role=args.role)
    environment = PostgresValidationEnvironment(adapter, request.access_context.principal_id)
    provider = OllamaSQLProvider.from_config()
    controller = QueryController(sources=ApprovedOlistSources(adapter, ROOT), provider=provider,
        settings=provider.config.settings, trace_root=args.output_root, environment=environment,
        backend=PostgresReadonlyBackend(environment),
        limits=limits,
        intent_model=None if args.deterministic_qim or args.check_only else OllamaInterpreter.from_config(),
        on_event=lambda stage, outcome: print(stage+': '+outcome, flush=True))
    print('MONTH 4 NEW QUESTION PIPELINE', flush=True)
    print('Live catalog/permissions; approved project evidence; actual local models when needed.', flush=True)
    print('Connection source: '+connection_source, flush=True)
    if args.check_only:
        print('Evidence-only check: no model calls, SQL generation or query execution.', flush=True)
    else:
        print('Complex questions can take several minutes per SQL call on the local CPU model.', flush=True)
    result = controller.run(request, execute=args.execute, evidence_only=args.check_only, columns=args.columns)
    question = request.question

    def display(result):
        print('Question: '+question)
        print('Decision: '+result.decision.value+'; stage: '+result.decision_stage+'; status: '+result.status)
        print('EEVA: '+(result.eeva_decision.value if result.eeva_decision else 'not called'))
        print('Reason codes: '+', '.join(result.reason_codes))
        print(result.explanation)
        if result.diagnostic:
            print('Failed operation: '+result.diagnostic.operation)
            print('Error type: '+result.diagnostic.error_type)
            if result.diagnostic.sqlstate:
                print('PostgreSQL SQLSTATE: '+result.diagnostic.sqlstate)
            print('Next step: '+result.diagnostic.action)
        if result.clarification:
            print(result.clarification.instruction)
            if result.clarification.selectable_columns:
                print('Selectable columns: '+', '.join(result.clarification.selectable_columns))
            print('Clarification cycles remaining: '+str(result.clarification.cycles_remaining))
        if result.correction:
            print('SQL validation: '+result.correction.validation.status)
            for diagnostic in result.correction.validation.diagnostics:
                print(diagnostic.code.value+': '+diagnostic.message)
            print('SQL repairs: '+str(len(result.correction.attempts))+'/2')
            print(result.correction.validation.normalized_sql or result.correction.candidate.sql)
        if result.execution:
            print('Database query execution: '+result.execution.status)
            if result.execution.status == 'EXECUTED':
                print(json.dumps(result.execution.rows[:20], indent=2, ensure_ascii=False))
                print('Rows retained: '+str(result.execution.row_count)+'; truncated: '+str(result.execution.truncated))
                if result.execution.row_count > 20:
                    print('Terminal preview: first 20 rows; retained rows are in execution.json.')
        else:
            print('Database query execution: NOT PERFORMED')
        print('SQL model calls: '+str(result.sql_model_calls))
        print('Trace ID: '+result.trace_id)
        print('Artifacts: '+str((args.output_root/result.trace_id).resolve()))

    display(result)
    while args.interactive and result.clarification:
        try:
            if result.clarification.projections_required:
                value = input('Output columns (comma-separated; Enter to restate, /cancel to stop): ').strip()
                if value == '/cancel': break
                if value:
                    answer = ClarificationAnswer(projections=tuple(x.strip() for x in value.split(',')))
                else:
                    value = input('Revised complete question (/cancel to stop): ').strip()
                    if not value or value == '/cancel': break
                    answer = ClarificationAnswer(revised_question=value)
            else:
                value = input('Revised complete question (/cancel to stop): ').strip()
                if not value or value == '/cancel': break
                answer = ClarificationAnswer(revised_question=value)
            next_result = controller.clarify(result.trace_id, answer, access_context=request.access_context)
            question = answer.revised_question or question
            result = next_result
            display(result)
        except (ValueError, PermissionError):
            print('Answer rejected. Select offered columns or provide a complete read-only question.')
            if not controller.can_clarify(result.trace_id, access_context=request.access_context):
                break
        except (EOFError, KeyboardInterrupt):
            print('\nClarification stopped.')
            break
    return 0 if result.status in {'EVIDENCE_READY', 'SQL_READY', 'EXECUTED', 'NEEDS_CLARIFICATION'} else 1


if __name__ == '__main__': raise SystemExit(main())
