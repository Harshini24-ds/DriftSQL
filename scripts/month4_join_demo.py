"""Controlled Month 3 -> Month 4 contract/join demonstration. No SQL execution."""
import argparse
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import month3_demo as flow
from src.contracts.evidence import EvidenceType
from src.contracts.generation import make_baseline_bundle, prepare_initial_snapshot, require_validated_bundle
from src.eeva.decision import Decision
from src.join_reasoning import plan_joins
from src.query_intelligence.precheck import PrecheckDecision
from src.query_intelligence.join_requirements import expand_join_requirements


def show_plan(label, plan):
    print(f'{label}: {plan.status.value}')
    print('  Tables: ' + ', '.join(plan.tables))
    print('  ' + plan.explanation)


def run_case(question, scenario):
    print('\nScenario: ' + scenario)
    if scenario == 'unsupported':
        question = 'Delete orders'
    print('Question: ' + question)
    repository = flow.current_repository()
    analysis = flow.make_analysis(question, repository)
    print('QIM precheck: ' + analysis.precheck.decision.value)
    if analysis.precheck.decision == PrecheckDecision.REJECT:
        print('Stopped at QIM_PRECHECK. Join planner, SQL generator and executor not called.')
        return
    adapter = flow.CatalogAdapter(denied_targets=('olist_raw.orders',) if scenario == 'denied' else ())
    analysis = expand_join_requirements(analysis, adapter.get_schema_snapshot())
    _, snapshot, context = flow.retrieve_snapshot(analysis, adapter, repository)
    if scenario == 'missing':
        snapshot = snapshot.model_copy(update={'snapshot_id': 'M4-MISSING-' + str(uuid4()),
            'evidence_items': tuple(x for x in snapshot.evidence_items if x.type != EvidenceType.RELATIONSHIP)})
    # Fixture catalog/permissions already enforce the controlled environment's
    # access boundary. A real deployment supplies its own trusted policy check.
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True,
                                         access_policy_version='controlled-demo-environment-v1')
    initial = prepared.evidence_snapshot()
    baseline = make_baseline_bundle(analysis, prepared)
    session = flow.start_clarification(analysis, initial, context, timeout_seconds=3.0)
    print('Common initial snapshot: ' + prepared.snapshot_id)
    print('EEVA: ' + session.decision.value)
    print('Reason codes: ' + ', '.join(session.result.reason_codes))
    show_plan('B5 baseline join planning (no EEVA approval implied)', plan_joins(analysis.intent, baseline))
    if session.decision == Decision.GENERATE:
        validated = require_validated_bundle(session.analysis, session.result)
        show_plan('B6 production join planning', plan_joins(session.analysis.intent, validated))
    else:
        print('B6 production stopped before join planning; no approved generation bundle.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=('clean', 'missing', 'denied', 'unsupported', 'all'), default='all')
    parser.add_argument('--question', default='How many orders are there for each customer?')
    args = parser.parse_args()
    print('MONTH 4 JOIN FOUNDATION DEMO')
    print('Controlled offline catalog and permissions; actual QIM, retrieval, EEVA and join planning.')
    print('No LLM call, generated SQL, database execution or evaluation score in this demo.')
    scenarios = ('clean', 'missing', 'denied', 'unsupported') if args.scenario == 'all' else (args.scenario,)
    for scenario in scenarios:
        run_case(args.question, scenario)


if __name__ == '__main__':
    main()
