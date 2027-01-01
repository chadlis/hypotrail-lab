from pathlib import Path
from typing import Any

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("field", "value", "code"), [
    ("question", "   ", "PLAN_INCOMPLETE"),
    ("contradicted_by", "", "PLAN_INCOMPLETE"),
    ("explanations", None, "PLAN_INCOMPLETE"),
    ("earlier_study", 0.075, "PLAN_INCOMPLETE"),
    ("earlier_study", {"name": "Earlier", "plain": [0, 1]}, "PLAN_INCOMPLETE"),
    ("earlier_study.name", "  ", "PLAN_INCOMPLETE"),
    ("earlier_study.plain", [0, 0], "PLAN_INCOMPLETE"),
    ("earlier_study.plain", [-1, 2], "PLAN_INCOMPLETE"),
    ("earlier_study.note", [3, 2], "PLAN_INCOMPLETE"),
    ("earlier_study.note", [1, 2.0], "PLAN_INCOMPLETE"),
    ("earlier_study.note", [True, 2], "PLAN_INCOMPLETE"),
    ("earlier_study.note", [1], "PLAN_INCOMPLETE"),
    ("earlier_study", {"gap": 0.2}, "NOT_BUILT"),
    ("earlier_study.other", [2, 4], "NOT_BUILT"),
    ("publication", {}, "PLAN_INCOMPLETE"),
    ("publication.raw_answers", "later", "NOT_BUILT"),
    ("unknown_option", False, "NOT_BUILT"),
    ("looks.simulation.extra", 1, "NOT_BUILT"),
    ("questions.0.results.0.extra", None, "NOT_BUILT"),
    ("models.namer.extra", 3, "NOT_BUILT"),
    ("stages.0.release.another", "never", "NOT_BUILT"),
    ("copies.same_answer_id", False, "NOT_BUILT"),
    ("checks.3.limit", 0.1, "NOT_BUILT"),
    ("checks.4.limit", "all", "NOT_BUILT"),
    ("hand_labels.second", "half", "NOT_BUILT"),
    ("hand_labels.again_only_if", "always", "NOT_BUILT"),
    ("questions.0.wrong_if", "different", "NOT_BUILT"),
    ("if_a_helper_fails.namer.announced_cup", "stop", "NOT_BUILT"),
    ("if_a_helper_fails.checker.announced_cup", "stop", "NOT_BUILT"),
    ("if_a_helper_fails.sorter.announced_cup", "stop", "NOT_BUILT"),
    ("questions.0.results.0.value", "orange", "RESULT_INCOMPLETE"),
    ("questions.0.results.2.hint_of", "orange", "RESULT_INCOMPLETE"),
    ("choice_pattern", "(unreadable)", "KNOWN_CASE_WRONG"),
    ("texts.sentence.plain", "extra", "TEXT_DIFFERENCE"),
    ("models.sorter.model", "invented/tested", "SAME_MODEL"),
    ("must_differ", [["tested", "unknown"]], "PLAN_INCOMPLETE"),
    ("checks.0.at_limit", None, "LIMIT_INCOMPLETE"),
    ("checks.0.limit", None, "LIMIT_INCOMPLETE"),
    ("hand_labels.first.note", 23, "LIMIT_INCOMPLETE"),
    ("checks.0.if_fails", "", "CHECK_WITHOUT_EXIT"),
    ("questions.0.results.0.reason", "", "RESULT_INCOMPLETE"),
    ("questions.0.results.1.example", None, "RESULT_INCOMPLETE"),
    ("looks.simulation.script", "missing.py", "NO_SIMULATION"),
    ("looks.simulation.result", "missing.txt", "NO_SIMULATION"),
    ("looks.simulation.worst_rate", None, "RATE_MISSING"),
    ("looks.accepted_rate", None, "RATE_MISSING"),
    ("looks.simulation.worst_rate", 0.100001, "RATE_TOO_HIGH"),
    ("if_a_helper_fails", {}, "FAILURE_TABLE_EMPTY"),
    ("comparisons.0.runs", "different", "FORBIDDEN_COMPARISON"),
    ("comparisons.0.planned", False, "FORBIDDEN_COMPARISON"),
    ("stages.0.release.note", None, "NO_RELEASE_DATE"),
    ("stages.0.release.note", True, "NO_RELEASE_DATE"),
    ("money.strict", False, "NOT_BUILT"),
    ("pilot", True, "NOT_BUILT"),
    ("batch", True, "NOT_BUILT"),
])
def test_bad_plan(tmp_path: Path, field: str, value: object, code: str) -> None:
    trial = Trial(tmp_path)
    section: Any = trial.plan
    *path, key = field.split(".")
    for part in path:
        section = section[int(part) if part.isdigit() else part]
    section[key] = value
    trial.save()
    trial.cli("check", expect=code)
    assert not (trial.work / "closed" / "state.json").exists()


def test_missing_role(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    del trial.plan["models"]["checker"]
    trial.save()
    trial.cli("check", expect="ROLE_WITHOUT_MODEL")


@pytest.mark.parametrize("role", ["sorter", "checker", "namer", "rule"])
def test_reason_leak(tmp_path: Path, role: str) -> None:
    trial = Trial(tmp_path)
    path = trial.study / trial.plan["instructions"][role]
    path.write_text(path.read_text() + trial.plan["questions"][0]["results"][1]["reason"])
    trial.cli("check", expect="REASON_LEAK")


@pytest.mark.parametrize(("section", "changes"), [
    ("questions", {}),
    ("comparisons", {"name": "another", "status": "exploratory"}),
    ("comparisons", {"name": "reverse", "x": "note", "y": "plain"}),
    ("checks", {"limit": 0.2}),
])
def test_extra_row(tmp_path: Path, section: str, changes: dict[str, object]) -> None:
    trial = Trial(tmp_path)
    rows = trial.plan[section]
    rows.append(rows[0] | changes)
    trial.save()
    trial.cli("check", expect="NOT_BUILT")


def test_all_problems_are_named(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["stages"].append(trial.plan["stages"][0])
    trial.plan["checks"][0]["if_fails"] = ""
    trial.plan["looks"]["accepted_rate"] = 0
    trial.save()
    result = trial.cli("check", expect="NOT_BUILT")
    for code in ("NOT_BUILT", "CHECK_WITHOUT_EXIT", "RATE_TOO_HIGH"):
        assert code in result["message"]


def test_at_limit_and_exact_sample_fit(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["looks"]["simulation"]["worst_rate"] = trial.plan["looks"]["accepted_rate"]
    # Six losses at the limit leave exactly 18 readable games per group.
    trial.plan["checks"][0]["limit"] = 0.25
    trial.plan["hand_labels"]["first"] = {"plain": 18, "note": 18}
    trial.save()
    trial.cli("check")
    trial.freeze()


def test_open_plan_can_be_checked_but_not_frozen(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    plan = trial.plan
    plan["choice_pattern"] = plan["already_seen"] = None
    plan["prediction"]["text"] = plan["texts"]["checked_against_authors_data"] = None
    plan["money"]["ceiling"] = None
    for model in plan["models"].values():
        for key in ("model", "company", "service", "precision", "price_in", "price_out"):
            model[key] = None
        model["settings"]["max_tokens"] = None
    trial.save()
    message = trial.cli("check")["message"].lower()
    assert "skip" in message and "choice" in message
    trial.freeze(expect="OPEN_FIELD")


def test_maximum_call_count_and_price(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    for model in trial.plan["models"].values():
        model["price_in"] = 0
        model["price_out"] = 1
    trial.save()
    # 48 games * (2 tested + 5 helper), 8 sorter, 2 chains of 5, 6 standalone.
    # Three tries each. 288 tested at 500 tokens, the other 792 at 100.
    assert trial.cli("check")["data"] == {"calls": 1080, "highest_cost": 0.2232}


def test_file_identity_checked_before_loading_code(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.freeze(expect="NOT_CHECKED")
    trial.cli("check")
    trial.freeze()
    (trial.study / "functions.py").write_text("raise AssertionError()")
    trial.freeze(expect="NOT_CHECKED")
    for command in ("run", "measure", "label", "report"):
        trial.cli(command, expect="FILE_CHANGED")


def test_method_name_is_free_text(tmp_path: Path) -> None:
    trial = Trial(tmp_path, guided=True)
    trial.plan["method"]["name"] = "7"
    trial.save()
    trial.cli("check")
