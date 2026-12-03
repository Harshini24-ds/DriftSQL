"""Check offline scoring mathematics and the runtime/gold boundary."""

import builtins
import copy
import io
import json
from pathlib import Path

import pytest

from experiments.qim_metrics import (
    canonical_obligation_key, evaluate_dataset, predict_question, save_report,
    score_obligations,
)


def obligation(target, *, mandatory=True, constraint="entity_exists"):
    return {"evidence_type": "SCHEMA", "canonical_target_id": target,
            "constraint_type": constraint, "mandatory": mandatory}


def test_counts_penalize_extra_and_missing_requirements():
    score = score_obligations("olist_primary", [obligation("a"), obligation("b")],
                              [obligation("a"), obligation("c"), obligation("d")])
    assert (score["true_positive"], score["false_positive"], score["false_negative"]) == (1, 2, 1)
    assert score["precision"] == pytest.approx(1 / 3)
    assert score["recall"] == .5
    assert score["f1"] == .4
    assert score["mandatory_obligation_recall"] == .5
    assert not score["exact_match"]


def test_downgrading_mandatory_requirement_is_not_an_exact_match():
    score = score_obligations("olist_primary", [obligation("a")], [obligation("a", mandatory=False)])
    assert score["recall"] == 1
    assert score["mandatory_obligation_recall"] == 0
    assert score["mandatory_flag_mismatch_keys"]
    assert not score["exact_match"]


def test_key_keeps_database_and_constraint_distinct():
    item = obligation("olist_raw.orders")
    predicted = {"evidence_type": "SCHEMA", "target": "olist_raw.orders",
                 "constraint_type": "entity_exists", "mandatory": True}
    assert canonical_obligation_key("olist_primary", item) == canonical_obligation_key("olist_primary", predicted)
    assert canonical_obligation_key("another_db", item) != canonical_obligation_key("olist_primary", item)
    score = score_obligations("olist_primary", [item], [obligation("olist_raw.orders", constraint="field_exists")])
    assert (score["true_positive"], score["false_positive"], score["false_negative"]) == (0, 1, 1)


def test_empty_denominators_are_unavailable():
    score = score_obligations("olist_primary", [], [])
    assert score["precision"] is None
    assert score["recall"] is None
    assert score["f1"] is None
    assert score["mandatory_obligation_recall"] is None


@pytest.mark.parametrize("field", ["gold", "predicted"])
def test_duplicate_keys_do_not_inflate_counts(field):
    item = obligation("a")
    args = {"gold": [item], "predicted": [item]}
    args[field].append(item)
    with pytest.raises(ValueError, match="Duplicate canonical"):
        score_obligations("olist_primary", **args)


def test_prediction_cannot_read_offline_annotations(monkeypatch):
    def guard(original):
        def checked(file, *args, **kwargs):
            if isinstance(file, (str, Path)) and "gold_obligations" in str(file).replace("\\", "/"):
                raise AssertionError("Runtime attempted to read gold annotations")
            return original(file, *args, **kwargs)
        return checked
    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    monkeypatch.setattr(io, "open", guard(io.open))
    result = predict_question("boundary", "How many orders are recorded?", "olist_primary")
    assert result["precheck"] == "ACCEPT"
    assert result["predicted_obligations"]


@pytest.mark.parametrize("change", ["runtime", "approval", "duplicate_id"])
def test_invalid_gold_metadata_is_rejected(change):
    dataset = json.loads(Path("datasets/gold_obligations/month2_gold_rq.json").read_text(encoding="utf-8"))
    if change == "runtime":
        dataset["runtime_use"] = True
    elif change == "approval":
        dataset["annotation_status"] = "DRAFT"
    else:
        dataset["cases"].append(copy.deepcopy(dataset["cases"][0]))
    with pytest.raises(ValueError):
        evaluate_dataset(dataset)


def test_changing_gold_only_changes_scoring_not_runtime_output():
    dataset = json.loads(Path("datasets/gold_obligations/month2_gold_rq.json").read_text(encoding="utf-8"))
    dataset["cases"] = dataset["cases"][:1]
    rows, summary = evaluate_dataset(dataset)
    altered = copy.deepcopy(dataset)
    altered["cases"][0]["gold_obligations"][0]["canonical_target_id"] = "deliberately_wrong_target"
    changed_rows, changed_summary = evaluate_dataset(altered)
    assert rows[0]["predicted_obligations"] == changed_rows[0]["predicted_obligations"]
    assert summary["true_positive"] > changed_summary["true_positive"]
    assert summary["false_negative"] < changed_summary["false_negative"]


def test_saved_report_round_trips_and_preserves_existing_run(tmp_path):
    dataset = json.loads(Path("datasets/gold_obligations/month2_gold_rq.json").read_text(encoding="utf-8"))
    rows, summary = evaluate_dataset(dataset)
    output = tmp_path / "run"
    save_report(rows, summary, output)
    assert json.loads((output / "summary.json").read_text(encoding="utf-8")) == summary
    assert len(json.loads((output / "per_question.json").read_text(encoding="utf-8"))) == len(dataset["cases"])
    with pytest.raises(FileExistsError):
        save_report(rows, summary, output)
