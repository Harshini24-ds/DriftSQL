"""Inspect scoring readiness or score a recorded, approved/frozen dataset run."""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.month5_reporting import score_run, status_report, write_report
from experiments.month5_review import read_corpus


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'score'))
    parser.add_argument('--dataset', type=Path, default=ROOT / 'datasets/month5/olist_challenge_draft_v1')
    parser.add_argument('--run-index', type=Path)
    parser.add_argument('--split', choices=('train', 'development', 'held_out'))
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.action == 'score' and (not args.run_index or not args.split):
        parser.error('score requires --run-index and an explicit --split')
    output = args.output or ROOT / 'experiments/results/month5_metrics' / uuid4().hex
    try:
        data = read_corpus(args.dataset)
        if args.action == 'status':
            report = status_report(data)
        else:
            index = json.loads(args.run_index.read_text(encoding='utf-8'))
            report = score_run(data, index, split=args.split)
        write_report(report, output)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print('Scoring stopped: ' + str(error))
        return 1
    print('MONTH 5 OFFLINE METRIC REPORT')
    print('No pipeline/model/database calls; existing artifacts only.')
    print(json.dumps({k:v for k,v in report.items() if k != 'per_case'}, indent=2))
    print('Report: ' + str(output))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
