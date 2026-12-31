import json
from pathlib import Path

import pytest

from tests.support import Trial, git


@pytest.mark.parametrize(("field", "value", "code"), [
    ("cases_of_the_sentence", {"scope": "all", "text": "The sample."}, "PLAN_INCOMPLETE"),
    ("cases_of_the_sentence", {"scope": "one case", "text": "  "}, "PLAN_INCOMPLETE"),
    ("concepts", [], "CONCEPT_MISSING"),
    ("concepts", {"none": " "}, "CONCEPT_MISSING"),
    ("concepts", [dict(word="term", meaning="a", source="b", rival="c",
                       rejected=[{"meaning": "d", "reason": ""}])], "CONCEPT_MISSING"),
    ("concepts", {"none": "No terms.", "extra": False}, "NOT_BUILT"),
    ("method", "7", "PLAN_INCOMPLETE"),
    ("method", {"name": "", "asks_for": "tasks.json"}, "PLAN_INCOMPLETE"),
    ("by_hand", None, "PLAN_INCOMPLETE"),
])
def test_bad_guided_field(tmp_path: Path, field: str, value: object, code: str) -> None:
    trial = Trial(tmp_path)
    trial.plan[field] = value
    trial.save()
    trial.cli("check", expect=code)


@pytest.mark.parametrize("value", [None, 0, 1.5, True])
def test_few_yes_is_a_positive_integer(tmp_path: Path, value: object) -> None:
    t = Trial(tmp_path)
    if value is None:
        t.plan["hand_labels"].pop("few_yes", None)
    else:
        t.plan["hand_labels"]["few_yes"] = value
    t.save()
    t.cli("check", expect="LIMIT_INCOMPLETE")


def test_preparation_names_each_problem(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["method"] = {"name": "Survey", "asks_for": "required.json"}
    (t.study / "required.json").write_text(json.dumps(["background", "units", "aim"]))
    (t.study / "empty.md").write_text(" \n")
    t.plan["preparation"] = [
        {"item": "units", "where": "plan:choices.0"}, {"item": "units", "none": "unused"},
        {"item": "aim", "none": ""}, {"item": "example", "where": "empty.md"},
        {"item": "dates", "where": "plan:prediction.date"},
        {"item": "titles", "where": "plan:choices.10"},
        {"item": "notes", "where": "missing.txt"},
    ]
    t.save()
    message = t.cli("check", expect="PREPARATION_MISSING")["message"]
    for item in ("background", "units", "aim", "example", "dates", "titles", "notes"):
        assert item in message


def test_references_name_files_and_allow_path_changes(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    paths = ["required.json", "outline.md", "rules.txt", "practice.json"]
    (t.study / paths[0]).write_text(json.dumps(["aim", "units", "setting"]))
    (t.study / paths[1]).write_text("Outline")
    (t.study / paths[2]).write_text("Rules")
    (t.study / paths[3]).write_text(json.dumps([dict(text="Sample", expected="yes", reason="Fits")]))
    t.plan["concepts"] = {"none": "No new terms."}

    def use_files(asks: str, outline: str, rules: str, examples: str) -> None:
        t.plan["method"] = {"name": "Survey", "asks_for": asks}
        t.plan["preparation"] = [
            {"item": "aim", "where": outline}, {"item": "units", "where": "plan:choices.0"},
            {"item": "setting", "none": "Not applicable."},
        ]
        t.plan["by_hand"] = [dict(name="practice", do="Read these.", before="measure",
                                  files=[rules, "plan:questions.0.name"],
                                  proof=dict(kind="examples", file=examples, values=["yes", "no"]))]

    use_files(*paths)
    t.start()
    files = git(t.remote, "ls-tree", "-r", "--name-only", "HEAD")
    assert all(f"freeze-1/{path}" in files for path in paths)
    t.run("--stop-after", "1", expect="STOPPED")
    for path in paths:
        (t.study / path).rename(t.study / ("2-" + path))
    use_files(*("2-" + path for path in paths))
    t.revise("correct paths")


@pytest.mark.parametrize("change", [
    {"name": "Bad step"}, {"do": ""}, {"files": []}, {"files": ["plan:questions.-1.name"]},
    {"files": ["missing.md"]}, {"before": "check"}, {"proof": {"kind": "other"}},
    {"proof": {"kind": "word", "file": "plan.json"}},
    {"proof": {"kind": "examples", "file": "plan.json", "values": ["yes"]}},
    {"proof": {"kind": "value", "field": "gap_range.0", "tolerance": 0.1}},
    {"before": "report --release", "proof": {"kind": "value", "field": "low", "tolerance": -1}},
    {"before": "report --release", "proof": {"kind": "value", "field": "gap_range.2", "tolerance": 0}},
])
def test_bad_step_is_named(tmp_path: Path, change: dict[str, object]) -> None:
    trial = Trial(tmp_path)
    step = dict(name="read", do="Read this.", before="run", files=["plan.json"], proof={"kind": "word"})
    trial.plan["by_hand"] = [step | change]
    trial.save()
    message = trial.cli("check", expect="PLAN_INCOMPLETE")["message"]
    assert trial.plan["by_hand"][0]["name"] in message


def test_repeated_step_name(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["by_hand"] = [
        dict(name="read", do="Read this.", before=before, files=["plan.json"], proof={"kind": "word"})
        for before in ("freeze", "run")
    ]
    trial.save()
    assert "read" in trial.cli("check", expect="PLAN_INCOMPLETE")["message"]


@pytest.mark.parametrize("contents", ["{", "[]", '[{"text":"a","expected":"unknown","reason":"b"}]'])
def test_bad_example_file_names_the_step(tmp_path: Path, contents: str) -> None:
    trial = Trial(tmp_path, guided=True)
    step = next(s for s in trial.plan["by_hand"] if s["proof"]["kind"] == "examples")
    (trial.study / step["proof"]["file"]).write_text(contents)
    assert step["name"] in trial.cli("check", expect="PLAN_INCOMPLETE")["message"]


def test_unknown_proof_option_names_the_step(tmp_path: Path) -> None:
    trial = Trial(tmp_path, guided=True)
    step = trial.plan["by_hand"][0]
    step["proof"]["extra"] = True
    trial.save()
    assert step["name"] in trial.cli("check", expect="PLAN_INCOMPLETE")["message"]
