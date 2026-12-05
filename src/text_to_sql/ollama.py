"""Pinned local Ollama provider. No download, cloud fallback, or automatic retry."""
import json
from pathlib import Path
import re
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field

from src.query_intelligence.ollama import OllamaInterpreter
from src.text_to_sql.models import GenerationSettings, ModelCompletion


class OllamaSQLConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    provider: str = 'ollama'
    endpoint: str = 'http://127.0.0.1:11434'
    timeout_seconds: float = Field(default=180, gt=0, le=300)
    settings: GenerationSettings


class _OllamaSQLTransport(OllamaInterpreter):
    # SQL generation can use a longer bounded CPU deadline. The independent
    # QIM interpreter keeps its existing 180-second maximum and 90s config.
    MAX_TIMEOUT_SECONDS = 300


class OllamaSQLProvider:
    def __init__(self, config: OllamaSQLConfig):
        if config.provider != 'ollama':
            raise ValueError('This adapter supports the local Ollama provider only')
        if not re.fullmatch('[a-f0-9]{64}', config.settings.model_revision):
            raise ValueError('Ollama requires a full pinned SHA256 model digest')
        self.config = config
        self.transport = _OllamaSQLTransport(model=config.settings.model, endpoint=config.endpoint,
            timeout_seconds=config.timeout_seconds, expected_digest=config.settings.model_revision)

    @classmethod
    def from_config(cls, path=None):
        path = Path(path) if path else Path(__file__).with_name('sqlcoder_config.json')
        return cls(OllamaSQLConfig.model_validate_json(path.read_text(encoding='utf-8')))

    def complete(self, prompt: str, schema: dict, settings: GenerationSettings) -> ModelCompletion:
        if settings != self.config.settings:
            raise ValueError('Generation settings differ from the configured provider')
        started = perf_counter()
        matches = [x for x in self.transport._request('/api/tags')['models'] if x['name'] == settings.model]
        if len(matches) != 1 or matches[0]['digest'] != settings.model_revision:
            raise ValueError('Configured model is absent or its pinned digest changed')
        result = self.transport._request('/api/generate', {
            'model': settings.model, 'prompt': prompt, 'format': schema, 'raw': True,
            'stream': False, 'keep_alive': 0,
            'options': {'temperature': settings.temperature, 'seed': settings.seed,
                        'num_predict': settings.max_output_tokens, 'num_ctx': settings.context_tokens}})
        if not result.get('done') or result.get('done_reason') == 'length':
            raise ValueError('Incomplete SQL-model output')
        if result.get('model') != settings.model:
            raise ValueError('SQL response model identity mismatch')
        prompt_tokens, output_tokens = result.get('prompt_eval_count'), result.get('eval_count')
        if (type(prompt_tokens) is not int or type(output_tokens) is not int
                or min(prompt_tokens, output_tokens) < 0):
            raise ValueError('Missing model token-usage counters')
        if prompt_tokens + settings.max_output_tokens >= settings.context_tokens:
            raise ValueError('Model request is at the context limit; refuse a potentially truncated prompt')
        matches_after = [x for x in self.transport._request('/api/tags')['models'] if x['name'] == settings.model]
        if len(matches_after) != 1 or matches_after[0]['digest'] != settings.model_revision:
            raise ValueError('Pinned model changed during generation')
        return ModelCompletion(content=result['response'], model=result['model'],
            model_revision=settings.model_revision, prompt_tokens=prompt_tokens, output_tokens=output_tokens,
            elapsed_ms=(perf_counter()-started)*1000, load_ms=result.get('load_duration', 0)/1e6)
