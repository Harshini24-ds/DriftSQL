"""Draft annotation authoring and structural audit; never run QIM or EEVA.

Gold proposals are an offline interpretation of a written scenario, not predictions.
Human review, scenario materialization, split freeze and execution are later steps.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from experiments.month5_data import dataset_readiness, question_key, runtime_question

CONDITIONS = ('clean', 'missing', 'stale', 'ambiguous', 'conflicting',
              'relationship-change', 'permission-denied', 'combined')
VERSION = 'month5-review-draft-v1'
DATASET_ID = 'olist-month5-challenge-draft-v1'

# Explicit author-written semantics. These do not come from parsed intents,
# predicted obligations, generated SQL, test expectations or EEVA outputs.
# Field names retain the actual Olist source spellings.
def base_specs():
    specs = []
    def add(question, measure, aggregation, dimension=None, joins=(), *, note=''):
        specs.append(dict(question=question, measure='olist_raw.' + measure,
            aggregation=aggregation, dimension='olist_raw.' + dimension if dimension else None,
            join_edges=list(joins), interpretation_note=note))
    # Each column/dimension/aggregate combination has a concrete meaning. They
    # are still proposals: reviewers must merge related families before splitting.
    for field, label in [('price', 'item price'), ('freight_value', 'item freight value')]:
        for column, label2 in [('order_id', 'order ID'), ('product_id', 'product ID'), ('seller_id', 'seller ID')]:
            add(f'What is the average {label} grouped by {label2} in the order-item records?',
                'order_items.' + field, 'AVG', 'order_items.' + column)
    for column, label in [('payment_type', 'payment type'), ('payment_installments', 'installment count'),
                          ('payment_sequential', 'payment sequence number')]:
        add(f'What is the total recorded payment value for each {label}?',
            'order_payments.payment_value', 'SUM', 'order_payments.' + column,
            note='Payment-row totals; neither revenue nor unique orders. NULL groups are retained.')
    for field, label in [('product_weight_g', 'weight in grams'), ('product_length_cm', 'length in centimeters'),
                         ('product_height_cm', 'height in centimeters'), ('product_width_cm', 'width in centimeters'),
                         ('product_name_lenght', 'recorded name length')]:
        add(f'What is the average product {label} for each original product category?',
            'products.' + field, 'AVG', 'products.product_category_name')
    add('What is the maximum recorded item price?', 'order_items.price', 'MAX')
    add('What is the minimum recorded item freight value?', 'order_items.freight_value', 'MIN')
    add('What is the maximum recorded payment value?', 'order_payments.payment_value', 'MAX')
    add('What is the minimum product weight in grams?', 'products.product_weight_g', 'MIN')
    add('What is the maximum product width in centimeters?', 'products.product_width_cm', 'MAX')
    add('What is the minimum product height in centimeters?', 'products.product_height_cm', 'MIN')
    orders = ('order_items.order_id=orders.order_id',)
    products = ('order_items.product_id=products.product_id',)
    sellers = ('order_items.seller_id=sellers.seller_id',)
    customers = orders + ('orders.customer_id=customers.customer_id',)
    dims = [
        ('orders.order_status', 'recorded order status', orders),
        ('products.product_category_name', 'original product category', products),
        ('sellers.seller_state', 'seller state', sellers),
        ('sellers.seller_city', 'seller city', sellers),
        ('sellers.seller_zip_code_prefix', 'seller postal-code prefix', sellers),
        ('customers.customer_state', 'customer state', customers),
        ('customers.customer_city', 'customer city', customers),
        ('customers.customer_unique_id', 'unique customer identifier', customers),
        ('customers.customer_zip_code_prefix', 'customer postal-code prefix', customers),
        ('products.product_weight_g', 'recorded product weight in grams', products),
        ('products.product_length_cm', 'recorded product length in centimeters', products),
        ('products.product_height_cm', 'recorded product height in centimeters', products),
    ]
    for field, label in [('price', 'item price'), ('freight_value', 'item freight value')]:
        for dimension, dim_label, edges in dims:
            add(f'What is the average {label} by {dim_label}, counting each matching order-item row once?',
                'order_items.' + field, 'AVG', dimension, edges,
                note='INNER joins along verified child-to-parent keys; no item deduplication and no currency claim.')
    payment_orders = ('order_payments.order_id=orders.order_id',)
    payment_customers = payment_orders + ('orders.customer_id=customers.customer_id',)
    for dimension, label, edges in [
        ('orders.order_status', 'order status', payment_orders),
        ('customers.customer_state', 'customer state', payment_customers),
        ('customers.customer_city', 'customer city', payment_customers),
        ('customers.customer_unique_id', 'unique customer identifier', payment_customers),
        ('customers.customer_zip_code_prefix', 'customer postal-code prefix', payment_customers),
        ('orders.order_purchase_timestamp', 'exact order purchase timestamp', payment_orders),
        ('orders.order_estimated_delivery_date', 'exact estimated delivery timestamp', payment_orders),
        ('orders.order_approved_at', 'exact order approval timestamp', payment_orders),
    ]:
        add(f'What is the sum of payment-row values for each {label}?',
            'order_payments.payment_value', 'SUM', dimension, edges,
            note='Payment-row sum; exact timestamp grouping where requested, not calendar-day bucketing.')
    for dimension, label in [('products.product_category_name', 'original product category'),
                              ('sellers.seller_state', 'seller state'),
                              ('customers.customer_state', 'customer state'),
                              ('orders.order_status', 'order status')]:
        edges = products if dimension.startswith('products.') else sellers if dimension.startswith('sellers.') else customers if dimension.startswith('customers.') else orders
        add(f'What is the highest individual recorded item price for each {label}?',
            'order_items.price', 'MAX', dimension, edges,
            note='Maximum of individual item rows; not maximum order total.')
    for dimension, label, edges in [
        ('sellers.seller_state', 'seller state', sellers),
        ('customers.customer_state', 'customer state', customers),
        ('orders.order_status', 'order status', orders),
        ('products.product_category_name', 'original product category', products),
    ]:
        add(f'What is the total recorded item freight value for each {label}?',
            'order_items.freight_value', 'SUM', dimension, edges,
            note='Sum of recorded freight on each item row; no currency, tax or revenue definition is assumed.')
    if len(specs) != 60:
        raise ValueError('Authoring list must contain 60 base questions')
    return specs


SOURCE_TYPES = {
    'SCHEMA': ['active_postgresql_catalog', 'current_schema_snapshot'],
    'METADATA': ['approved_metadata_catalog'],
    'PERMISSION': ['active_postgresql_role'],
    'RELATIONSHIP': ['live_pk_fk_catalog', 'approved_relationship_evidence'],
    'DOCUMENT': ['approved_documentation'],
}


def _obligations(spec, qid):
    """Authoring checklist from explicit reference semantics, not runtime R(q)."""
    values = {}
    def need(kind, target, constraint, reason):
        key = (kind, target)
        # A key used in a join needs the stronger join-key access annotation.
        if key not in values or constraint == 'role_allows_join_key_read':
            values[key] = dict(evidence_type=kind, canonical_target_id=target,
                constraint_type=constraint, mandatory=True,
                expected_source_types=SOURCE_TYPES[kind], reason=reason)
    tables = {spec['measure'].rsplit('.', 1)[0]}
    if spec['dimension']:
        tables.add(spec['dimension'].rsplit('.', 1)[0])
    for edge in spec['join_edges']:
        for side in edge.split('='):
            tables.add('olist_raw.' + side.rsplit('.', 1)[0])
    for table in sorted(tables):
        need('SCHEMA', table, 'entity_exists', 'The reference query reads this table.')
        need('PERMISSION', table, 'role_allows_access', 'The active role must be allowed to read this table.')
    for field in (spec['measure'], spec['dimension']):
        if field:
            need('SCHEMA', field, 'field_exists', 'The requested aggregate or grouping reads this field.')
            need('PERMISSION', field, 'role_allows_column_read', 'The active role must be allowed to read this field.')
    need('METADATA', spec['measure'], 'field_description', 'The numeric measure needs approved meaning and units; no currency is inferred.')
    for edge in spec['join_edges']:
        left, right = edge.split('=')
        child, parent = ('olist_raw.' + side.rsplit('.', 1)[0] for side in (left, right))
        need('RELATIONSHIP', child + ' -> ' + parent, 'join_relationship', 'This verified child-to-parent edge is needed by the reference query.')
        for side in (left, right):
            need('PERMISSION', 'olist_raw.' + side, 'role_allows_join_key_read', 'The join reads this exact key; a table grant alone is insufficient.')
    if spec['join_edges']:
        need('DOCUMENT', 'olist_raw', 'applicable_dataset_rules', 'The approved strict-relationship join policy applies.')
    return [dict(gold_obligation_id=f'{qid}-R{index:02}', database_id='olist_primary', **v)
            for index, v in enumerate(values.values(), 1)]


def reference_sql(spec):
    """Readable PostgreSQL oracle proposal, generated only from author semantics."""
    measure = spec['measure'].removeprefix('olist_raw.')
    root = measure.split('.')[0]
    dim = spec['dimension'].removeprefix('olist_raw.') if spec['dimension'] else None
    select = (dim + ' AS group_key, ' if dim else '') + spec['aggregation'] + '(' + measure + ') AS value'
    sql = 'SELECT ' + select + ' FROM olist_raw.' + root + ' AS ' + root
    seen = {root}
    for edge in spec['join_edges']:
        left, right = edge.split('=')
        new = right.split('.')[0]
        if left.split('.')[0] not in seen or new in seen:
            raise ValueError('Reference route must be an explicit outward child-to-parent chain')
        sql += ' JOIN olist_raw.' + new + ' AS ' + new + ' ON ' + left + ' = ' + right
        seen.add(new)
    return sql + (' GROUP BY ' + dim if dim else '')


def scenario_profiles():
    """Written policy proposals. No implementation decision/state function is used.

    'Irrelevant' faults are outside Gold R(q). All fault payloads must be signed
    by an experiment-only approved registry; changing content without changing
    its trusted reference would be a provenance test instead of a conflict test.
    """
    def profile(pid, condition, decision, rule, description, faults=(), *,
                recovery='not_needed', cycles=None, reasons=(), conflicts=False, denied=False):
        return dict(profile_id=pid, condition=condition, proposed_decision=decision,
            policy_rule=rule, description=description, fault_specs=list(faults),
            recovery=dict(expected=recovery, proposed_completed_cycles=cycles,
                user_cannot_override_source_facts=True),
            proposed_reason_codes=list(reasons), mandatory_conflict=conflicts,
            permission_denied=denied, materialization_status='NOT_IMPLEMENTED',
            annotation_status='DRAFT', provenance_requirement='Trusted current references are independent of retrieved records.')
    return [
        profile('C0', 'clean', 'GENERATE', 'G1', 'All mandatory evidence is current, applicable, consistent and accessible.', reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('C1', 'clean', 'GENERATE', 'G1', 'All mandatory evidence passes; duplicate equivalent approved metadata must not create a conflict.', ['equivalent_duplicate_metadata'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('C2', 'clean', 'GENERATE', 'G1', 'A future version is not applicable yet; the current effective version is supplied.', ['future_document_outside_effective_period'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('M0', 'missing', 'CLARIFY', 'C1', 'Required measure metadata is absent from retrieval, while the approved store can provide it.', ['omit_required_metadata'], recovery='approved_refresh_succeeds', cycles=1, reasons=['METADATA_MISSING_RECOVERABLE']),
        profile('M1', 'missing', 'REJECT', 'R1', 'Required table schema is confirmed unavailable and no authoritative refresh exists.', ['confirmed_absent_required_schema'], reasons=['SCHEMA_MISSING_CRITICAL']),
        profile('M2', 'missing', 'GENERATE', 'G1', 'Only metadata for an unrequested table is absent; every mandatory item is supplied.', ['omit_irrelevant_metadata'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('M3', 'missing', 'CLARIFY', 'C1', 'Required metadata has an approved retrieval action, but its source will remain unavailable during recovery.', ['omit_required_metadata', 'recovery_source_unavailable'], recovery='recovery_fails', reasons=['METADATA_MISSING_RECOVERABLE']),
        profile('S0', 'stale', 'CLARIFY', 'C2', 'Required cached schema differs from the authoritative current catalog; an approved refresh is available.', ['old_required_schema_version'], recovery='approved_refresh_succeeds', cycles=1, reasons=['SCHEMA_STALE_RECOVERABLE']),
        profile('S1', 'stale', 'CLARIFY', 'C2', 'Required metadata is superseded by an independently registered approved version.', ['superseded_required_metadata'], recovery='approved_refresh_succeeds', cycles=1, reasons=['EVIDENCE_STALE_RECOVERABLE']),
        profile('S2', 'stale', 'GENERATE', 'G1', 'Only an unrequested field has stale evidence. All mandatory evidence remains current.', ['stale_irrelevant_metadata'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('S3', 'stale', 'CLARIFY', 'C2', 'At the documented effective-date boundary, an old required version has expired and the newly effective approved version can be fetched.', ['required_metadata_effective_boundary'], recovery='approved_refresh_succeeds', cycles=1, reasons=['EVIDENCE_STALE_RECOVERABLE']),
        profile('A0', 'ambiguous', 'CLARIFY', 'C3', 'The required measure description has two applicable approved interpretations and no selected meaning; an approved source-owner resolution is available.', ['required_measure_interpretation_ambiguity'], recovery='approved_resolution_succeeds', reasons=['EVIDENCE_AMBIGUOUS']),
        profile('A1', 'ambiguous', 'GENERATE', 'G1', 'An unrequested business term has competing meanings; the question explicitly requests a physical field whose mandatory evidence is unambiguous.', ['irrelevant_glossary_ambiguity'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('A2', 'ambiguous', 'CLARIFY', 'C3', 'Required approved interpretations remain unresolved; the user supplies no permissible clarification. No direct generation is allowed.', ['required_measure_interpretation_ambiguity', 'no_approved_resolution'], recovery='unresolved_without_answer', reasons=['EVIDENCE_AMBIGUOUS']),
        profile('F0', 'conflicting', 'CLARIFY', 'C4', 'Current approved sources disagree on a required named fact; a higher-authority source can resolve it through an approved refresh.', ['required_fact_unequal_authority_conflict'], recovery='approved_refresh_succeeds', cycles=1, reasons=['EVIDENCE_CONFLICT_RECOVERABLE'], conflicts=True),
        profile('F1', 'conflicting', 'REJECT', 'R2', 'Equally authoritative current sources contradict the same required fact and no approved resolution route exists.', ['required_fact_equal_authority_conflict', 'no_approved_resolution'], reasons=['EVIDENCE_CONFLICT_CRITICAL'], conflicts=True),
        profile('F2', 'conflicting', 'GENERATE', 'G1', 'Contradictory facts concern an unrequested field and are outside the mandatory evidence scope.', ['irrelevant_fact_conflict'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('F3', 'conflicting', 'CLARIFY', 'C4', 'A required conflict has an approved recovery route, but reloading returns the same conflicting facts.', ['required_fact_unequal_authority_conflict', 'unchanged_recovery'], recovery='no_progress_rejects', cycles=1, reasons=['EVIDENCE_CONFLICT_RECOVERABLE'], conflicts=True),
        profile('L0', 'relationship-change', 'CLARIFY', 'C2', 'A required relationship is cached under an old schema hash; the verified current strict edge is refreshable.', ['stale_required_relationship'], recovery='approved_refresh_succeeds', cycles=1, reasons=['RELATIONSHIP_STALE_RECOVERABLE']),
        profile('L1', 'relationship-change', 'REJECT', 'R1', 'The required strict relationship is confirmed removed, with no alternate approved path.', ['removed_required_relationship'], reasons=['RELATIONSHIP_MISSING_CRITICAL']),
        profile('L2', 'relationship-change', 'GENERATE', 'G1', 'A relationship changes outside the requested tables; all required paths are current. A single-table query needs no join approval.', ['changed_irrelevant_relationship'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('P0', 'permission-denied', 'REJECT', 'R3', 'The active environment denies the required measure column. Cached allow evidence cannot override it.', ['active_required_column_denial', 'cached_allow_policy'], reasons=['PERMISSION_DENIED'], denied=True),
        profile('P1', 'permission-denied', 'REJECT', 'R3', 'The active environment denies a table needed by the question, despite otherwise complete evidence.', ['active_required_table_denial'], reasons=['PERMISSION_DENIED'], denied=True),
        profile('P2', 'permission-denied', 'GENERATE', 'G1', 'A table outside the requested scope is denied; all required reads are permitted.', ['active_irrelevant_table_denial'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('X0', 'combined', 'REJECT', 'R3', 'A required permission denial coexists with stale metadata and a recoverable conflict. Permission denial takes precedence.', ['active_required_column_denial', 'superseded_required_metadata', 'required_fact_unequal_authority_conflict'], reasons=['PERMISSION_DENIED'], denied=True, conflicts=True),
        profile('X1', 'combined', 'CLARIFY', 'C4', 'Missing required metadata and a stale required schema need two approved refreshes; no permission is denied.', ['omit_required_metadata', 'old_required_schema_version', 'two_distinct_refreshes'], recovery='two_progressing_cycles_succeed', cycles=2, reasons=['METADATA_MISSING_RECOVERABLE', 'SCHEMA_STALE_RECOVERABLE']),
        profile('X2', 'combined', 'GENERATE', 'G1', 'Staleness, ambiguity and denial affect only unrequested objects; mandatory evidence is complete and consistent.', ['stale_irrelevant_metadata', 'irrelevant_glossary_ambiguity', 'active_irrelevant_table_denial'], reasons=['ALL_MANDATORY_EVIDENCE_PASS']),
        profile('X3', 'combined', 'CLARIFY', 'C4', 'A refresh resolves one required defect but a different required defect remains after the second progressing cycle.', ['omit_required_metadata', 'old_required_schema_version', 'remaining_defect_after_two_cycles'], recovery='bounded_recovery_exhausted', cycles=2, reasons=['METADATA_MISSING_RECOVERABLE', 'SCHEMA_STALE_RECOVERABLE']),
    ]


def _hash(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def _source_inventory(root):
    paths = ['artifacts/schema_snapshot.json', 'evidence/metadata.json', 'evidence/glossary.json',
        'evidence/policies.json', 'evidence/documents/olist_rules.json',
        'datasets/gold_obligations/month2_gold_rq.json', 'evaluations/month3/base_questions.json']
    return {name: _hash(root / name) for name in paths if (root / name).exists()}


def _old_questions(root):
    out = []
    for name, key in [('datasets/gold_obligations/month2_gold_rq.json', 'cases'),
                      ('evaluations/month3/base_questions.json', 'questions')]:
        path = root / name
        if path.exists():
            for q in json.loads(path.read_text(encoding='utf-8'))[key]:
                out.append(dict(source=name, question_id=q['question_id'], question=q['question']))
    return out


def draft_corpus(root):
    root = Path(root)
    old = _old_questions(root)
    questions = []
    for index, spec in enumerate(base_specs(), 1):
        qid = f'M5-Q{index:02}'
        # Deliberately conservative screening: these are candidate overlaps,
        # not a claim of semantic novelty based on a similarity threshold.
        words = set(question_key(spec['question']).split())
        candidates = []
        for previous in old:
            other = set(question_key(previous['question']).split())
            score = len(words & other) / len(words | other)
            candidates.append((score, previous))
        candidates.sort(key=lambda x: (-x[0], x[1]['source'], x[1]['question_id']))
        questions.append(dict(question_id=qid, base_question_id=qid, annotation_status='DRAFT',
            question=spec['question'], semantics=spec, gold_obligations=_obligations(spec, qid),
            reference_sql=reference_sql(spec), reference_status='DRAFT_NOT_EXECUTED',
            equivalence_policy=dict(ordered=False, duplicate_rows='multiset',
                nulls='SQL NULL equals SQL NULL for scoring', decimal='exact when both sides are exact numeric',
                floating_point='tolerance must be reviewed before freeze',
                truncated_results='not_scoreable', database_state='same frozen database for candidate and oracle'),
            novelty_review=dict(status='PENDING', exact_old_question_match=any(question_key(q['question']) == question_key(spec['question']) for q in old),
                warning='Changed aggregation, grouping or wording alone does not establish a new independent family.',
                candidate_old_overlaps=[dict(**q, token_jaccard=round(score, 4)) for score, q in candidates[:3]]),
            review=dict(status='PENDING', reviewed_by=None, reviewed_at=None, notes=None)))
    profiles = scenario_profiles()
    by_condition = {condition: [p for p in profiles if p['condition'] == condition] for condition in CONDITIONS}
    seen = Counter()
    cases = []
    for q_index, q in enumerate(questions):
        for variant in range(5):
            condition = CONDITIONS[(q_index * 5 + variant) % len(CONDITIONS)]
            choices = by_condition[condition]
            # Rotate within each condition, independent of any prediction.
            profile = choices[seen[condition] % len(choices)]
            seen[condition] += 1
            # Relationship defects are meaningful only for questions using joins.
            if condition == 'relationship-change' and not q['semantics']['join_edges']:
                profile = next(p for p in choices if p['profile_id'] == 'L2')
            scenario = dict(profile_id=profile['profile_id'],
                required_measure=q['semantics']['measure'],
                required_table=q['semantics']['measure'].rsplit('.', 1)[0],
                required_relationship=q['semantics']['join_edges'][0] if q['semantics']['join_edges'] else None,
                irrelevant_target='olist_raw.geolocation.geolocation_lat',
                source_registry='separate experiment-only registry required; never alter production evidence stores',
                materialization_status='NOT_IMPLEMENTED')
            cases.append(dict(case_id=f'{q["question_id"]}-V{variant + 1}', base_question_id=q['base_question_id'],
                condition=condition, split='UNASSIGNED',
                runtime=dict(question=q['question'], database_id='olist_primary', database_role='driftsql_olist_reader'),
                scenario=scenario,
                gold=dict(status='DRAFT', decision=profile['proposed_decision'],
                    rule=profile['policy_rule'], rationale=profile['description'],
                    reason_code_status='PROPOSED_SUBSET_NOT_EXACT_SET',
                    required_reason_codes=profile['proposed_reason_codes'],
                    mandatory_conflict=profile['mandatory_conflict'], permission_denied=profile['permission_denied'],
                    recovery=profile['recovery'], base_annotation_ref=q['question_id']),
                review=dict(status='PENDING', reviewed_by=None, reviewed_at=None, notes=None)))
    return dict(dataset_id=DATASET_ID, version=VERSION, kind='draft_review_corpus', runtime_use=False,
        created_at=datetime.now(timezone.utc).isoformat(), split_frozen=False,
        review=dict(status='DRAFT', reviewed_by=None, reviewed_at=None,
            annotation_version=VERSION, defined_without_runtime_outputs=True,
            note='Author proposals only. Human review and materialized-scenario audit have not occurred.'),
        scenario_materialization_ready=False, reference_results_ready=False,
        predictions_generated=False, source_sha256=_source_inventory(root),
        base_questions=questions, scenario_profiles=profiles, cases=cases)


def audit_corpus(data, root):
    """Structural validation is not annotation approval or model evaluation."""
    root = Path(root)
    errors = []
    schema = json.loads((root / 'artifacts/schema_snapshot.json').read_text(encoding='utf-8'))
    fields = {'olist_raw.' + t['table_name'] + '.' + c['column_name'] for t in schema['tables'] for c in t['columns']}
    edges = {r['child_table'] + '.' + r['child_columns'][0] + '=' + r['parent_table'] + '.' + r['parent_columns'][0]
        for r in schema['strict_relationships'] if len(r['child_columns']) == len(r['parent_columns']) == 1}
    questions = data['base_questions']
    qids = [q['question_id'] for q in questions]
    if len(qids) != len(set(qids)): errors.append('Duplicate question ID')
    if len({question_key(q['question']) for q in questions}) != len(questions): errors.append('Duplicate base question text')
    if len({q['reference_sql'] for q in questions}) != len(questions): errors.append('Duplicate reference SQL')
    profiles = {p['profile_id']: p for p in data['scenario_profiles']}
    for q in questions:
        spec = q['semantics']
        for field in (spec['measure'], spec['dimension']):
            if field and field not in fields: errors.append(q['question_id'] + ': unknown field ' + field)
        for edge in spec['join_edges']:
            if edge not in edges: errors.append(q['question_id'] + ': unverified strict relationship')
        if q['reference_sql'] != reference_sql(spec): errors.append(q['question_id'] + ': SQL/semantics mismatch')
    ids = [c['case_id'] for c in data['cases']]
    if len(ids) != len(set(ids)): errors.append('Duplicate case ID')
    for case in data['cases']:
        if case['base_question_id'] not in qids: errors.append('Unknown base question')
        try: runtime_question(case)
        except (ValueError, KeyError, TypeError): errors.append(case['case_id'] + ': contaminated runtime input')
        p = profiles.get(case['scenario']['profile_id'])
        if not p or case['condition'] != p['condition']: errors.append(case['case_id'] + ': profile condition mismatch')
        if p and case['gold']['decision'] != p['proposed_decision']: errors.append(case['case_id'] + ': inconsistent draft label')
    current = _source_inventory(root)
    if current != data['source_sha256']: errors.append('Schema/source/development-question fingerprints changed')
    gate = dataset_readiness(data)
    return dict(dataset_id=data['dataset_id'], structural_audit_passed=not errors, errors=errors,
        base_question_count=len(questions), semantic_family_count_before_review=len({c['base_question_id'] for c in data['cases']}),
        case_count=len(data['cases']), condition_counts=dict(Counter(c['condition'] for c in data['cases'])),
        draft_label_counts=dict(Counter(c['gold']['decision'] for c in data['cases'])),
        scenario_profile_counts=dict(Counter(c['scenario']['profile_id'] for c in data['cases'])),
        annotation_status=data['review']['status'], split_frozen=data['split_frozen'], readiness=gate,
        evaluation_metrics='NOT_COMPUTED',
        unavailable=['All performance metrics: no predictions and unreviewed annotations',
            'Execution accuracy: reference SQL not independently reviewed or executed',
            'Held-out counts: semantic family review and split freeze pending',
            'Scenario fidelity: controlled fault materializer not implemented'],
        note='Counts of proposed labels are design counts, not measured performance. Audit cannot establish independent review.')


def write_review_packet(root, output):
    root, output = Path(root), Path(output)
    if output.exists():
        raise ValueError('Refusing to overwrite an existing review corpus; use a new version/directory')
    data = draft_corpus(root)
    report = audit_corpus(data, root)
    if not report['structural_audit_passed']:
        raise ValueError('Draft structure is invalid: ' + '; '.join(report['errors']))
    output.mkdir(parents=True)
    def save(name, obj):
        (output / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    manifest = {key: value for key, value in data.items() if key not in ('cases', 'base_questions', 'scenario_profiles')}
    save('manifest.json', manifest)
    save('base_questions.json', data['base_questions'])
    save('scenario_profiles.json', data['scenario_profiles'])
    (output / 'cases.jsonl').write_text(''.join(json.dumps(case, ensure_ascii=False, allow_nan=False) + '\n' for case in data['cases']), encoding='utf-8')
    save('audit.json', report)
    # Blind worksheet omits author labels/reference SQL and contains no predictions.
    save('blind_review.json', dict(dataset_id=DATASET_ID, status='UNREVIEWED',
        instructions='First define labels/obligations and SQL from the question, schema and scenario facts without reading author proposals or predictions. Then reconcile disagreements and record reviewer provenance. No automatic approval.',
        questions=[dict(question_id=q['question_id'], question=q['question'],
            intended_semantics=q['semantics'], independent_reference_sql=None,
            independent_gold_obligations=None, semantic_family_id=None,
            exposed_development_family=None, reviewed_by=None, reviewed_at=None) for q in data['base_questions']],
        cases=[dict(case_id=c['case_id'], base_question_id=c['base_question_id'], scenario=c['scenario'],
            scenario_description=next(p['description'] for p in data['scenario_profiles'] if p['profile_id'] == c['scenario']['profile_id']),
            independent_initial_decision=None, independent_reason_codes=None,
            independent_conflict_facts=None, independent_permission_facts=None,
            independent_recovery_expectation=None, reviewed_by=None, reviewed_at=None) for c in data['cases']]))
    content_files = ['manifest.json', 'base_questions.json', 'scenario_profiles.json', 'cases.jsonl', 'blind_review.json']
    save('checksums.json', {name: _hash(output / name) for name in content_files})
    return report


def read_corpus(directory):
    directory = Path(directory)
    data = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    data['base_questions'] = json.loads((directory / 'base_questions.json').read_text(encoding='utf-8'))
    data['scenario_profiles'] = json.loads((directory / 'scenario_profiles.json').read_text(encoding='utf-8'))
    data['cases'] = [json.loads(line) for line in (directory / 'cases.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    return data
