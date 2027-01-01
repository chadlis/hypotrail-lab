from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("level", "random"), [("random", 1), ("all", 0)])
def test_measured_levels_can_omit_group_rates(tmp_path: Path, level: str, random: int) -> None:
    t = Trial(tmp_path, auto=True)
    sorting = t.plan["sorting"]
    sorting.update(level=level, random_per_group=random, third=None)
    sorting["sorters"].pop()
    del sorting["supposes"]["groups"]
    for role in ("sorter_2", "sorter_3"):
        del t.plan["models"][role], t.plan["if_a_helper_fails"][role]
    t.start()


@pytest.mark.parametrize("key", ["priors", "supposes", "groups", "note", "mistakes_in_100", "source", "similar", "other"])
def test_sorting_assumptions_required_before_freeze(tmp_path: Path, key: str) -> None:
    t = Trial(tmp_path, auto=True)
    sorting = t.plan["sorting"]
    sorting["level"] = "flagged"
    assumed = sorting["supposes"]
    for section in (t.plan, sorting, assumed, assumed["groups"], assumed["groups"]["note"]):
        if key in section:
            del section[key]
            break
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")
    t.freeze(expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize(("path", "value"), [
    ("level", "sometimes"), ("random_per_group", 1), ("random_per_group", False),
    ("sorters", []), ("sorters.0.role", "sorter_2"), ("sorters.1.role", "sorter_3"),
    ("sorters.0.below", -1), ("sorters.0.below", 101), ("sorters.0.below", True),
    ("sorters.1.tested_on", ""), ("third", "sorter_2"),
    ("solid_from.reason", " "), ("solid_from.mistakes_in_100", -1),
    ("supposes.groups.plain.mistakes_in_100", 101), ("supposes.groups.note.source", ""),
    ("supposes.similar", " "), ("supposes.other", []), ("supposes.other", [""]),
])
def test_bad_sorting_field(tmp_path: Path, path: str, value: object) -> None:
    t = Trial(tmp_path, auto=True)
    *parents, field = path.split(".")
    section = t.plan["sorting"]
    for parent in parents:
        section = section[int(parent) if parent.isdigit() else parent]
    section[field] = value
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


def test_sorting_needs_explicit_threshold_even_when_untested(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    del t.plan["sorting"]["sorters"][1]["below"]
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize(("left", "right"), [
    ("sorter", "sorter_2"), ("sorter", "sorter_3"), ("sorter_2", "sorter_3"),
])
def test_distinct_sorters(tmp_path: Path, left: str, right: str) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["models"][left]["model"] = t.plan["models"][right]["model"]
    t.save()
    t.cli("check", expect="SAME_MODEL")


@pytest.mark.parametrize(("section", "key", "code"), [
    ("models", "sorter_3", "ROLE_WITHOUT_MODEL"),
    ("if_a_helper_fails", "sorter_2", "FAILURE_TABLE_EMPTY"),
    ("hand_labels", "reason", "PLAN_INCOMPLETE"),
    ("sentences", "fragile", "PLAN_INCOMPLETE"),
])
def test_sorting_needs_all_settings(tmp_path: Path, section: str, key: str, code: str) -> None:
    t = Trial(tmp_path, auto=True)
    del t.plan[section][key]
    t.save()
    t.cli("check", expect=code)


def test_random_needs_a_draw(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["sorting"]["level"] = "random"
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


@pytest.mark.parametrize("old", ["disagreement", "first", "looks"])
def test_sorting_refuses_two_look_settings(tmp_path: Path, old: str) -> None:
    t = Trial(tmp_path, auto=True)
    t.start()
    if old == "disagreement":
        t.plan["checks"].append(t.plan["checks"][0] | {"name": old})
    elif old == "first":
        t.plan["hand_labels"][old] = dict(plain=2, note=2)
    else:
        t.plan["looks"]["number"] = 2
    t.save()
    t.cli("check", expect="NOT_BUILT")


def test_confidence_key_is_reserved(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["answer_key"]["sorter"] = "confidence"
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")


def test_unknown_plan_is_not_executed_on_freeze(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    (t.study / "plan.json").write_text("{")
    t.freeze(expect="NOT_CHECKED")


@pytest.mark.parametrize(("field", "valid"), [
    ("groups.plain.sorting", False), ("groups.plain.main_wrong", True),
    ("groups.plain.flagged", True), ("sorting.condition_in_100", True),
])
def test_sorting_proof_fields(tmp_path: Path, field: str, valid: bool) -> None:
    t = Trial(tmp_path, auto=True, guided=True)
    t.plan["by_hand"] = [dict(name="check-count", do="Check the count.", before="report --release",
                              files=["plan:sorting"], proof=dict(kind="value", field=field, tolerance=0))]
    t.save()
    t.cli("check", expect="DONE" if valid else "PLAN_INCOMPLETE")
