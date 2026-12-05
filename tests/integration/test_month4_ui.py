"""Native Streamlit AppTest with actual controller and explicit model/DB fixtures."""
import json
from pathlib import Path
import pytest
pytest.importorskip('streamlit')  # Install requirements-ui.txt to exercise this optional UI.
from streamlit.testing.v1 import AppTest
from scripts import month3_demo as flow
from src.data.adapters.olist import OlistAdapter
from src.query_intelligence.ollama import OllamaInterpreter
from src.text_to_sql import ModelCompletion
from src.text_to_sql.ollama import OllamaSQLProvider

APP=Path(__file__).resolve().parents[2]/'apps/ui/app.py'


def patch_dependencies(monkeypatch,tmp_path,*,denied=()):
    calls=[];adapter=flow.CatalogAdapter(denied_targets=denied)
    monkeypatch.setenv('DRIFTSQL_TRACE_ROOT',str(tmp_path))
    monkeypatch.setenv('DRIFTSQL_TEST_DSN','private-fixture-dsn')
    monkeypatch.setattr(OlistAdapter,'get_schema_snapshot',lambda self:adapter.catalog)
    monkeypatch.setattr(OlistAdapter,'can_select',lambda self,*args:adapter.can_select(*args))
    def preflight(self,sql):
        from src.sql_validation.validator import parse_readonly
        parse_readonly(sql)
    from src.sql_validation.postgres import PostgresValidationEnvironment
    monkeypatch.setattr(PostgresValidationEnvironment,'explain_readonly',preflight)
    def complete(self,prompt,schema,settings):
        calls.append(prompt)
        sql=("SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered'"
            if 'sql-row' in prompt or 'projection_selection_required' in prompt or 'intent.projections' in prompt
            else 'SELECT COUNT(*) FROM olist_raw.orders')
        # intent.projections instruction exists only in row prompts.
        return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],selected_columns=[],assumptions=[])),
            model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    monkeypatch.setattr(OllamaSQLProvider,'complete',complete)
    def forbidden(*args): raise AssertionError('Unexpected QIM model call')
    monkeypatch.setattr(OllamaInterpreter,'complete',forbidden)
    return calls


def app():
    return AppTest.from_file(str(APP),default_timeout=20).run()


def test_ui_initial_render_has_no_database_or_model_call(monkeypatch,tmp_path):
    from streamlit.proto.TextInput_pb2 import TextInput
    calls=patch_dependencies(monkeypatch,tmp_path)
    at=app()
    assert not at.exception and at.title[0].value=='DriftSQL' and calls==[]
    assert at.text_input(key='db_password').proto.type==TextInput.PASSWORD
    assert not list(tmp_path.glob('*/result.json'))


def test_ui_rejects_write_request_without_model_or_result_query(monkeypatch,tmp_path):
    calls=patch_dependencies(monkeypatch,tmp_path)
    at=app();at.text_area(key='question').set_value('Delete orders')
    at.button(key='run_question').click().run()
    assert not at.exception
    result=at.session_state['result']
    assert result.decision_stage=='QIM_PRECHECK' and result.status=='REJECTED' and calls==[]


def test_ui_column_clarification_returns_through_eeva_before_sql(monkeypatch,tmp_path):
    calls=patch_dependencies(monkeypatch,tmp_path)
    at=app();at.checkbox(key='execute_query').set_value(False)
    at.text_area(key='question').set_value('Show orders where order status is delivered')
    at.button(key='run_question').click().run()
    assert not at.exception
    initial=at.session_state['result']
    assert initial.status=='NEEDS_CLARIFICATION' and calls==[]
    at.multiselect(key='columns_'+initial.trace_id).set_value(['olist_raw.orders.order_id','olist_raw.orders.order_status'])
    at.button(key='continue_request').click().run()
    assert not at.exception
    result=at.session_state['result']
    assert result.status=='SQL_READY' and result.eeva_decision.value=='GENERATE' and len(calls)==1
    assert result.parent_trace_id==initial.trace_id and result.clarification_cycles==1
    assert at.code and 'order_status' in at.code[0].value
    assert 'private-fixture-dsn' not in ''.join(p.read_text() for p in tmp_path.glob('*/*.json'))


def test_ui_rejected_permissions_do_not_call_the_sql_model(monkeypatch,tmp_path):
    calls=patch_dependencies(monkeypatch,tmp_path,denied=('olist_raw.orders',))
    at=app();at.text_area(key='question').set_value('How many orders are recorded?')
    at.button(key='run_question').click().run()
    assert not at.exception
    result=at.session_state['result']
    assert result.eeva_decision.value=='REJECT' and result.status=='REJECTED' and calls==[]


def test_ui_does_not_render_a_previous_result_after_a_new_submission_error(monkeypatch,tmp_path):
    patch_dependencies(monkeypatch,tmp_path)
    at=app();at.text_area(key='question').set_value('Delete orders')
    at.button(key='run_question').click().run()
    assert 'result' in at.session_state
    monkeypatch.delenv('DRIFTSQL_TEST_DSN')
    at.text_area(key='question').set_value('How many orders are recorded?')
    at.button(key='run_question').click().run()
    assert not at.exception and 'result' not in at.session_state


def test_ui_renders_a_bounded_execution_result_with_fixture_backend(monkeypatch,tmp_path):
    from hashlib import sha256
    from src.execution.models import BackendResult
    from src.execution.postgres import PostgresReadonlyBackend
    calls=patch_dependencies(monkeypatch,tmp_path)
    def execute(self,sql,limits):
        return BackendResult(executed_sql_sha256=sha256(sql.encode()).hexdigest(),
            rows_json='[{"fixture_count":7}]',elapsed_ms=1)
    monkeypatch.setattr(PostgresReadonlyBackend,'execute_readonly',execute)
    at=app();at.text_area(key='question').set_value('How many orders are recorded?')
    at.button(key='run_question').click().run()
    assert not at.exception and at.session_state['result'].status=='EXECUTED'
    assert len(calls)==1 and at.dataframe[0].value.iloc[0]['fixture_count']==7
    assert at.session_state['result'].execution.validation.passed
