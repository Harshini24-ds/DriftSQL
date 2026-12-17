"""Prepare/audit offline annotation drafts. No model or database calls."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.month5_review import audit_corpus, read_corpus, write_review_packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'audit'))
    parser.add_argument('--directory', type=Path,
        default=ROOT / 'datasets/month5/olist_challenge_draft_v1')
    args = parser.parse_args()
    try:
        if args.action == 'prepare':
            report = write_review_packet(ROOT, args.directory)
        else:
            report = audit_corpus(read_corpus(args.directory), ROOT)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print('Review tooling stopped: ' + str(error))
        return 1
    print('MONTH 5 OFFLINE ANNOTATION REVIEW')
    print('No QIM, EEVA predictions, SQL model calls or database execution.')
    print(json.dumps(report, indent=2))
    print('Directory: ' + str(args.directory))
    return 0 if report['structural_audit_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
