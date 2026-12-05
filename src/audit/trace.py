"""Local request traces containing explicit artifacts, never connection objects."""
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4


class RequestTrace:
    def __init__(self, root, *, on_event=None):
        self.trace_id = uuid4().hex
        self.directory = Path(root)/self.trace_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.on_event = on_event

    def save(self, name, value):
        if Path(name).name != name or '/' in name or '\\' in name or not name.endswith('.json'):
            raise ValueError('Trace artifacts require a plain JSON filename')
        data = value.model_dump(mode='json') if hasattr(value, 'model_dump') else value
        payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
        target = self.directory/name
        # Never overwrite an earlier stage/attempt within a request.
        with target.open('x', encoding='utf-8') as handle:
            handle.write(payload)

    def event(self, stage, outcome, *, elapsed_ms=None):
        data = {'time': datetime.now(timezone.utc).isoformat(), 'stage': stage, 'outcome': outcome}
        if elapsed_ms is not None:
            data['elapsed_ms'] = elapsed_ms
        with (self.directory/'events.jsonl').open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(data, allow_nan=False)+'\n')
        if self.on_event is not None:
            self.on_event(stage, outcome)


class TracedSQLProvider:
    def __init__(self, provider, trace):
        self.provider, self.trace, self.calls = provider, trace, 0

    def complete(self, prompt, schema, settings):
        self.calls += 1
        prefix = 'sql_call_'+str(self.calls)
        self.trace.save(prefix+'_request.json', {'prompt': prompt, 'response_schema': schema,
            'settings': settings.model_dump(mode='json')})
        self.trace.event('SQL_MODEL', 'CALL_'+str(self.calls)+'_STARTED')
        result = self.provider.complete(prompt, schema, settings)
        self.trace.save(prefix+'_completion.json', result)
        return result
