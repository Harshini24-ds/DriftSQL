"""Terminal row/clarification integration with labelled model/DB I/O fixtures."""
import json
import sys
from scripts import month3_demo as flow
from scripts import month4_query as cli
from src.data.adapters.olist import OlistAdapter
from src.query_intelligence.ollama import OllamaInterpreter
from src.text_to_sql import ModelCompletion
from src.text_to_sql.ollama import OllamaSQLProvider


class Cursor:
    def __init__(self):
        self.rows=[{'order_id':'fixture-order-one','order_status':'delivered'},
                   {'order_id':'fixture-order-two','order_status':'delivered'}]
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql): self.sql=sql
    def fetchmany(self,size):
        rows=self.rows[:size];self.rows=self.rows[size:];return rows


class Connection:
    def __init__(self): self.calls=[];self.cursor_object=Cursor();self.rolled_back=False
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql,params=None): self.calls.append(sql)
    def cursor(self,*,name): return self.cursor_object
    def rollback(self): self.rolled_back=True


def patch_io(monkeypatch,*,forbid_models=False):
    catalog=flow.CatalogAdapter().catalog;connections=[];model_calls=[]
    monkeypatch.setenv('DRIFTSQL_TEST_DSN','private-engineering-fixture-dsn')
    monkeypatch.setattr(OlistAdapter,'get_schema_snapshot',lambda self:catalog)
    monkeypatch.setattr(OlistAdapter,'can_select',lambda *args:True)
    def connect(self,*,read_only):
        assert read_only
        connection=Connection();connections.append(connection);return connection
    monkeypatch.setattr(OlistAdapter,'_connect',connect)
    def model(self,prompt,schema,settings):
        assert not forbid_models
        model_calls.append(prompt)
        return ModelCompletion(content=json.dumps(dict(sql="SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered'",
            selected_tables=['olist_raw.orders'],selected_columns=['olist_raw.orders.order_id','olist_raw.orders.order_status'],assumptions=[])),
            model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    monkeypatch.setattr(OllamaSQLProvider,'complete',model)
    def no_qim(*args): raise AssertionError('Unexpected intent model load')
    monkeypatch.setattr(OllamaInterpreter,'from_config',no_qim)
    monkeypatch.setattr('builtins.input',lambda prompt:'order_id,order_status')
    return connections,model_calls


def test_terminal_clarification_to_real_validator_and_executor_with_fixture_io(tmp_path,monkeypatch,capsys):
    connections,model_calls=patch_io(monkeypatch)
    monkeypatch.setattr(sys,'argv',['month4_query.py','--question','Show orders where order status is delivered',
        '--interactive','--execute','--max-rows','1','--deterministic-qim','--output-root',str(tmp_path)])
    assert cli.main()==0
    output=capsys.readouterr().out
    assert 'NEEDS_CLARIFICATION' in output and 'status: EXECUTED' in output
    assert len(model_calls)==1 and len(connections)==3
    assert all(connection.rolled_back for connection in connections)
    results=[json.loads(path.read_text()) for path in tmp_path.glob('*/result.json')]
    final=next(result for result in results if result['status']=='EXECUTED')
    initial=next(result for result in results if result['status']=='NEEDS_CLARIFICATION')
    assert final['parent_trace_id']==initial['trace_id'] and final['clarification_cycles']==1
    assert final['execution']['row_count']==1 and final['execution']['truncated']
    assert json.loads(final['execution']['rows_json'])[0]['order_id']=='fixture-order-one'
    assert 'private-engineering-fixture-dsn' not in output


def test_evidence_only_interactive_column_selection_never_loads_a_model(tmp_path,monkeypatch,capsys):
    connections,model_calls=patch_io(monkeypatch,forbid_models=True)
    monkeypatch.setattr(sys,'argv',['month4_query.py','--question','Show orders where order status is delivered',
        '--interactive','--check-only','--output-root',str(tmp_path)])
    assert cli.main()==0
    output=capsys.readouterr().out
    assert 'NEEDS_CLARIFICATION' in output and 'EVIDENCE_READY' in output
    assert model_calls==[] and connections==[]
