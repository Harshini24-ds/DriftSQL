"""Transport fixture tests; actual local-model checks are saved separately."""
import pytest

from src.text_to_sql.ollama import OllamaSQLConfig, OllamaSQLProvider
from src.text_to_sql.models import GenerationSettings


def config(**kwargs):
    return OllamaSQLConfig(settings=GenerationSettings(model='test-model', model_revision='a'*64), **kwargs)


def setup_provider(monkeypatch, *, result_change=None, wrong_digest=False, change_after=False):
    provider = OllamaSQLProvider(config())
    calls = []
    def request(path, payload=None):
        calls.append((path,payload))
        if path == '/api/tags':
            digest = 'b'*64 if wrong_digest or (change_after and len(calls)>1) else 'a'*64
            return {'models':[{'name':'test-model','digest':digest}]}
        return {'model':'test-model','done':True,'done_reason':'stop','response':'{}',
                'prompt_eval_count':100,'eval_count':20, **(result_change or {})}
    monkeypatch.setattr(provider.transport.__class__, '_request', lambda self, path, payload=None: request(path,payload))
    return provider,calls


def test_ollama_uses_pinned_raw_structured_generation(monkeypatch):
    provider,calls = setup_provider(monkeypatch)
    output=provider.complete('prompt', {'type':'object'}, provider.config.settings)
    assert output.model_revision == 'a'*64
    payload=calls[1][1]
    assert payload['raw'] is True and payload['stream'] is False
    assert payload['format'] == {'type':'object'} and payload['keep_alive'] == 0
    assert payload['options']['seed'] == 42 and payload['options']['num_ctx'] == 8192


def test_changed_digest_stops_before_generation(monkeypatch):
    provider,calls=setup_provider(monkeypatch,wrong_digest=True)
    with pytest.raises(ValueError, match='pinned digest'):
        provider.complete('prompt', {}, provider.config.settings)
    assert len(calls)==1


@pytest.mark.parametrize('change', [{'done':False},{'done_reason':'length'},{'model':'different'},
    {'prompt_eval_count':None},{'prompt_eval_count':8000},{'eval_count':-1}])
def test_incomplete_wrong_or_truncated_responses_fail_without_retry(monkeypatch,change):
    provider,calls=setup_provider(monkeypatch,result_change=change)
    with pytest.raises(ValueError):
        provider.complete('prompt', {}, provider.config.settings)
    assert len(calls)==2


def test_digest_change_during_request_is_detected(monkeypatch):
    provider,_=setup_provider(monkeypatch,change_after=True)
    with pytest.raises(ValueError, match='changed during'):
        provider.complete('prompt', {}, provider.config.settings)


@pytest.mark.parametrize('endpoint', ['https://example.com','http://192.168.1.2:11434','http://user:pw@localhost:11434'])
def test_local_adapter_does_not_allow_remote_urls(endpoint):
    with pytest.raises(ValueError):
        OllamaSQLProvider(config(endpoint=endpoint))


def test_sql_timeout_reaches_the_http_transport_without_extending_qim(monkeypatch):
    import io
    from src.query_intelligence.ollama import OllamaInterpreter
    provider=OllamaSQLProvider(config(timeout_seconds=300))
    calls=[]
    class Opener:
        def open(self,request,*,timeout):
            calls.append((request.full_url,timeout))
            return io.BytesIO(b'{"models": []}')
    monkeypatch.setattr('src.query_intelligence.ollama.build_opener',lambda *args:Opener())
    assert provider.transport._request('/api/tags')=={'models':[]}
    assert calls==[('http://127.0.0.1:11434/api/tags',300)]
    assert OllamaInterpreter().timeout_seconds==90
    with pytest.raises(ValueError,match='timeout'):
        OllamaInterpreter(timeout_seconds=300)


@pytest.mark.parametrize('timeout',[0,-1,301,600,float('inf'),float('nan')])
def test_sql_timeout_remains_finite_and_bounded(timeout):
    with pytest.raises(ValueError):
        config(timeout_seconds=timeout)


def test_sql_timeout_does_not_trigger_an_automatic_model_retry(monkeypatch):
    provider=OllamaSQLProvider(config(timeout_seconds=300))
    calls=[]
    def request(self,path,payload=None):
        calls.append(path)
        if path=='/api/tags':
            return {'models':[{'name':'test-model','digest':'a'*64}]}
        raise TimeoutError('fixture timeout')
    monkeypatch.setattr(provider.transport.__class__,'_request',request)
    with pytest.raises(TimeoutError):
        provider.complete('prompt',{},provider.config.settings)
    assert calls==['/api/tags','/api/generate']
