"""Readable Month 3 demonstration using controlled, offline evidence scenarios.

Run from any directory with the project virtual environment:
    python scripts/month3_demo.py
    python scripts/month3_demo.py --interactive
    python scripts/month3_demo.py --question "How many orders are recorded?"

Uses real QIM, retrieval, EEVA, conflict detection and recovery controller.
Catalog/permission checks are simulated; no PostgreSQL or generated SQL runs.
The fixed evidence date makes the demonstration reproducible.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from datetime import date, datetime, timezone


from src.clarification.controller import (
    RecoveryUpdate,
    advance_clarification,
    start_clarification,
)
from src.clarification.planner import RecoveryActionType
from src.contracts.evidence import EvidenceType
from src.eeva.decision import Decision
from src.eeva.reason_codes import ReasonCode
from src.eeva.validation import SourceReference, ValidationContext
from src.evidence.documents import build_document_evidence
from src.evidence.glossary import build_glossary_evidence
from src.evidence.metadata import build_metadata_evidence
from src.evidence.permissions import build_verified_permission_evidence
from src.evidence.schema import (
    build_schema_evidence,
    load_schema_snapshot,
)
from src.evidence.value_facts import build_value_evidence
from src.query_intelligence.alias_expansion import expand_alias_obligations
from src.query_intelligence.models import AccessContext, QueryRequest
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.precheck import PrecheckDecision
from src.query_intelligence.qim import build_query_intent
from src.query_intelligence.hybrid import interpret_query
from src.query_intelligence.ollama import OllamaInterpreter
from src.retrieval import engine
from src.retrieval.direct import DirectRetrievalResult, RetrievalMatch
from src.retrieval.snapshot import (
    build_evidence_snapshot,
    build_validation_snapshot,
)


AS_OF = datetime(2026, 11, 7, tzinfo=timezone.utc)
ROLE = "driftsql_olist_reader"
POLICY = "month3-flow-v1"

SOURCE_TYPES = {
    EvidenceType.SCHEMA: "current_schema_snapshot",
    EvidenceType.METADATA: "approved_metadata_catalog",
    EvidenceType.GLOSSARY: "approved_business_glossary",
    EvidenceType.DOCUMENT: "approved_documentation",
    EvidenceType.RELATIONSHIP: "approved_relationship_evidence",
    EvidenceType.VALUE: "approved_value_profile",
    EvidenceType.PERMISSION: "active_postgresql_role",
}

# Only source operations supported by this offline fixture are available.
AVAILABLE_ACTIONS = frozenset({
    "refresh_schema_snapshot",
    "retrieve_approved_metadata",
    "retrieve_approved_glossary",
    "retrieve_approved_documentation",
    "refresh_relationship_evidence",
    "retrieve_approved_value_profile",
    "refresh_active_role_policy",
})

DEMO_QUESTIONS = (
    "How many customer records are in the dataset?",
    "How many geolocation records are stored?",
    "How many order line items are recorded?",
    "How many payment records are in the dataset?",
    "How many review records exist?",
    "How many orders are recorded?",
    "How many product-category translation entries exist?",
    "How many products are in the catalog?",
    "How many sellers are recorded?",
    "How many orders have delivered status?",
    "How many customers are in each state?",
    "How many sellers are in each state?",
    "How many payments use each payment type?",
    "How many reviews have each review score?",
    "What is the average order-item price?",
    "What is the total freight value on order items?",
    "How many orders are there for each customer?",
    "How many order items are supplied by each seller?",
    "How many products have a category translation?",
    "How many reviews are associated with each order?",
)


class CatalogAdapter:
    """Controlled substitute for active database catalog and role checks."""

    database_id = "olist_primary"
    database_role = ROLE
    schema = "olist_raw"

    def __init__(self, denied_targets=()):
        self.catalog = load_schema_snapshot()
        self.denied_targets = frozenset(denied_targets)
        self.retrieval_calls = 0
        self.schema_calls = 0
        self.permission_calls = 0

    def get_schema_snapshot(self):
        self.schema_calls += 1
        return self.catalog

    def can_select(self, table, column=None):
        self.permission_calls += 1

        if table in self.denied_targets:
            return False

        if (
            column is not None
            and f"{table}.{column}" in self.denied_targets
        ):
            return False

        prefix = f"{self.schema}."

        if not table.startswith(prefix):
            return False

        for entry in self.catalog["tables"]:
            if entry["table_name"] == table.removeprefix(prefix):
                return column is None or any(
                    candidate["column_name"] == column
                    for candidate in entry["columns"]
                )

        return False


def current_repository():
    """Independent current approved records for the fixture."""
    return (
        *build_schema_evidence(),
        *build_metadata_evidence(),
        *build_glossary_evidence(as_of=AS_OF.date()),
        *build_document_evidence(as_of=AS_OF.date()),
        *build_value_evidence(),
    )


def make_analysis(question, repository, *, model=None, trace_dir=None):
    request = QueryRequest(
        request_id="month3-flow-request",
        database_id="olist_primary",
        access_context=AccessContext(
            principal_id="flow-user",
            database_role=ROLE,
        ),
        question=question,
        submitted_at=AS_OF,
    )
    if model is not None:
        interpreted = interpret_query(request, model=model)
        intent = interpreted.intent
        print('QIM interpretation: ' + json.dumps({
            'method': interpreted.method, 'model_called': interpreted.model_called,
            'model': interpreted.model, 'model_digest': interpreted.model_digest,
            'elapsed_ms': round(interpreted.elapsed_ms, 2), 'error_code': interpreted.error_code,
        }))
        if trace_dir is not None:
            trace_dir.mkdir(parents=True, exist_ok=True)
            (trace_dir / f'qim-{uuid4()}.json').write_text(
                interpreted.model_dump_json(indent=2), encoding='utf-8')
    else:
        intent = build_query_intent(request)
    analysis = analyze_query_intent(
        intent,
        access_context=request.access_context,
    )

    if analysis.precheck.decision == PrecheckDecision.REJECT:
        return analysis
    return expand_alias_obligations(analysis, repository)


def build_context(analysis, adapter, repository):
    permissions = {}
    permission_requirements = []

    for requirement in analysis.required_evidence_obligations:
        if requirement.evidence_type != EvidenceType.PERMISSION:
            continue

        parts = requirement.target.split(".")

        allowed = adapter.can_select(
            ".".join(parts[:2]),
            parts[2] if len(parts) == 3 else None,
        )

        permissions[requirement.target] = allowed

        if allowed:
            permission_requirements.append(requirement)

    permission_items = build_verified_permission_evidence(
        tuple(permission_requirements),
        database_id=adapter.database_id,
        database_role=ROLE,
    )

    schema_hash = adapter.catalog["schema_hash"]

    references = tuple(
        SourceReference(
            source=item.source,
            provenance_id=item.provenance_id,
            evidence_type=item.type,
            key=item.key,
            source_type=SOURCE_TYPES[item.type],
            current_version=item.source_version,
            current_content_hash=item.content_hash,
            scope=item.scope,
            access_label=item.access_label,
            authority_level=item.authority_level,
            effective_from=item.effective_from,
            effective_to=item.effective_to,
            schema_hash=(
                None
                if item.type in {
                    EvidenceType.DOCUMENT,
                    EvidenceType.PERMISSION,
                }
                else schema_hash
            ),
        )
        for item in (*repository, *permission_items)
    )

    return ValidationContext(
        request_id=analysis.intent.request_id,
        database_id=adapter.database_id,
        database_role=ROLE,
        schema_hash=schema_hash,
        freshness_policy_version=POLICY,
        evaluated_at=AS_OF,
        sources=references,
        permission_decisions=permissions,
        allowed_access_labels=frozenset({"internal"}),
        available_recovery_actions=AVAILABLE_ACTIONS,
    )


def retrieve_snapshot(analysis, adapter, repository):
    context = build_context(analysis, adapter, repository)

    if any(
        allowed is False
        for allowed in context.permission_decisions.values()
    ):
        # Supply denial facts to EEVA without retrieving protected evidence.
        retrieval = DirectRetrievalResult(
            database_id=adapter.database_id,
            matches=tuple(
                RetrievalMatch(
                    requirement_id=requirement.requirement_id,
                    evidence_item_ids=(),
                )
                for requirement
                in analysis.required_evidence_obligations
            ),
            missing_requirement_ids=tuple(
                requirement.requirement_id
                for requirement
                in analysis.required_evidence_obligations
            ),
            complete=False,
            evidence_items=(),
            partial_evidence_items=(),
        )

    else:
        adapter.retrieval_calls += 1

        retrieval = engine.retrieve_for_analysis(
            analysis,
            adapter=adapter,
            as_of=AS_OF.date(),
        )

    snapshot = build_validation_snapshot(
        analysis,
        retrieval,
        freshness_policy_version=POLICY,
    )

    return retrieval, snapshot, context


def start_flow(question, repository, adapter=None):
    if adapter is None:
        adapter = CatalogAdapter()

    analysis = make_analysis(question, repository)

    retrieval, snapshot, context = retrieve_snapshot(
        analysis,
        adapter,
        repository,
    )

    session = start_clarification(
        analysis,
        snapshot,
        context,
        timeout_seconds=3.0,
    )

    return session, retrieval, adapter


def refresh_pending_source(session, adapter, repository):
    """Test-side executor followed by real retrieval and normalization."""
    assert session.pending_plan is not None

    action = session.pending_plan.actions[0]

    assert not action.intent_only
    assert action.type not in {
        RecoveryActionType.PROBE_VALUES,
        RecoveryActionType.CLARIFY_BUSINESS_TERM,
    }

    _, snapshot, context = retrieve_snapshot(
        session.analysis,
        adapter,
        repository,
    )

    return advance_clarification(
        session,
        RecoveryUpdate(
            snapshot=snapshot,
            context=context,
            attempted_action_ids=(action.action_id,),
        ),
    )


def show_session(session, label):
    result = session.result
    print(f"\n{label}")
    print(f"Decision: {result.decision.value}")
    print(f"Mandatory coverage: {result.coverage.mandatory_coverage:.0%}")
    requirements = {
        item.requirement_id: item
        for item in session.analysis.required_evidence_obligations
    }
    print("Required evidence and states:")
    for state in result.evidence_states:
        item = requirements[state.requirement_id]
        print(f"  {item.evidence_type.value:12} {item.target}: {state.state.value}")
    print("Reason codes: " + ", ".join(code.value for code in result.reason_codes))
    print(f"Completed recovery cycles: {session.completed_cycles}/2")
    for finding in session.conflict_report.findings:
        print(f"Conflict: {finding.target} / {finding.predicate}")
        print("  Conflicting evidence: " + ", ".join(finding.evidence_item_ids))
    if session.pending_plan:
        print("Planned recovery actions:")
        for action in session.pending_plan.actions:
            print(f"  {action.type.value} -> {action.target}")
        if session.pending_plan.needs_user_input:
            print("  User intent clarification is required.")
    print(f"Validated bundle: {result.validated_evidence_bundle_id or 'none'}")


def run_case(question, scenario, repository, *, model=None, trace_dir=None):
    print("\n" + "=" * 76)
    print(f"Scenario: {scenario}")
    print(f"Input question: {question}")
    analysis = make_analysis(question, repository, model=model, trace_dir=trace_dir)
    print(f"Parsed operation: {analysis.intent.operation}")
    print(f"QIM precheck: {analysis.precheck.decision.value}")
    if analysis.precheck.decision == PrecheckDecision.REJECT:
        print("Decision: REJECT (at QIM_PRECHECK)")
        print(f"Reason code: {analysis.precheck.reason_code}")
        return
    print("Parsed intent: " + json.dumps(analysis.intent.model_dump(mode="json")))
    if not analysis.required_evidence_obligations:
        print('Decision: CLARIFY (at QIM_INTERPRETATION)')
        print('Reason code: UNRESOLVED_INTENT')
        print('Final decision: CLARIFY')
        return
    denied = {
        item.target for item in analysis.required_evidence_obligations
        if item.evidence_type == EvidenceType.PERMISSION
    } if scenario == "denied" else ()
    adapter = CatalogAdapter(denied_targets=denied)
    retrieval, snapshot, context = retrieve_snapshot(analysis, adapter, repository)
    if scenario in {"missing", "exhausted"}:
        removed = tuple(
            item for item in snapshot.evidence_items
            if item.type == EvidenceType.METADATA
        )
        if not removed:
            raise ValueError("Use an input requiring metadata, e.g. average order-item price.")
        removed_ids = {item.evidence_id for item in removed}
        snapshot = snapshot.model_copy(update={
            "snapshot_id": str(uuid4()),
            "evidence_items": tuple(
                item for item in snapshot.evidence_items
                if item.evidence_id not in removed_ids
            ),
            "retrieval_metadata": {},
        })
        print("Controlled fault: metadata omitted from the retrieved snapshot.")
    elif scenario == "conflict":
        original = next((
            item for item in snapshot.evidence_items
            if item.type == EvidenceType.METADATA and "unit" in item.value
        ), None)
        if original is None:
            raise ValueError("Use an input requiring units, e.g. average order-item price.")
        original_reference = next(
            ref for ref in context.sources
            if ref.source == original.source and ref.key == original.key
            and ref.provenance_id == original.provenance_id
        )
        demo_items = []
        demo_references = []
        for unit in ("BRL", "USD"):
            value = {**original.value, "unit": unit}
            digest = hashlib.sha256(json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ).encode()).hexdigest()
            source = f"controlled-demo-unit-{unit}"
            demo_items.append(original.model_copy(update={
                "evidence_id": f"DEMO-{unit}-" + original.evidence_id,
                "source": source,
                "provenance_id": source,
                "value": value,
                "content_hash": digest,
            }))
            demo_references.append(original_reference.model_copy(update={
                "source": source,
                "provenance_id": source,
                "current_content_hash": digest,
            }))
        snapshot = snapshot.model_copy(update={
            "snapshot_id": str(uuid4()),
            "evidence_items": (*(
                item for item in snapshot.evidence_items
                if item.evidence_id != original.evidence_id
            ), *demo_items),
        })
        context = context.model_copy(update={
            "sources": (*(
                ref for ref in context.sources if ref != original_reference
            ), *demo_references),
        })
        print(f"Controlled conflict: {original.key} unit BRL vs USD.")
        print("Both claims are synthetic demo fixtures, not verified currency facts.")
    print(f"Retrieved evidence items supplied to EEVA: {len(snapshot.evidence_items)}")
    session = start_clarification(analysis, snapshot, context, timeout_seconds=3.0)
    show_session(session, "Initial EEVA evaluation")
    if scenario == "exhausted":
        while session.pending_plan and session.pending_plan.actions:
            action = session.pending_plan.actions[0]
            print(f"\nSimulated failed recovery: {action.type.value}; evidence stays unchanged.")
            session = advance_clarification(session, RecoveryUpdate(
                snapshot=snapshot, context=context,
                attempted_action_ids=(action.action_id,),
            ))
            show_session(session, "EEVA after unchanged evidence")
    elif scenario in {"missing", "conflict"} and session.pending_plan:
        if scenario == "conflict":
            print("\nRecovery: discard the synthetic fixture and retrieve the unchanged approved repository.")
            print("This demonstrates evidence revalidation; no currency is inferred or approved.")
        else:
            print("\nRecovery: retrieve the original approved repository again, then re-run EEVA.")
        session = refresh_pending_source(session, adapter, repository)
        show_session(session, "EEVA after approved evidence refresh")
    print("Final decision: " + session.decision.value)


def main():
    global AS_OF
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", help="Question to inspect with current evidence.")
    parser.add_argument("--interactive", action="store_true", help="Enter questions repeatedly.")
    parser.add_argument('--hybrid', action='store_true', default=True, help='Use local model assistance for unresolved QIM input (default).')
    parser.add_argument('--deterministic', action='store_false', dest='hybrid', help='Run the bounded parser without model assistance.')
    parser.add_argument('--model', help='Override the pinned local model for development.')
    parser.add_argument('--model-digest', help='Expected digest when overriding --model.')
    parser.add_argument('--trace-dir', type=Path, help='Save model/prompt/schema interpretation traces locally.')
    parser.add_argument('--reference-date', type=date.fromisoformat,
                        help='Explicit UTC calendar/evidence reference date (YYYY-MM-DD); default saved demo date.')
    parser.add_argument("--all-questions", action="store_true", help="Show all 20 base questions.")
    parser.add_argument("--scenario", choices=("all", "current", "missing", "conflict", "denied", "exhausted"), default="all")
    args = parser.parse_args()
    if args.reference_date:
        AS_OF = datetime.combine(args.reference_date, datetime.min.time(), tzinfo=timezone.utc)
    model = OllamaInterpreter.from_config() if args.hybrid else None
    if args.hybrid and args.model:
        model = OllamaInterpreter(model=args.model, expected_digest=args.model_digest)
    if args.hybrid and args.trace_dir is None:
        args.trace_dir = ROOT / 'experiments/results/qim_hybrid'
    os.chdir(ROOT)
    print("MONTH 3 EEVA DEMO")
    if args.hybrid:
        print(f'QIM mode: HYBRID; live local Ollama inference with {model.model} when needed.')
        print('Interpretation traces: ' + str(args.trace_dir))
    print("Mode: OFFLINE controlled scenarios; catalog and permissions are simulated.")
    print("Real QIM, retrieval, evidence validation, conflict detection and recovery run.")
    print("Evidence date: " + AS_OF.date().isoformat())
    print("GENERATE means evidence is approved for Month 4 SQL generation.")
    print("This demo does not generate SQL or return database query results.")
    repository = current_repository()
    try:
        if args.interactive:
            while True:
                question = input("\nEnter a question (or 'exit'): ").strip()
                if question.casefold() in {"exit", "quit"}:
                    break
                if question:
                    run_case(question, "current", repository, model=model, trace_dir=args.trace_dir)
        elif args.all_questions:
            for question in DEMO_QUESTIONS:
                run_case(question, "current", repository, model=model, trace_dir=args.trace_dir)
        elif args.question:
            scenario = "current" if args.scenario == "all" else args.scenario
            run_case(args.question, scenario, repository, model=model, trace_dir=args.trace_dir)
        else:
            scenarios = ("current", "missing", "conflict", "denied", "exhausted") if args.scenario == "all" else (args.scenario,)
            for scenario in scenarios:
                run_case("What is the average order-item price?", scenario, repository, model=model, trace_dir=args.trace_dir)
            if args.scenario == "all":
                run_case("Delete orders", "current", repository, model=model, trace_dir=args.trace_dir)
    except (ValueError, KeyboardInterrupt, EOFError) as error:
        print(f"\nDemo stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


