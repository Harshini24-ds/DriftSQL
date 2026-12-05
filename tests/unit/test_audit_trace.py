"""Trace isolation, provenance and path boundaries."""
import json
import pytest
from src.audit.trace import RequestTrace


def test_trace_artifacts_and_events_are_scoped_to_one_unique_request(tmp_path):
    first, second = RequestTrace(tmp_path), RequestTrace(tmp_path)
    first.save('result.json', {'status': 'REJECTED'})
    first.event('EEVA', 'REJECT', elapsed_ms=2)
    assert first.trace_id != second.trace_id
    assert json.loads((first.directory/'result.json').read_text()) == {'status': 'REJECTED'}
    assert json.loads((first.directory/'events.jsonl').read_text())['stage'] == 'EEVA'
    assert not (second.directory/'result.json').exists()
    with pytest.raises(FileExistsError): first.save('result.json', {})


@pytest.mark.parametrize('name', ['../secret.json', '..\\secret.json', 'sub/file.json', 'plain.txt'])
def test_trace_rejects_path_traversal_and_non_json_filenames(tmp_path, name):
    with pytest.raises(ValueError): RequestTrace(tmp_path).save(name, {})
