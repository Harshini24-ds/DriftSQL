"""Local-demo UI composition. Secrets stay only in the server's adapter memory."""
import os
from pathlib import Path
from psycopg.conninfo import make_conninfo
from src.data.adapters.olist import OlistAdapter
from src.execution import ExecutionLimits
from src.execution.postgres import PostgresReadonlyBackend
from src.orchestration import QueryController
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import AccessContext
from src.query_intelligence.ollama import OllamaInterpreter
from src.sql_validation.postgres import PostgresValidationEnvironment
from src.text_to_sql.ollama import OllamaSQLProvider

ROOT=Path(__file__).resolve().parents[2]


def local_identity():
    return AccessContext(principal_id='local-demo-user',
        database_role=os.environ.get('DRIFTSQL_ROLE','driftsql_olist_reader'))


def make_controller(*,password,host,port,database,user,max_rows,on_event=None):
    dsn=make_conninfo(host=host,port=port,dbname=database,user=user,password=password,connect_timeout=5)
    if not password:
        dsn=os.environ.get('DRIFTSQL_TEST_DSN')
        if not dsn:
            raise ValueError('Enter the PostgreSQL password or configure DRIFTSQL_TEST_DSN privately')
    identity=local_identity()
    adapter=OlistAdapter(dsn,database_role=identity.database_role)
    environment=PostgresValidationEnvironment(adapter,identity.principal_id)
    provider=OllamaSQLProvider.from_config()
    trace_root=Path(os.environ.get('DRIFTSQL_TRACE_ROOT',str(ROOT/'experiments/results/month4_ui')))
    controller=QueryController(sources=ApprovedOlistSources(adapter,ROOT),provider=provider,
        settings=provider.config.settings,trace_root=trace_root,environment=environment,
        backend=PostgresReadonlyBackend(environment),intent_model=OllamaInterpreter.from_config(),
        limits=ExecutionLimits(max_rows=max_rows),on_event=on_event)
    return controller,identity,trace_root
