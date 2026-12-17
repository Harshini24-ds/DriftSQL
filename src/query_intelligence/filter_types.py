"""Type checks for structured filter proposals and authoritative schema facts."""
from datetime import date, datetime
import math
import re

NUMERIC_TYPES = frozenset({'smallint', 'integer', 'bigint', 'numeric', 'decimal',
                           'real', 'double precision', 'int2', 'int4', 'int8', 'float4', 'float8'})
TEMPORAL_TYPES = frozenset({'date', 'timestamp without time zone', 'timestamp with time zone',
                            'timestamp', 'timestamptz'})
ORDERED_OPERATORS = frozenset({'>', '>=', '<', '<='})
MEMBERSHIP_OPERATORS = frozenset({'=', '!='})


def base_type(data_type):
    if not isinstance(data_type, str):
        return ''
    return ' '.join(re.sub(r'\([^)]*\)', '', data_type or '').casefold().split())


def compatible_filter(data_type, operator, value):
    data_type = base_type(data_type)
    if operator not in ORDERED_OPERATORS | MEMBERSHIP_OPERATORS:
        return False
    if data_type in NUMERIC_TYPES:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return math.isfinite(value)
        except (OverflowError, TypeError):
            return False
    if data_type in TEMPORAL_TYPES:
        if not isinstance(value, str):
            return False
        try:
            if data_type == 'date':
                date.fromisoformat(value)
            else:
                datetime.fromisoformat(value)
            return True
        except ValueError:
            return False
    if operator in ORDERED_OPERATORS:
        return False
    if data_type in {'boolean', 'bool'}:
        return isinstance(value, bool)
    return data_type in {'text','character varying','character','varchar','char','uuid','citext'} and isinstance(value, str)
