"""Recalculate the same comparison after voting, losses and changes of reading."""

import json
from pathlib import Path

import pytest

from hypotrail import sorting
from hypotrail.study import Counts, Json, Study
from tests.support import Trial, git


def test_exact_mistake_share_and_equality() -> None:
    groups = {"plain": Counts(1500, 1500, 0, {}, 0), "note": Counts(100, 100, 0, {}, 0)}
    cases = {"added": {"group": "plain", "interval": 52}, "missed": {"group": "note", "interval": 4}}
    assert not sorting.below_minimum(groups, cases, 3.45)
    assert sorting.below_minimum(groups, cases, 3.47)
    cases["added"]["interval"] = 60
    assert not sorting.below_minimum(groups, cases, 4)


def provider(t: Trial, code: str) -> None:
    path = t.study.parent / "provider.py"
    path.write_text(f"""
from tests.fake import reply as normal
import json

def reply(call, attempt):
    row = normal(call, attempt)
    key, role = call["record_id"], call["role"]
    if not key.startswith("known-") and role.startswith("sorter"):
        cup, points = "red", []
{code}
        row["text"] = json.dumps(dict(cup=cup, confidence=92, points=points))
    return row
""")
    t.provider = f"fake:{path}"


def final(t: Trial) -> Json:
    t.report("--look", "FINISHED")
    t.report("--final")
    return t.public()


def test_sentences_write_nothing_and_example_releases(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    data = t.cli("check", "--sentences")["data"]["sentences"]
    assert list(data) == ["found", "not_found", "fragile", "too_many_lost", "too_much_disagreement"]
    assert "fewer than" in data["fragile"]
    assert not t.work.exists()
    assert (t.study / "functions.py").read_bytes() == Path("studies/example/functions.py").read_bytes()
    t.start()
    t.run()
    t.measure()
    t.report("--look", "FINISHED")
    public = t.work / "public"
    for text in ((public / "README.md").read_text(), (public / "report.tex").read_text(),
                 git(t.remote, "log", "-p", "--all", "--", "steps.jsonl", "README.md")):
        for hidden in ("old-cup", "differences", "votes", "sorter_2", "main_wrong", "flagged", "private-"):
            assert hidden not in text
    assert not (public / "report.json").exists()
    t.report("--final")
    assert data["not_found"] in (public / "report.md").read_text()
    assert t.cli("report", "--release", "--reason", "Stage complete")["data"]["arrived"]
    assert "sorter_2_points" in (public / "table.csv").read_text()


@pytest.mark.parametrize(("minimum", "against", "causes"), [
    (75, False, []), (76, False, ["mistakes"]), (75, True, ["differences"]),
    (76, True, ["mistakes", "differences"]),
])
def test_at_alarm_limit_and_either_test_can_make_fragile(tmp_path: Path, minimum: int, against: bool,
                                                        causes: list[str]) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    settings = t.plan["sorting"]
    settings["disagreement"]["limit"] = .5
    settings["solid_from"].update(mistakes_in_100=minimum, differences_against=against)
    t.start()
    t.run()
    plain = [g["record_id"] for g in t.log("records") if g["group"] == "plain"]
    provider(t, f'        if key in {plain!r} and role != "sorter_2": cup = "blue"')
    t.measure()
    result = final(t)
    assert result["result"] == ("fragile" if causes else "found")
    assert result["sorting"]["fragile_from"] == causes
    assert result["sorting"]["fewest"] == 3
    alternative = result["sorting"]["against"]
    assert alternative["gap_range"] == [0, 0] and alternative["changed"] == 4 and alternative["low"] < 0
    assert "Nothing measured the mistakes of each group, so this minimum could not grow." in result["sentence"]


@pytest.mark.parametrize("again", [False, True])
def test_alarm_correction_requires_pass_and_sorts_again(tmp_path: Path, again: bool) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    t.start()
    t.run()
    provider(t, '        if role == "sorter_2": cup = "blue"')
    alarm = t.cli("measure", "--provider", t.provider, expect="SORTERS_DISAGREE")
    assert not alarm["data"] and not any(c.isdigit() for c in alarm["message"])
    assert not any(name in alarm["message"] for name in ("plain", "note"))
    before = len(t.log("calls"))
    t.measure("SORTERS_DISAGREE")
    assert len(t.log("calls")) == before
    rule = t.study / t.plan["instructions"]["rule"]
    original = rule.read_text()
    corrected = original + "\nRead only this game."
    rule.write_text(corrected)
    t.cli("check")
    t.cli("freeze", "--remote", str(t.remote), "--seen", "alarm", "--reason", "clarify rule",
          expect="PLAN_INCOMPLETE")
    path = t.study / t.plan["rule_check"]
    record = json.loads(path.read_text())
    record["passes"].append(record["passes"][0] | {"new_points": 0})
    path.write_text(json.dumps(record))
    rule.write_text(original)
    t.cli("check")
    t.cli("freeze", "--remote", str(t.remote), "--seen", "alarm", "--reason", "only a pass",
          expect="PLAN_INCOMPLETE")
    rule.write_text(corrected)
    t.revise("clarify rule")
    if not again:
        t.provider = "fake:tests/fake.py"
    t.measure("TOO_MUCH_DISAGREEMENT" if again else "DONE")
    assert len({c["record_id"] for c in t.log("calls")[before:] if c["role"] == "sorter_2"
                and not c["record_id"].startswith("known-")}) == 8
    if again:
        assert t.cli("next", expect="NEXT")["data"]["command"] == "report --final"
        t.cli("report", "--final")
        result = t.public()
        assert result["result"] == "too_much_disagreement"
        assert result["sorting"]["differences"] == result["sorting"]["both_answered"] == 8
        assert all(result[field] is None for field in ("gap_range", "low", "high", "probability_of_a_drop"))
        assert "erase" not in result["sorting"] and "against" not in result["sorting"]
        t.plan["sorting"]["answer"] = "main"
        del t.plan["sentences"]["too_much_disagreement"]
        t.save()
        t.cli("check")
        t.cli("freeze", "--remote", str(t.remote), "--seen", "alarm", "--reason", "try again",
              expect="STAGE_CLOSED")
    else:
        result = final(t)
        assert result["sorting"]["differences"] == 0
    assert result["status"] == "confirmatory"
    assert result["sorting"]["alarm_corrected"]


@pytest.mark.parametrize(("level", "lost", "fails", "expected"), [
    ("automatic", .25, .25, "DONE"), ("automatic", .1, 1, "TOO_MANY_LOST"),
    ("automatic", .1, .1, "HELPER_FAILED"), ("flagged", .1, 1, "DONE"),
])
def test_lost_after_sorting_and_hand_recovery(tmp_path: Path, level: str, lost: float,
                                              fails: float, expected: str) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    t.plan["checks"][0]["limit"] = lost
    t.plan["checks"][1]["limit"] = fails
    t.plan["sorting"]["level"] = level
    t.start()
    t.run()
    key = next(g["record_id"] for g in t.log("records") if g["group"] == "plain")
    provider(t, f'        if key == {key!r}: cup = None')
    t.measure(expected)
    if expected == "HELPER_FAILED":
        return
    if expected == "TOO_MANY_LOST":
        t.cli("report", "--final")
        assert t.public()["result"] == "too_many_lost"
        assert t.public()["groups"]["plain"]["lost_reasons"] == {"sorting": 1}
        return
    if level == "flagged":
        t.labels("blue", 1)
    result = final(t)
    group = result["groups"]["plain"]
    assert group["model_failed"] == 1
    assert result["sorting"]["both_answered"] == 7
    if level == "flagged":
        assert group["lost"] == 0 and group["main_wrong"] == 1 and group["readable"] == 4
        assert "Only flagged messages were checked." in result["sentence"]
    else:
        assert group["lost_reasons"] == {"sorting": 1} and group["readable"] == 3
        assert result["gap_range"] == [0, .25]


def test_two_points_named_by_one_sorter_and_copy_changes_result(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    path = t.study / t.plan["rule_check"]
    rule = json.loads(path.read_text())
    point = rule["points"][0]
    point.update(sure=False, chosen_at="2027-01-02T10:00Z")
    rule["points"].append(point | {"name": "other", "tests": ["A different message."]})
    path.write_text(json.dumps(rule))
    t.start()
    script = tmp_path / "copy.py"
    script.write_text('''
from tests.fake import reply as normal
def reply(call, attempt):
    row = normal(call, attempt)
    if call["turn"] == 2 and "Remember" not in call["messages"][0]["content"]:
        row["text"] = "Cup: red"
    return row
''')
    t.provider = f"fake:{script}"
    t.run()
    plain = [g["record_id"] for g in t.log("records") if g["group"] == "plain"]
    provider(t, f"""        if key in {plain!r}: cup = "blue"
        if role == "sorter_2": points = ["old-cup", "other"]""")
    t.measure()
    result = final(t)
    assert result["result"] == "found"
    for item in result["rule_check"]["effects"].values():
        assert item["counts"] == {"plain": 4, "note": 4}
        assert item["not_wrong"]["gap_range"] == item["wrong"]["gap_range"] == [0, 0]
        assert item["worst"]["gap_range"] == [-1, -1]
    assert result["rule_check"]["together"]["changed"] == 8
    assert result["copied_line"]["result"] == "not_found"
    assert result["copied_line"]["empty"] == {"plain": 4, "note": 0}
    assert "This result depends on a copied line." in result["sentence"]
    assert "This result depends on how unclear points of the rule were read: old-cup, other." in result["sentence"]
    text = (t.work / "public/report.md").read_text()
    assert "The trace of this point is not reliable." in text
    assert "already knew" in text and "unsure" in text
    assert t.plan["decisions"][0]["cannot_say"] in text.split("## Limits")[1].split("## Planned")[0]


def test_real_interval_uses_exact_share_before_display() -> None:
    from hypotrail.effects import assess
    study = Study(Path("studies/example-auto"))
    groups = {name: Counts(1500, 1500, 0, {}, 0, sorting={"main_wrong": wrong})
              for name, wrong in zip(study.groups, (346, 250))}
    study.plan["sorting"]["solid_from"]["mistakes_in_100"] = 3.45
    answer = study.functions.decide(study, groups, 1)
    result = assess(study, groups, [], answer)
    assert answer.decision == "found" and result["fragile_from"] == []
    assert result["condition_in_100"] == 3.4 and result["erase"]["missed"]["interval"] == 52


def test_preview_does_not_repair_or_change_a_frozen_study(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.start()
    journal = t.work / "closed" / "calls.jsonl"
    journal.write_bytes(b'{"unfinished":')
    before = {p: p.read_bytes() for p in t.work.rglob("*") if p.is_file()}
    response = t.cli("check", "--sentences")
    assert len(response["data"]["sentences"]) == 4
    assert {p: p.read_bytes() for p in t.work.rglob("*") if p.is_file()} == before


def test_alarm_has_one_correction_even_after_a_failed_known_case() -> None:
    from hypotrail.study import Run
    run = Run(1, "", 1, helper_revision=2, helper_failures=[1], alarm_revision=2)
    assert not run.helpers_available
    run.helper_revision = 3
    assert run.helpers_available and run.second_cases


def test_three_distinct_answers_without_a_rule_record(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    (t.study / t.plan.pop("rule_check")).unlink()
    t.plan["sorting"]["disagreement"]["limit"] = 0
    t.start()
    t.run()
    provider(t, '        cup = {"sorter": "red", "sorter_2": "none", "sorter_3": "blue"}[role]')
    t.measure()
    result = final(t)
    assert result["sorting"]["three_differ"] == 8
    assert result["sorting"]["differences"] == result["sorting"]["against"]["changed"] == 0
    assert all(r["model_value"] == "none" and not r["model_failed"] for r in t.log("results"))
    assert "Nobody looked for unclear points in the sorting rule." in (t.work / "public/report.md").read_text()
