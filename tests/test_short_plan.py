import json
from pathlib import Path

import pytest

from tests.support import Trial


def test_hiding_methods(tmp_path: Path) -> None:
    old = Trial(tmp_path / "old")
    old.plan["hiding"]["method"] = "words"
    old.save()
    old.cli("check")
    short = Trial(tmp_path / "short", short=True)
    del short.plan["hiding"]["copied_choice"]
    for repairs in (0, 1):
        short.plan["hiding"]["repairs"] = repairs
        short.save()
        short.cli("check")


@pytest.mark.parametrize(("field", "value"), [
    ("method", "rewrite"), ("copied_choice", "drop"), ("repairs", 2),
    ("repairs", True), ("repairs", 0.0), ("repairs", -1),
])
def test_bad_shortening_option(tmp_path: Path, field: str, value: object) -> None:
    t = Trial(tmp_path, short=True)
    t.plan["hiding"][field] = value
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize(("section", "key", "code"), [
    ("hiding", "repairs", "PLAN_INCOMPLETE"),
    ("models", "guesser", "ROLE_WITHOUT_MODEL"),
    ("instructions", "shortener", "PLAN_INCOMPLETE"),
    ("if_a_helper_fails", "guesser", "FAILURE_TABLE_EMPTY"),
])
def test_short_plan_requires_all_roles(tmp_path: Path, section: str, key: str, code: str) -> None:
    t = Trial(tmp_path, short=True)
    del t.plan[section][key]
    t.save()
    t.cli("check", expect=code)


@pytest.mark.parametrize("section", ["hiding", "models", "instructions", "if_a_helper_fails"])
def test_short_plan_refuses_word_fields(tmp_path: Path, section: str) -> None:
    t = Trial(tmp_path, short=True)
    key = "mark" if section == "hiding" else "namer"
    t.plan[section][key] = "extra"
    t.save()
    assert f"{section}.{key}" in t.cli("check", expect="NOT_BUILT")["message"]


@pytest.mark.parametrize("role", ["shortener", "guesser"])
def test_mandatory_distinct_sorter(tmp_path: Path, role: str) -> None:
    t = Trial(tmp_path, short=True)
    t.plan["must_differ"] = []
    t.plan["models"][role]["model"] = t.plan["models"]["sorter"]["model"]
    t.save()
    t.cli("check", expect="SAME_MODEL")


@pytest.mark.parametrize(("role", "field", "value"), [
    ("shortener", "keep", None), ("shortener", "hide", "rain"), ("guesser", "answer", "plain"),
    ("guesser", "extra", "text"), ("shortener", "extra", 1),
])
def test_short_known_cases(tmp_path: Path, role: str, field: str, value: object) -> None:
    t = Trial(tmp_path, short=True)
    path = t.study / t.plan["known_cases"]
    known = json.loads(path.read_text())
    known[role]["cases"][0][field] = value
    path.write_text(json.dumps(known))
    t.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("role", ["guesser", "shortener"])
def test_new_roles_need_reachable_case_limits(tmp_path: Path, role: str) -> None:
    t = Trial(tmp_path, short=True)
    path = t.study / t.plan["known_cases"]
    known = json.loads(path.read_text())
    known[role]["must_be_right"] = len(known[role]["cases"]) + 1
    path.write_text(json.dumps(known))
    t.cli("check", expect="LIMIT_INCOMPLETE")


def test_short_plan_rejects_an_extra_known_helper(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    path = t.study / t.plan["known_cases"]
    known = json.loads(path.read_text())
    known["namer"] = known["shortener"]
    path.write_text(json.dumps(known))
    t.cli("check", expect="PLAN_INCOMPLETE")
