"""Bind explicit user column selections to the server catalog, never evidence facts."""
from src.query_intelligence.models import QueryIntent

ROW_OPERATIONS = frozenset({'select', 'filter', 'lookup'})
PROJECTION_REQUIRED = 'projection_selection_required'


def normalize_projection_selection(columns, catalog, *, entities=None):
    if not columns or isinstance(columns, str) or len(columns) > 128:
        raise ValueError('Select one or more explicit output columns')
    fields = {f"{catalog['schema']}.{table['table_name']}.{column['column_name']}"
        for table in catalog['tables']
        if entities is None or f"{catalog['schema']}.{table['table_name']}" in entities
        for column in table['columns']}
    selected = []
    for name in columns:
        if not isinstance(name, str) or not name.strip() or '*' in name:
            raise ValueError('Only explicit column identifiers may be selected')
        name = name.strip()
        candidates = [field for field in fields if field == name or
            ('.' not in name and field.rsplit('.', 1)[1] == name) or
            (name.count('.') == 1 and '.'.join(field.split('.')[-2:]) == name)]
        if len(candidates) != 1:
            raise ValueError('A selected field is unknown, ambiguous or outside the requested entities')
        selected.append(candidates[0])
    if len(set(selected)) != len(selected):
        raise ValueError('Output columns must be unique')
    return tuple(selected)


def bind_row_projections(intent, columns, catalog):
    if intent.operation not in ROW_OPERATIONS:
        if columns is not None or intent.projections:
            raise ValueError('Output-column selections are supported only for row queries')
        return intent
    selected = columns if columns is not None else intent.projections
    projections = normalize_projection_selection(selected, catalog, entities=intent.entities) if selected else ()
    unresolved = [term for term in intent.unresolved_terms if term != PROJECTION_REQUIRED]
    if not projections:
        unresolved.append(PROJECTION_REQUIRED)
    return QueryIntent.model_validate({**intent.model_dump(mode='json'), 'projections': projections,
        'unresolved_terms': tuple(dict.fromkeys(unresolved))})
