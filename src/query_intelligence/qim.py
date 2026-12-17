"""Initial query intent mapping from question text to structured intent."""

from __future__ import annotations

import re

from src.evidence.schema import load_schema_snapshot
from src.query_intelligence.models import QueryFilter, QueryIntent, QueryRequest
from src.query_intelligence.routes import candidate_relationships, unique_shortest_route


# Stable order keeps mixed unsupported requests deterministic. This is an
# input-scope guard, not a replacement for downstream SQL/DB enforcement.
UNSUPPORTED_OPERATIONS = (
    "insert", "update", "delete", "create", "drop", "alter", "truncate",
    "remove", "erase", "modify", "overwrite", "replace", "grant", "revoke",
    "vacuum", "reindex", "execute", "exec", "call", "merge", "rename",
    "add", "enable", "disable", "change", "reset", "copy", "import",
    "export", "refresh", "analyze", "commit", "rollback",
)


def _tokens(text: str) -> list[str]:
    # Keep Unicode words visible to the coverage guard. Dropping accented or
    # non-Latin qualifiers would silently broaden the interpreted question.
    return re.findall(r"\w+", text.casefold())


def _table_phrases(table_name: str) -> tuple[tuple[str, ...], ...]:
    words = table_name.split("_")
    phrases = [tuple(words), (table_name,)]
    if table_name == "order_items":
        phrases.extend((("order", "line", "items"), ("order", "line", "item")))
    if len(words) > 1:
        phrases.append((words[-1],))
    if words[-1].endswith("s"):
        phrases.append((*words[:-1], words[-1][:-1]))
        if len(words) > 1:
            phrases.append((words[-1][:-1],))
    if "name" in words:
        phrases.append(tuple(word for word in words if word != "name"))
    if table_name == "product_category_name_translation":
        phrases.extend((("category", "translation"), ("category", "name", "translation")))
    return tuple(dict.fromkeys(phrases))


def _column_phrases(column_name: str) -> tuple[tuple[str, ...], ...]:
    words = tuple(column_name.split("_"))
    return tuple(dict.fromkeys((words, (column_name,), (words[-1],))))


def _contains_phrase(tokens: list[str], phrase: list[str]) -> bool:
    if not phrase or len(phrase) > len(tokens):
        return False

    return any(
        tokens[index : index + len(phrase)] == phrase
        for index in range(len(tokens) - len(phrase) + 1)
    )


def _is_count_request(question: str) -> bool:
    tokens = _tokens(question)
    return (
        "count" in tokens
        or _contains_phrase(tokens, ["how", "many"])
        or _contains_phrase(tokens, ["number", "of"])
    )


def _table_names_in_question(question: str) -> tuple[str, ...]:
    """Find table names; prefer longer names when table phrases overlap."""
    question_tokens = _tokens(question)
    snapshot = load_schema_snapshot()
    candidates: list[tuple[int, int, str]] = []

    for table in snapshot["tables"]:
        table_name = table["table_name"]
        phrase_variants = (*_table_phrases(table_name), (snapshot["schema"], table_name))

        for phrase in phrase_variants:
            for start in range(len(question_tokens) - len(phrase) + 1):
                if question_tokens[start : start + len(phrase)] == list(phrase):
                    candidates.append(
                        (start, start + len(phrase), table_name)
                    )

    # For example, "order items" should match order_items, not orders too.
    candidates.sort(
        key=lambda match: (match[0], -(match[1] - match[0]))
    )

    matches: list[tuple[int, int, str]] = []
    occupied_tokens: set[int] = set()

    for start, end, table_name in candidates:
        token_positions = set(range(start, end))
        if token_positions & occupied_tokens:
            continue

        matches.append((start, end, table_name))
        occupied_tokens.update(token_positions)

    matches.sort(key=lambda match: match[0])
    return tuple(
        dict.fromkeys(
            f"{snapshot['schema']}.{table_name}"
            for _, _, table_name in matches
        )
    )


def _classify_operation(question: str) -> str:
    question_tokens = _tokens(question)
    tokens = set(question_tokens)

    for operation in UNSUPPORTED_OPERATIONS:
        if operation in tokens:
            return operation

    if (
        "trend" in tokens
        or _contains_phrase(question_tokens, ["over", "time"])
    ):
        return "trend"

    if {"highest", "lowest", "top", "rank"} & tokens:
        return "rank"

    if "compare" in tokens or "versus" in tokens or "vs" in tokens:
        return "compare"

    if (
        "total" in tokens
        or "sum" in tokens
        or "average" in tokens
        or "avg" in tokens
        or _is_count_request(question)
    ):
        return "aggregate"

    if "where" in tokens or "filter" in tokens:
        return "filter"

    return "select"


def _columns_mentioned(
    question: str,
    entities: tuple[str, ...],
) -> tuple[str, ...]:
    """Resolve unambiguous schema-column phrases within mentioned tables."""
    tokens = _tokens(question)
    snapshot = load_schema_snapshot()
    matches: list[tuple[int, int, str]] = []

    for entity in entities:
        table_name = entity.rsplit(".", maxsplit=1)[-1]
        table = next(
            (item for item in snapshot["tables"] if item["table_name"] == table_name),
            None,
        )
        if table is None:
            continue

        for column in table["columns"]:
            column_name = column["column_name"]
            phrases = _column_phrases(column_name)

            for phrase in phrases:
                for start in range(len(tokens) - len(phrase) + 1):
                    if tokens[start : start + len(phrase)] == list(phrase):
                        target = f"{entity}.{column_name}"
                        matches.append((start, len(phrase), target))

    # Prefer the longest, most specific field phrase at a given position.
    matches.sort(key=lambda item: (item[0], -item[1], item[2]))
    selected: list[str] = []
    occupied: set[int] = set()
    for start, phrase_length, target in matches:
        positions = set(range(start, start + phrase_length))
        if positions & occupied:
            continue
        selected.append(target)
        occupied.update(positions)

    return tuple(dict.fromkeys(selected))


def _grouped_entity(question,entities,snapshot):
    """Bind an explicit each/per table phrase, preferring its longest name."""
    tokens = _tokens(question)
    group_index = next(
        (index for index, token in enumerate(tokens[:-1]) if token in {"each", "per"}),
        None,
    )
    if group_index is None:
        return None
    candidates=[]
    for table in snapshot["tables"]:
        table_name = table["table_name"]
        entity=f"{snapshot['schema']}.{table_name}"
        if entity not in entities: continue
        for phrase in _table_phrases(table_name):
            if tokens[group_index+1:group_index+1+len(phrase)]==list(phrase):
                candidates.append((len(phrase),entity))
    if not candidates: return None
    longest=max(length for length,_ in candidates)
    matches={entity for length,entity in candidates if length==longest}
    return next(iter(matches)) if len(matches)==1 else None


def _strict_join_dimension(question,entities,*,catalog=None):
    """Resolve per-parent identity through one unique shortest strict route.

    A child foreign key is not the child's entity identity. Unsupported child
    identity/composite strategies remain unresolved instead of being guessed.
    """
    snapshot=catalog if catalog is not None else load_schema_snapshot()
    grouped=_grouped_entity(question,entities,snapshot)
    if grouped is None or len(set(entities))<2:
        return ()
    strict=tuple(edge for edge in candidate_relationships(snapshot) if edge[3]=='STRICT_VERIFIED')
    identities=set()
    for other in set(entities)-{grouped}:
        route,problem=unique_shortest_route(other,grouped,strict,4096)
        if problem or not route or route[-1][1]!=grouped:
            return ()
        identities.add(tuple(f'{grouped}.{parent_column}' for _,parent_column in route[-1][2]))
    return next(iter(identities)) if len(identities)==1 else ()


def _counted_entity(question,entities,snapshot):
    """Find the count noun after the count phrase, before a condition/group.

    Leading 'per customer' must not turn an order count into a customer count.
    Multiple bare count nouns remain unresolved rather than selecting one.
    """
    tokens=_tokens(question);start=None
    for index,token in enumerate(tokens):
        if token=='count': start=index+1;break
        if tokens[index:index+2] in (['how','many'],['number','of']): start=index+2;break
    if start is None: return None
    end=next((index for index in range(start,len(tokens))
        if tokens[index] in {'each','per','by','where','with','from','in','for','have','has'}),len(tokens))
    segment=tokens[start:end];candidates=[]
    for table in snapshot['tables']:
        entity=f"{snapshot['schema']}.{table['table_name']}"
        if entity not in entities: continue
        for phrase in _table_phrases(table['table_name']):
            for index in range(len(segment)-len(phrase)+1):
                if segment[index:index+len(phrase)]==list(phrase):
                    candidates.append((index,-len(phrase),entity))
    covered=set();found=set()
    for index,negative_length,entity in sorted(candidates):
        positions=set(range(index,index-negative_length))
        if positions & covered: continue
        covered.update(positions);found.add(entity)
    return next(iter(found)) if len(found)==1 else None


def _has_unparsed_detail(
    question: str,
    entities: tuple[str, ...],
    measures: tuple[str, ...],
    dimensions: tuple[str, ...],
    filters: tuple[QueryFilter, ...],
) -> bool:
    """Require vocabulary coverage by the bounded interpretation.

    Account for schema phrases actually used by the intent and a small grammar
    of supported requests. Predicate/link words are consumed only by a parsed
    status filter, grouping or verified lookup pattern. Remaining words must
    reach clarification rather than disappear. This is deliberately conservative,
    not a general semantic parser or a proof of arbitrary-language equivalence.
    """
    tokens = _tokens(question)
    covered: set[int] = set()

    def cover(phrase: tuple[str, ...]) -> bool:
        found = False
        for start in range(len(tokens) - len(phrase) + 1):
            if tokens[start:start + len(phrase)] == list(phrase):
                covered.update(range(start, start + len(phrase)))
                found = True
        return found

    def cover_words(words: set[str]) -> None:
        covered.update(index for index, token in enumerate(tokens) if token in words)

    snapshot = load_schema_snapshot()
    schema = snapshot["schema"]
    table_phrases = {
        f"{schema}.{table['table_name']}": (
            *_table_phrases(table["table_name"]), (schema, table["table_name"]),
        )
        for table in snapshot["tables"]
        if f"{schema}.{table['table_name']}" in entities
    }
    for phrases in table_phrases.values():
        for phrase in phrases:
            cover(phrase)

    used_fields = set(measures) | set(dimensions) | {item.field for item in filters}
    grouping_references: set[tuple[str, ...]] = set()
    for table in snapshot["tables"]:
        entity = f"{schema}.{table['table_name']}"
        if entity not in entities:
            continue
        for column in table["columns"]:
            target = f"{entity}.{column['column_name']}"
            if target not in used_fields:
                continue
            phrases = (*_column_phrases(column["column_name"]), tuple(_tokens(target)))
            for phrase in phrases:
                cover(phrase)
            if target in dimensions:
                grouping_references.update(phrases)

    # Per-entity grouping is represented by the verified relationship key,
    # rather than a user's unverified choice of join columns.
    for relation in snapshot["strict_relationships"]:
        child = f"{schema}.{relation['child_table']}"
        parent = f"{schema}.{relation['parent_table']}"
        if child not in entities or parent not in entities:
            continue
        for entity, columns in ((child, relation["child_columns"]),
                                (parent, relation["parent_columns"])):
            if any(f"{entity}.{column}" in dimensions for column in columns):
                grouping_references.update(table_phrases[entity])
    route_dimensions=_strict_join_dimension(question,entities,catalog=snapshot)
    if route_dimensions and set(route_dimensions)<=set(dimensions):
        for target in route_dimensions:
            grouping_references.update(table_phrases[target.rsplit('.',1)[0]])

    grouped = False
    for reference in grouping_references:
        for prefix in (("each",), ("per",), ("by",), ("in", "each"),
                       ("for", "each"), ("by", "each")):
            if cover((*prefix, *reference)):
                grouped = True

        if len(entities) > 1:
            cover(("associated", "with", "each", *reference))
            cover(("associated", "with", "per", *reference))
        if {f"{schema}.order_items", f"{schema}.sellers"} <= set(entities):
            cover(("supplied", "by", "each", *reference))
    if grouped:
        cover_words({"use", "uses", "have", "has"})

    # The existing non-strict lookup example expresses presence of a verified
    # lookup, not an arbitrary unparsed relationship between two named tables.
    lookup_presence = False
    if len(entities) == 2 and not dimensions and set(tokens) & {"have", "has"}:
        lookup_presence = any(
            {f"{schema}.{relation['child_table']}", f"{schema}.{relation['parent_table']}"}
            == set(entities)
            for relation in snapshot["non_strict_lookups"]
        )
        if lookup_presence:
            cover_words({"have", "has"})
    if len(entities) > 1 and not grouped and not lookup_presence:
        return True

    if len(filters) == 1 and filters[0].field == f"{schema}.orders.order_status":
        cover_words({str(filters[0].value), "where", "filter", "have", "has",
                     "with", "equal", "equals", "to"})

    cover_words({
        "how", "many", "what", "is", "are", "the", "a", "an", "of", "there",
        "count", "number", "total", "sum", "average", "avg", "show", "list",
        "give", "me", "please", "can", "could", "you", "all", "records",
        "record", "rows", "row", "entries", "entry", "recorded", "stored",
        "listed", "exist", "exists",
    })
    for scope in ("dataset", "database", "catalog", "olist"):
        cover(("in", scope))
        cover(("in", "the", scope))
    if len(entities) == 1:
        for phrases in table_phrases.values():
            for phrase in phrases:
                for prefix in ("on", "from", "in"):
                    cover((prefix, *phrase))
    return len(covered) != len(tokens)


def build_query_intent(request: QueryRequest) -> QueryIntent:
    """Create an initial intent; unresolved details remain explicit."""
    entities = _table_names_in_question(request.question)
    operation = _classify_operation(request.question)
    question_tokens = set(_tokens(request.question))
    mentioned_columns = _columns_mentioned(request.question, entities)

    measures: tuple[str, ...] = ()
    aggregation: str | None = None
    dimensions: tuple[str, ...] = ()
    filters: tuple[QueryFilter, ...] = ()
    unresolved_terms: list[str] = []

    if _is_count_request(request.question):
        measures = ("count",)
        aggregation = "count"
        counted=_counted_entity(request.question,entities,load_schema_snapshot())
        if counted is not None:
            entities=(counted,*(entity for entity in entities if entity!=counted))
        elif len(entities)>1:
            unresolved_terms.append('counted_entity')

    requested_aggregations = set()
    if {"average", "avg"} & question_tokens:
        requested_aggregations.add("avg")
    if "sum" in question_tokens or ("total" in question_tokens and not _is_count_request(request.question)):
        requested_aggregations.add("sum")

    numeric_aggregation = bool(requested_aggregations)
    if numeric_aggregation:
        if len(requested_aggregations) > 1:
            unresolved_terms.append("aggregation")
        elif mentioned_columns:
            measures = mentioned_columns
            aggregation = next(iter(requested_aggregations))
        else:
            unresolved_terms.append("measure")

    grouping_requested = (
        "each" in question_tokens
        or "by" in question_tokens
        or "per" in question_tokens
    )
    if grouping_requested:
        dimensions = tuple(
            target for target in mentioned_columns if target not in measures
        )
        if not dimensions:
            dimensions = _strict_join_dimension(request.question, entities)

    # These are recognized input literals, not verified data facts. Retrieval
    # and EEVA must still confirm the requested value against approved evidence.
    status_values = question_tokens & {
        "approved", "canceled", "created", "delivered", "invoiced",
        "processing", "shipped", "unavailable",
    }
    status_target = "olist_raw.orders.order_status"
    if status_values and "olist_raw.orders" in entities:
        if len(status_values) == 1:
            filters = (QueryFilter(field=status_target, operator="=", value=next(iter(status_values))),)
        else:
            unresolved_terms.append("status_filter:multiple_values")

    # The current contract/parser cannot faithfully express these details.
    # Preserve an explicit unresolved marker so EEVA cannot approve a simpler
    # interpretation after silently losing the original condition.
    text = request.question.casefold()
    if re.search(r"\b(last|this|next|previous|past)\s+(?:\d+\s+)?(?:day|week|month|year|quarter)s?\b|\b(today|yesterday|tomorrow|daily|weekly|monthly|yearly)\b|\b(?:19|20)\d{2}\b|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b", text):
        unresolved_terms.append("temporal_condition:" + request.question.strip())
    if re.search(r"\b(above|below|over|under|greater|less|between|at least|at most|more than|fewer than)\b|[<>!=]=?|\b\d+(?:\.\d+)?\b", text):
        unresolved_terms.append("numeric_or_comparison_condition:" + request.question.strip())
    if question_tokens & {"not", "never", "except", "excluding", "without", "neither", "nor"}:
        unresolved_terms.append("negation:" + request.question.strip())
    if "or" in question_tokens:
        unresolved_terms.append("disjunction:" + request.question.strip())
    if operation in {"rank", "trend", "compare"}:
        unresolved_terms.append("unsupported_detail:" + operation)
    if grouping_requested and not dimensions:
        unresolved_terms.append("grouping")
    # Only the single positive order-status predicate is parsed in this version.
    # Other explicit predicate clauses must remain unresolved.
    predicate_text = text
    if dimensions and len(entities) > 1:
        predicate_text = re.sub(r"\bassociated with (?:each|per) \w+\b", "", predicate_text)
    predicate_requested = bool(set(_tokens(predicate_text)) & {"where", "filter", "whose", "having", "with"})
    status_requested = bool(question_tokens & {"status", "statuses"})
    if predicate_requested or status_requested:
        if len(filters) == 1:
            clause = re.search(r"\b(?:where|with|whose|having|filter|have|has)\b(.*)", text)
            remainder = set(_tokens(clause.group(1))) if clause else set()
            allowed = {"order", "status", "is", "are", "equal", "equals", "to", "of", "a", "the", str(filters[0].value)}
            if remainder - allowed or question_tokens & {"and", "or", "whose", "having"}:
                unresolved_terms.append("additional_filter:" + request.question.strip())
        elif predicate_requested or (status_requested and not grouping_requested):
            unresolved_terms.append("filter:" + request.question.strip())

    # Short column aliases must be unique across the mentioned tables. The
    # earlier linker picked an arbitrary target when several fields matched.
    snapshot = load_schema_snapshot()
    for token in question_tokens:
        ambiguous = {
            f"{snapshot['schema']}.{table['table_name']}.{column['column_name']}"
            for table in snapshot["tables"]
            if f"{snapshot['schema']}.{table['table_name']}" in entities
            for column in table["columns"]
            if column["column_name"].split("_")[-1] == token
        }
        if len(ambiguous) > 1 and any(target in mentioned_columns for target in ambiguous):
            # A fully qualified column name is not a short alias.
            if not any(target.rsplit(".", 1)[-1] in question_tokens for target in ambiguous):
                unresolved_terms.append("ambiguous_column:" + token)

    if operation == "aggregate" and not measures:
        unresolved_terms.append("measure")

    if not entities:
        unresolved_terms.append("entity")

    if _has_unparsed_detail(request.question, entities, measures, dimensions, filters):
        unresolved_terms.append("unparsed_detail:" + request.question.strip())

    return QueryIntent(
        request_id=request.request_id,
        database_id=request.database_id,
        operation=operation,
        entities=entities,
        measures=measures,
        aggregation=aggregation,
        dimensions=dimensions,
        filters=filters,
        unresolved_terms=tuple(dict.fromkeys(unresolved_terms)),
    )
