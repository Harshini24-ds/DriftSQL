"""Revalidate saved development SQL, optionally repair it and execute read-only."""
import argparse
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.contracts.generation import BaselineGenerationBundle
from src.eeva.decision import ValidatedEvidenceBundle
from src.execution import ExecutionLimits, execute_candidate
from src.join_reasoning import JoinPlan
from src.query_intelligence.pipeline import QueryAnalysisResult
from src.self_correction import correct_sql
from src.sql_validation import validate_candidate
from src.text_to_sql.models import SQLCandidate


def load_saved(directory):
    candidate = SQLCandidate.model_validate_json((directory/'candidate.json').read_text(encoding='utf-8'))
    analysis = QueryAnalysisResult.model_validate_json((directory/'analysis.json').read_text(encoding='utf-8'))
    raw = (directory/'bundle.json').read_text(encoding='utf-8')
    kind = BaselineGenerationBundle if json.loads(raw)['bundle_id'].startswith('B5-') else ValidatedEvidenceBundle
    bundle = kind.model_validate_json(raw)
    plan = JoinPlan.model_validate_json((directory/'join_plan.json').read_text(encoding='utf-8'))
    summary_path = directory/'summary.json'
    summary = json.loads(summary_path.read_text(encoding='utf-8')) if summary_path.exists() else {}
    return candidate, analysis, bundle, plan, summary.get('question')


def controlled_aggregate_fault(candidate):
    """Explicit test injection, never represented as the original model output."""
    import sqlglot
    from sqlglot import exp
    tree = sqlglot.parse_one(candidate.sql, read='postgres')
    averages = list(tree.find_all(exp.Avg))
    if len(averages) != 1:
        raise ValueError('The aggregate fault requires exactly one AVG expression')
    averages[0].replace(exp.Sum(this=averages[0].this.copy()))
    sql = tree.sql(dialect='postgres')
    raw = json.loads(candidate.raw_response_json)
    raw['sql'] = sql
    return candidate.model_copy(update={'candidate_id': 'FAULT-'+uuid4().hex, 'sql': sql,
        'raw_response_json': json.dumps(raw, sort_keys=True, separators=(',', ':'))})


class RepairRecorder:
    def __init__(self, provider, output):
        self.provider, self.output, self.calls = provider, output, 0

    def complete(self, prompt, schema, settings):
        self.calls += 1
        directory = self.output/('repair_'+str(self.calls))
        directory.mkdir()
        from scripts.month4_generation_demo import RecordingProvider
        print('Calling the pinned local SQL model for repair '+str(self.calls)+'...', flush=True)
        return RecordingProvider(self.provider, directory).complete(prompt, schema, settings)


def live_environment(args, bundle):
    from psycopg.conninfo import make_conninfo
    from src.data.adapters.olist import OlistAdapter
    from src.sql_validation.postgres import PostgresValidationEnvironment
    dsn = None if args.prompt_password else os.environ.get('DRIFTSQL_TEST_DSN')
    if not dsn:
        if not sys.stdin.isatty():
            raise ValueError('Live checks need DRIFTSQL_TEST_DSN or an interactive terminal for the password prompt')
        password = getpass('PostgreSQL password (entered privately, never saved): ')
        dsn = make_conninfo(host=args.host, port=args.port, dbname=args.database,
            user=args.user, password=password, connect_timeout=5)
    return PostgresValidationEnvironment(OlistAdapter(dsn, database_role=bundle.database_role), bundle.principal_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    parser.add_argument('--live', action='store_true', help='Check the current PostgreSQL catalog, permissions and EXPLAIN')
    parser.add_argument('--prompt-password', action='store_true', help='Enter a fresh password using the connection flags; ignore DRIFTSQL_TEST_DSN')
    parser.add_argument('--execute', action='store_true', help='Execute only after fresh live validation; requires --live')
    parser.add_argument('--repair', action='store_true', help='Allow up to two SQL repairs: bounded record-count correction or actual local model')
    parser.add_argument('--fault', choices=('aggregate',), help='Inject a labelled AVG-to-SUM test fault into a copy')
    parser.add_argument('--question', help='Original question, needed for repairs if summary.json has none')
    parser.add_argument('--host', default='localhost')
    parser.add_argument('--port', type=int, default=5432)
    parser.add_argument('--database', default='driftsql')
    parser.add_argument('--user', default='postgres')
    parser.add_argument('--timeout-ms', type=int, default=5000)
    parser.add_argument('--max-rows', type=int, default=500)
    parser.add_argument('--max-bytes', type=int, default=1000000)
    parser.add_argument('--output-root', type=Path, default=Path('experiments/results/month4_run_saved'))
    args = parser.parse_args(argv)
    if args.execute and not args.live:
        parser.error('--execute requires --live')
    output = args.output_root/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid4().hex[:8])
    output.mkdir(parents=True, exist_ok=False)
    summary = {'source_directory': str(args.artifacts.resolve()), 'controlled_fault': args.fault,
        'live_requested': args.live, 'execution_requested': args.execute, 'model_calls': 0,
        'execution_status': 'NOT_PERFORMED', 'evidence_origin': 'saved development artifacts; Stage 1 is not refreshed'}
    recorder = None

    def save(name, value):
        (output/name).write_text(value.model_dump_json(indent=2), encoding='utf-8')

    print('MONTH 4 SAVED SQL CHECK / CONTROLLED EXECUTION', flush=True)
    print('Using saved development evidence; live mode refreshes Stage 2 checks.', flush=True)
    try:
        limits = ExecutionLimits(timeout_ms=args.timeout_ms, max_rows=args.max_rows, max_bytes=args.max_bytes)
        summary['execution_limits'] = limits.model_dump()
        candidate, analysis, bundle, plan, saved_question = load_saved(args.artifacts)
        question = args.question or saved_question
        summary['question'] = question
        if args.repair and not question:
            raise ValueError('Repair requires the original question in summary.json or --question')
        for name, value in [('source_candidate.json', candidate), ('analysis.json', analysis),
                            ('bundle.json', bundle), ('join_plan.json', plan)]:
            save(name, value)
        if isinstance(bundle, BaselineGenerationBundle):
            print('Mode: B5 experimental baseline; no EEVA approval is implied.', flush=True)
        if args.fault:
            candidate = controlled_aggregate_fault(candidate)
            print('CONTROLLED TEST FAULT: AVG replaced by SUM in a copy of the saved candidate.', flush=True)
        save('input_candidate.json', candidate)
        environment = live_environment(args, bundle) if args.live else None
        if args.repair:
            from src.text_to_sql.ollama import OllamaSQLProvider
            provider = OllamaSQLProvider.from_config()
            recorder = RepairRecorder(provider, output)
            correction = correct_sql(question, analysis.intent, bundle, plan, candidate,
                provider=recorder, settings=provider.config.settings, environment=environment)
            candidate, validation = correction.candidate, correction.validation
            save('correction.json', correction)
            summary.update(correction_status=correction.status, correction_stop=correction.stop_reason,
                repair_attempts=len(correction.attempts))
            print('Correction: '+correction.status+' / '+correction.stop_reason+
                  '; attempts '+str(len(correction.attempts))+'/2', flush=True)
        else:
            validation = validate_candidate(candidate, analysis.intent, bundle, plan, environment=environment)
            summary['repair_attempts'] = 0
        save('candidate.json', candidate)
        save('validation.json', validation)
        summary['validation_status'] = validation.status
        print('SQL validation: '+validation.status, flush=True)
        for item in validation.diagnostics:
            print(item.code.value+': '+item.message, flush=True)
        if validation.normalized_sql:
            print('Normalized SQL:\n'+validation.normalized_sql, flush=True)
        if args.execute and validation.passed:
            from src.execution.postgres import PostgresReadonlyBackend
            result = execute_candidate(candidate, analysis.intent, bundle, plan,
                backend=PostgresReadonlyBackend(environment), limits=limits)
            save('execution.json', result)
            summary.update(execution_status=result.status, row_count=result.row_count,
                truncated=result.truncated, execution_ms=result.execution_ms)
            print('Database query execution: '+result.status, flush=True)
            print(result.message, flush=True)
            if result.status == 'EXECUTED':
                print('Rows: '+str(result.row_count)+'; truncated: '+str(result.truncated), flush=True)
                print(json.dumps(result.rows, ensure_ascii=False, indent=2), flush=True)
                print('Execution time: '+format(result.execution_ms, '.2f')+' ms', flush=True)
            return 0 if result.status == 'EXECUTED' else 1
        print('Database query execution: NOT PERFORMED', flush=True)
        return 0 if validation.structural_passed else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Never print arbitrary connection/provider exceptions: they can contain secrets.
        summary['error_code'] = type(exc).__name__
        print('Stopped: invalid/missing artifacts, configuration or connection setup. '
              'No query result is available.', flush=True)
        return 1
    finally:
        summary['model_calls'] = recorder.calls if recorder else 0
        (output/'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print('Model calls: '+str(summary['model_calls']), flush=True)
        print('Artifacts: '+str(output.resolve()), flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
