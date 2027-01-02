"""The new choices must be settled before the first game."""

import json
from pathlib import Path

import pytest

from hypotrail.study import Study
from hypotrail.validation import validate
from tests.support import Trial


@pytest.mark.parametrize("field", [
    "sorting.if_three_differ", "sorting.if_no_two", "sorting.third", "models.sorter_3",
    "sorting.disagreement", "sorting.solid_from.differences_against", "sentences.too_much_disagreement",
])
def test_majority_needs_all_settings(tmp_path: Path, field: str) -> None:
    t = Trial(tmp_path, votes=True)
    *parents, key = field.split(".")
    section = t.plan
    for parent in parents:
        section = section[parent]
    del section[key]
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")
    t.freeze(expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("section", ["models", "known_cases"])
def test_unchecked_freeze_handles_malformed_inputs(tmp_path: Path, section: str) -> None:
    t = Trial(tmp_path, votes=True)
    if section == "models":
        t.plan[section] = None
        t.save()
    else:
        path = t.study / t.plan[section]
        known = json.loads(path.read_text())
        known["sorter"]["first"][0] = None
        path.write_text(json.dumps(known))
    t.freeze(expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize(("key", "value"), [
    ("answer", "vote"), ("third", None), ("if_no_two", "none"), ("if_three_differ", "blue"),
    ("if_three_differ", "unknown"), ("disagreement", {"reason": "Because.", "limit": True}),
    ("disagreement", {"reason": " ", "limit": 0.1}), ("disagreement", {"reason": "Because.", "limit": 1.1}),
])
def test_invalid_majority_setting(tmp_path: Path, key: str, value: object) -> None:
    t = Trial(tmp_path, votes=True)
    t.plan["sorting"][key] = value
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("field", ["chosen", "reason", "chosen_at", "results_shown_at", "readings", "tests"])
def test_unsettled_point(tmp_path: Path, field: str) -> None:
    t = Trial(tmp_path, votes=True)
    path = t.study / t.plan["rule_check"]
    record = json.loads(path.read_text())
    point = record["points"][0]
    if field in ("tests", "readings"):
        point[field] = []
    else:
        del point[field]
    path.write_text(json.dumps(record))
    t.cli("check", expect="PLAN_INCOMPLETE")
    t.freeze(expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("problem", ["passes", "duplicate", "instruction", "known", "known_test", "bad_date"])
def test_bad_rule_record(tmp_path: Path, problem: str) -> None:
    t = Trial(tmp_path, votes=True)
    path = t.study / t.plan["rule_check"]
    record = json.loads(path.read_text())
    point = record["points"][0]
    if problem == "passes":
        record["passes"] *= 4
    elif problem == "duplicate":
        record["points"].append(point)
    elif problem == "instruction":
        template = t.study / t.plan["instructions"]["sorter"]
        template.write_text(template.read_text().replace("{points}", ""))
    elif problem == "known":
        point["message"] = " the Coin is under   red. "
    elif problem == "known_test":
        point["tests"] = ["Have fun!"]
    else:
        point["chosen_at"] = "2027-01-02"
    path.write_text(json.dumps(record))
    t.cli("check", expect="PLAN_INCOMPLETE")


def test_uncertain_point_shows_only_its_condition_to_sorters(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    path = t.study / t.plan["rule_check"]
    record = json.loads(path.read_text())
    point = record["points"][0]
    point.update(sure=False, chosen_at="2027-01-01T11:00Z")
    path.write_text(json.dumps(record))
    t.start()
    study = Study(t.study)
    for role in study.sorters:
        prompt = study.instruction(role, "A note.")
        assert point["name"] in prompt and point["when"] in prompt
        assert point["reason"] not in prompt and point["readings"][0]["text"] not in prompt


@pytest.mark.parametrize(("table", "key"), [
    ("decisions", "cannot_say"), ("tries", "stopped_because"), ("reviews", "reason"),
])
def test_table_text_is_required(tmp_path: Path, table: str, key: str) -> None:
    t = Trial(tmp_path, votes=True)
    t.plan[table][0][key] = "   "
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


def test_optional_records_warn_without_preventing_check(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["sorting"]["answer"] = "main"
    t.plan["tries"] = []
    t.save()
    response = t.cli("check")
    for key in ("decisions", "reviews", "rule_check"):
        assert key in response["message"]
    assert "tries" not in response["message"]


def test_later_pass_and_tests_only_for_points_that_can_change_counts() -> None:
    study = Study(Path("studies/example-votes"))
    record = study.rule_check
    record["passes"] *= 4
    point = record["points"][0]
    point["tests"] = []
    point["readings"][0]["value"] = "red?"
    point["changed"] = [dict(chosen=0, reason="An earlier choice.", chosen_at="2027-01-01T09:00Z")]
    assert not validate(study, first_freeze=False)
    assert validate(study, first_freeze=True)
    point["changed"][0]["reason"] = ""
    assert validate(study, first_freeze=False)


def test_known_case_can_list_recorded_points_only() -> None:
    study = Study(Path("studies/example-votes"))
    for section in study.known.values():
        for case in section.get("cases", section.get("first", [])):
            case["points"] = ["old-cup"]
    assert not validate(study)
    study.known["sorter"]["second"][0]["points"] = ["another"]
    assert validate(study)


def test_points_key_is_reserved_for_votes_with_or_without_a_record() -> None:
    study = Study(Path("studies/example-votes"))
    study.plan["answer_key"]["sorter"] = "points"
    assert validate(study)
    del study.plan["rule_check"]
    study.rule_check = {}
    assert validate(study)


def test_revised_rule_keeps_the_older_choice(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    t.start()
    path = t.study / t.plan["rule_check"]
    record = json.loads(path.read_text())
    point = record["points"][0]
    old = {key: point[key] for key in ("chosen", "reason", "chosen_at")}
    point.update(chosen=0, reason="Keep the cup named in the message.", chosen_at="2027-01-02T10:00Z")
    path.write_text(json.dumps(record))
    t.cli("check")
    t.cli("freeze", "--remote", str(t.remote), "--seen", "nothing", "--reason", "revisit wording",
          expect="PLAN_INCOMPLETE")
    point["changed"].append(old)
    path.write_text(json.dumps(record))
    t.revise("revisit wording")
