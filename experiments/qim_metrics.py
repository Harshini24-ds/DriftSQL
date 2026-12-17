"""Offline Gold R(q) scoring. Gold obligations never enter runtime prediction.

Run from the repository root: python -m experiments.qim_metrics
This scores the existing development questions, not held-out EEVA decisions.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from src.query_intelligence.models import AccessContext, QueryRequest
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.qim import build_query_intent


def canonical_obligation_key(database_id: str, obligation: dict) -> tuple[str, ...]:
    """Match the four canonical fields required by Production Blueprint 59.2.

    No inferred aliases, reversed relationship edges or constraint synonyms
    are accepted. The stored annotations already use canonical schema IDs.
    """
    target = obligation.get("canonical_target_id", obligation.get("target"))
    fields = (database_id, obligation.get("evidence_type"), target,
              obligation.get("constraint_type"))
    if any(not isinstance(value, str) or not value.strip() for value in fields):
        raise ValueError("An obligation needs four nonempty canonical key fields.")
    return tuple(value.strip() for value in fields)


def _index(database_id: str, obligations: list[dict]) -> dict:
    indexed = {}
    for obligation in obligations:
        if not isinstance(obligation.get("mandatory"), bool):
            raise ValueError("Obligation mandatory must be a boolean.")
        key = canonical_obligation_key(database_id, obligation)
        if key in indexed:
            raise ValueError(f"Duplicate canonical obligation: {key!r}")
        indexed[key] = obligation
    return indexed


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def score_obligations(database_id: str, gold: list[dict], predicted: list[dict]) -> dict:
    gold_index = _index(database_id, gold)
    predicted_index = _index(database_id, predicted)
    gold_keys, predicted_keys = set(gold_index), set(predicted_index)
    gold_mandatory = {key for key, item in gold_index.items() if item["mandatory"]}
    predicted_mandatory = {key for key, item in predicted_index.items() if item["mandatory"]}
    missing = gold_keys - predicted_keys
    extra = predicted_keys - gold_keys
    wrong_mandatory = {key for key in gold_keys & predicted_keys
                       if gold_index[key]["mandatory"] != predicted_index[key]["mandatory"]}
    tp, fp, fn = len(gold_keys & predicted_keys), len(extra), len(missing)
    return {
        "true_positive": tp, "false_positive": fp, "false_negative": fn,
        "gold_count": len(gold_keys), "predicted_count": len(predicted_keys),
        "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "gold_mandatory_count": len(gold_mandatory),
        "matched_mandatory_count": len(gold_mandatory & predicted_mandatory),
        "mandatory_obligation_recall": _ratio(
            len(gold_mandatory & predicted_mandatory), len(gold_mandatory)),
        "exact_match": not (missing or extra or wrong_mandatory),
        "missing_keys": sorted(missing), "extra_keys": sorted(extra),
        "mandatory_flag_mismatch_keys": sorted(wrong_mandatory),
    }


def predict_question(question_id: str, question: str, database_id: str) -> dict:
    """Runtime boundary accepts question/context only; no gold obligations."""
    access = AccessContext(principal_id="offline-qim-evaluation",
                           database_role="driftsql_olist_reader")
    request = QueryRequest(request_id=f"qim-eval-{question_id}",
                           database_id=database_id, question=question, access_context=access)
    intent = build_query_intent(request)
    analysis = analyze_query_intent(intent, access_context=access)
    return {
        "precheck": analysis.precheck.decision.value,
        "intent": intent.model_dump(mode="json"),
        "predicted_obligations": [item.model_dump(mode="json")
                                  for item in analysis.required_evidence_obligations],
    }


def evaluate_dataset(dataset: dict) -> tuple[list[dict], dict]:
    if dataset.get("runtime_use") is not False or dataset.get("annotation_status") != "APPROVED":
        raise ValueError("Gold annotations must be APPROVED and runtime_use=false.")
    database_id = dataset["database_id"]
    cases = dataset["cases"]
    if not cases or len({case["question_id"] for case in cases}) != len(cases):
        raise ValueError("Gold cases must be nonempty and have unique question IDs.")
    # Validate every annotation before producing any predictions or files.
    for case in cases:
        if not case["question"].strip():
            raise ValueError("Every case needs a nonempty question.")
        _index(database_id, case["gold_obligations"])

    rows = []
    for case in cases:
        prediction = predict_question(case["question_id"], case["question"], database_id)
        score = score_obligations(database_id, case["gold_obligations"],
                                  prediction["predicted_obligations"])
        rows.append({"question_id": case["question_id"], "question": case["question"],
                     "database_id": database_id, **prediction, **score})
    totals = {key: sum(row[key] for row in rows) for key in (
        "true_positive", "false_positive", "false_negative", "gold_count",
        "predicted_count", "gold_mandatory_count", "matched_mandatory_count")}
    tp, fp, fn = (totals[key] for key in ("true_positive", "false_positive", "false_negative"))
    summary = {
        "dataset_id": dataset["dataset_id"], "annotation_version": dataset["annotation_version"],
        "annotation_status": dataset["annotation_status"], "database_id": database_id,
        "scope": "existing development questions; not held-out or EEVA decision metrics",
        "canonical_matching": ["database_id", "evidence_type", "canonical_target_id", "constraint_type"],
        "question_count": len(rows), **totals,
        "obligation_precision_micro": _ratio(tp, tp + fp),
        "obligation_recall_micro": _ratio(tp, tp + fn),
        "obligation_f1_micro": _ratio(2 * tp, 2 * tp + fp + fn),
        "mandatory_obligation_recall": _ratio(totals["matched_mandatory_count"],
                                               totals["gold_mandatory_count"]),
        "exact_match_count": sum(row["exact_match"] for row in rows),
        "unresolved_question_count": sum(bool(row["intent"]["unresolved_terms"]) for row in rows),
        "precheck_reject_count": sum(row["precheck"] == "REJECT" for row in rows),
        "limitations": ["Annotation approval is read from the existing dataset; independent reviewer identity is not established.",
                        "Canonical obligation agreement does not measure complete intent, filter values, SQL correctness or EEVA decisions.",
                        "Expected source types and explanatory reasons are retained in predictions but are not scored.",
                        "Undefined ratios are stored as null."],
    }
    return rows, summary


def save_report(rows: list[dict], summary: dict, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (output / "per_question.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    fields = list(rows[0])
    with (output / "results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, tuple))
                             else value for key, value in row.items()})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("datasets/gold_obligations/month2_gold_rq.json"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    timestamp = datetime.now(timezone.utc)
    output = args.output or Path("experiments/results") / f"qim-{timestamp.strftime('%Y%m%dT%H%M%S%fZ')}"
    if output.exists():
        parser.error(f"Output already exists; choose a new directory: {output}")
    payload = args.dataset.read_bytes()
    rows, summary = evaluate_dataset(json.loads(payload))
    summary.update({"generated_at_utc": timestamp.isoformat(), "dataset_path": str(args.dataset),
                    "dataset_sha256": hashlib.sha256(payload).hexdigest()})
    # Fingerprint runtime source and current catalog inputs for this run.
    inputs = [*Path("src").rglob("*.py"), Path("artifacts/schema_snapshot.json"),
              *Path("evidence").rglob("*.json"), *Path("evidence").rglob("*.md")]
    summary["input_sha256"] = {path.as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                               for path in sorted(inputs) if path.is_file()}
    summary["runner_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    save_report(rows, summary, output)
    print(f"Questions: {summary['question_count']} (existing development set)")
    print(f"Exact obligation matches: {summary['exact_match_count']}/{summary['question_count']}")
    for key in ("obligation_precision_micro", "obligation_recall_micro", "obligation_f1_micro",
                "mandatory_obligation_recall"):
        value = summary[key]
        print(f"{key}: {value:.6f}" if value is not None else f"{key}: unavailable (zero denominator)")
    print(f"Saved: {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
