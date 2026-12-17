"""Bounded local Ollama transport; no SDK, paid API or model download needed."""
from dataclasses import dataclass
import json
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Local inference redirects are not allowed')


@dataclass(frozen=True)
class OllamaInterpreter:
    MAX_TIMEOUT_SECONDS: ClassVar[float] = 180
    model: str = 'qwen3:4b-instruct'
    endpoint: str = 'http://127.0.0.1:11434'
    timeout_seconds: float = 90
    expected_digest: str | None = None

    @classmethod
    def from_config(cls, path=None):
        settings = json.loads(Path(path or Path(__file__).with_name('hybrid_config.json')).read_text(encoding='utf-8'))
        if not isinstance(settings, dict) or set(settings) != {'model','endpoint','timeout_seconds','expected_digest'}:
            raise ValueError('Invalid local model configuration')
        return cls(**settings)

    def __post_init__(self):
        parts = urlsplit(self.endpoint)
        if (parts.scheme != 'http' or parts.hostname not in {'127.0.0.1', 'localhost', '::1'}
                or parts.username or parts.password or parts.query or parts.fragment
                or parts.path not in {'', '/'}):
            raise ValueError('Ollama endpoint must be a local HTTP origin')
        if not 0 < self.timeout_seconds <= self.MAX_TIMEOUT_SECONDS or not self.model.strip():
            raise ValueError('Invalid model or timeout')

    def _request(self, path, payload=None):
        request = Request(self.endpoint.rstrip('/') + path,
                          data=None if payload is None else json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json'})
        # Ignore external HTTP proxies for the explicitly local inference server.
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=self.timeout_seconds) as response:
            body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError('Model response exceeds size bound')
        return json.loads(body)

    def complete(self, messages, schema):
        tags = self._request('/api/tags')
        matches = [item for item in tags['models'] if item['name'] == self.model]
        if len(matches) != 1:
            raise ValueError('Configured model is not installed')
        digest = matches[0]['digest']
        if self.expected_digest and digest != self.expected_digest:
            raise ValueError('Configured model digest changed')
        result = self._request('/api/chat', {
            'model': self.model, 'messages': messages, 'format': schema, 'stream': False,
            'options': {'temperature': 0, 'seed': 0, 'num_predict': 1500, 'num_ctx': 8192},
        })
        if not result.get('done') or result.get('done_reason') == 'length':
            raise ValueError('Incomplete model output')
        if result.get('model') != self.model:
            raise ValueError('Response model differs from configured model')
        return result['message']['content'], digest
