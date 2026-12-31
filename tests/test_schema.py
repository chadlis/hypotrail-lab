import json
from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("role", "field", "minimum"), [
    ("namer", "must_be_right", 0),
    ("checker", "must_be_right", -1),
    ("chain", "must_be_right", 3),
    ("choices", "must_be_right", 6),
    ("sorter", "must_be_right", 4),
    ("sorter", "swapped_must_be_right", 4),
])
def test_unreachable_threshold(tmp_path: Path, role: str, field: str, minimum: int) -> None:
    trial = Trial(tmp_path)
    path = trial.study / trial.plan["known_cases"]
    known = json.loads(path.read_text())
    known["sorter"]["second"].pop()
    known[role][field] = minimum
    path.write_text(json.dumps(known))
    trial.cli("check", expect="LIMIT_INCOMPLETE")


@pytest.mark.parametrize(("role", "cases"), [("sorter", "first"), ("sorter", "second"), ("chain", "cases")])
@pytest.mark.parametrize("swapped_only", [False, True])
def test_known_answer_needs_a_result(tmp_path: Path, role: str, cases: str, swapped_only: bool) -> None:
    trial = Trial(tmp_path)
    path = trial.study / trial.plan["known_cases"]
    known = json.loads(path.read_text())
    known[role][cases][0]["answer"] = "maybe red"
    path.write_text(json.dumps(known))
    if swapped_only:
        results = trial.plan["questions"][0]["results"]
        results.append(dict(results[0], value="maybe red"))
        trial.save()
    trial.cli("check", expect="KNOWN_CASE_WRONG")


def test_unknown_check_is_named(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["checks"].append(dict(trial.plan["checks"][0], name="tone"))
    trial.save()
    assert "tone" in trial.cli("check", expect="NOT_BUILT")["message"]


def test_free_settings_and_fixed_sentences(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.plan["models"]["namer"]["settings"]["other"] = {"nested": True}
    trial.plan["checks"][0]["at_limit"] = "   GOES     on"
    trial.plan["checks"][4]["limit"] = "See   known_cases"
    trial.plan["publication"]["raw_answers"] = "WITH the   full table"
    trial.plan["hand_labels"]["second"] = "All  the OTHER readable messages"
    trial.plan["questions"][0]["wrong_if"] = trial.plan["questions"][0]["wrong_if"].upper()
    trial.save()
    trial.cli("check")


def test_fixed_sorter_fallback(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.small()
    trial.plan["if_a_helper_fails"]["sorter"]["announced_cup"] = "  NONE,  Marked FAILED"
    trial.start()
    trial.run()
    helper = tmp_path / "sorter.py"
    helper.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    if call["role"] == "sorter" and not call["record_id"].startswith("known-"):
        return dict(normal(call, attempt), text="?")
    return normal(call, attempt)
""")
    trial.cli("measure", "--provider", f"fake:{helper}", expect="HELPER_FAILED")
    assert {r["model_value"] for r in trial.log("results")} == {"none"}
