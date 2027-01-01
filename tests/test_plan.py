import json
from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize("file", ["plan.json", "functions.py", "texts/step2.txt", "texts/layouts.json"])
def test_unreadable_plan_files(tmp_path: Path, file: str) -> None:
    trial = Trial(tmp_path)
    path = trial.study / file
    if file.endswith(".json"):
        path.write_text("{")
    else:
        path.unlink()
    trial.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("field", ["priors", "sentences", "answer_key", "hiding", "copies", "prediction"])
def test_missing_plan_fields(tmp_path: Path, field: str) -> None:
    trial = Trial(tmp_path)
    del trial.plan[field]
    trial.save()
    trial.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize(("section", "key", "value"), [
    ("priors", "open", 0), ("priors", "sceptical", "10"), ("priors", "sceptical", -1),
    ("sentences", "found", ""), ("sentences", "not_found", None),
    ("sentences", "too_many_lost", "  "), ("sentences", "date", False),
    ("looks", "z", None), ("hand_labels", "again", -1),
])
def test_unusable_field(tmp_path: Path, section: str, key: str, value: object) -> None:
    trial = Trial(tmp_path)
    trial.plan[section][key] = value
    trial.save()
    trial.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("looks", [1, 3])
def test_unsupported_looks(tmp_path: Path, looks: int) -> None:
    trial = Trial(tmp_path)
    trial.plan["looks"]["number"] = looks
    trial.save()
    trial.cli("check", expect="NOT_BUILT")


def test_unsupported_action_on_limit(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["checks"][-1]["at_limit"] = "stops"
    trial.save()
    trial.cli("check", expect="NOT_BUILT")


def test_comparison_status(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["comparisons"][0]["status"] = "firm"
    trial.save()
    trial.cli("check", expect="FORBIDDEN_COMPARISON")


def test_namer_cannot_sort(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["must_differ"] = []
    trial.plan["models"]["namer"]["model"] = trial.plan["models"]["sorter"]["model"]
    trial.save()
    trial.cli("check", expect="SAME_MODEL")


def test_disguised_reason(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    reason = trial.plan["questions"][0]["results"][1]["reason"]
    path = trial.study / trial.plan["instructions"]["namer"]
    path.write_text(path.read_text() + reason.upper().replace(" ", "   \n"))
    trial.cli("check", expect="REASON_LEAK")


def test_cost_warning(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["money"]["ceiling"] = 0.01
    trial.save()
    response = trial.cli("check")
    assert response["data"]["highest_cost"] > 0.01
    assert "ceiling" in response["message"].lower()


def test_known_case_needs_its_answer(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    path = trial.study / trial.plan["known_cases"]
    known = json.loads(path.read_text())
    del known["sorter"]["second"][0]["answer"]
    path.write_text(json.dumps(known))
    trial.cli("check", expect="PLAN_INCOMPLETE")


def test_study_needs_all_five_functions(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    with (trial.study / "functions.py").open("a") as source:
        source.write("\ndel decide\n")
    trial.cli("check", expect="PLAN_INCOMPLETE")


def test_open_pattern_still_needs_complete_case_data(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["choice_pattern"] = None
    trial.save()
    path = trial.study / trial.plan["known_cases"]
    known = json.loads(path.read_text())
    del known["choices"]["cases"][-1]["text"]
    path.write_text(json.dumps(known))
    trial.cli("check", expect="PLAN_INCOMPLETE")
