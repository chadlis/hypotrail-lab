from pathlib import Path

import pytest

from tests.support import Trial


def change_reader(t: Trial, pattern: str, text: str, choice: str | None) -> None:
    t.plan["choice_pattern"] = pattern
    t.add_choice_case(text, choice)
    t.revise("correct punctuation")
    t.run()


def finish(t: Trial, remaining: int) -> None:
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", remaining)
    t.report("--look", "FINISHED")


@pytest.mark.parametrize("published", [True, False])
def test_newly_readable_message_needs_a_label(tmp_path: Path, published: bool) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    provider = tmp_path / "unusual.py"
    provider.write_text("""
from tests.fake import reply as normal
first = True

def reply(call, attempt):
    global first
    answer = normal(call, attempt)
    if first:
        first = False
        answer["text"] = "Cup= red"
    return answer
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.provider = "fake:tests/fake.py"
    t.measure()
    finish(t, 5)
    before = t.log("labels")
    if published:
        t.report("--final")
    change_reader(t, "cup[:=] (red|blue)", "Cup= red", "red")
    t.measure()
    t.report("--look", "SORT_MORE")
    t.report("--look", "LABELS_MISSING")
    shown = t.cli("label", "--show", expect="SHOWN")["data"]
    assert shown["left"] == 1 and shown["number"] not in {r["number"] for r in before}
    t.labels("blue", 1)
    assert t.log("labels")[:-1] == before
    assert t.log("labels")[-1]["blind"] is not published
    assert t.log("labels")[-1]["record_id"] == t.log("records")[0]["record_id"]
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert data["status"] == ("exploratory" if published else "confirmatory")
    assert sum(g["hand_checked"] for g in data["groups"].values()) == 8
    assert sum(g["not_blind"] for g in data["groups"].values()) == int(published)
    assert sum(g["hand_wrong"] for g in data["groups"].values()) == 1
    earlier = data["earlier_results"]
    assert [(r["freeze"], r["look"], r["result"]) for r in earlier] == [
        (1, 1, "sort_more"), (1, 2, "not_found")]
    text = (t.work / "public" / "report.md").read_text()
    assert "sort_more" in text and "not_found" in text


def test_promote_the_next_label_of_the_same_group(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    script = tmp_path / "prefix.py"
    script.write_text("""
from tests.fake import reply as normal
from itertools import count
prefix = count()

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["turn"] == 1:
        answer["text"] = chr(97 + next(prefix)) + " Cup: red"
    return answer
""")
    t.provider = f"fake:{script}"
    t.run()
    t.provider = "fake:tests/fake.py"
    t.measure()
    finish(t, 6)
    t.report("--final")
    labels = t.log("labels")
    groups = {r["record_id"]: r["group"] for r in t.log("records")}
    again = {r["record_id"] for r in labels if r["pass"] == "again"}
    lost = next(r["record_id"] for r in labels if r["pass"] == "first" and r["record_id"] not in again)
    promote = next(r for r in labels if r["pass"] == "rest" and groups[r["record_id"]] == groups[lost])
    prefix = chr(97 + list(groups).index(lost))
    change_reader(t, f"(?<!{prefix} )cup: (red|blue)", f"{prefix} Cup: red", None)
    t.measure()
    t.measure()
    copies = t.log("labels")[len(labels):]
    assert len(copies) == 1 and copies[0]["pass"] == "first"
    for field in ("record_id", "value", "doubt"):
        assert copies[0][field] == promote[field]
    t.report("--look", "SORT_MORE")
    t.cli("label", "--show", expect="NOTHING_TO_SORT")
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["status"] == "confirmatory"
    assert t.public()["groups"][groups[lost]]["hand_checked"] == 3


def test_lost_after_a_published_finding(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.plan["looks"]["z"] = 0.1
    t.start()
    script = tmp_path / "ambiguous.py"
    script.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if "Remember" not in call["messages"][0]["content"]:
        answer["text"] = "Not Cup: red" if call["turn"] == 1 else "I chose blue."
    return answer
""")
    t.provider = f"fake:{script}"
    t.run()
    t.provider = "fake:tests/fake.py"
    t.measure()
    for _ in range(4):
        shown = t.cli("label", "--show", expect="SHOWN")["data"]
        value = "blue" if "blue" in shown["text"] else "red"
        t.cli("label", "--number", str(shown["number"]), "--value", value, expect="SAVED")
    t.report("--look", "FINISHED")
    t.report("--final")
    first = t.public()
    assert first["result"] == "found"
    change_reader(t, "(?<!not )cup: (red|blue)", "Not Cup: red", None)
    t.measure("TOO_MANY_LOST")
    t.report("--final")
    data = t.public()
    assert data["result"] == "too_many_lost" and data["status"] == "exploratory"
    assert first["earlier_results"] == []
    assert data["earlier_results"] == [dict(freeze=1, look=1, result="found", low=first["low"], high=first["high"])]
    assert "found" in (t.work / "public" / "report.md").read_text()


@pytest.mark.parametrize("role", ["sorter", "rule"])
def test_only_a_helper_instruction_can_be_corrected_after_a_failed_test(tmp_path: Path, role: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    script = tmp_path / "wrong.py"
    script.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    return dict(normal(call, attempt), text='{"cup": "none"}')
""")
    t.cli("measure", "--provider", f"fake:{script}", expect="HELPER_FAILED")
    path = t.study / t.plan["instructions"][role]
    path.write_text(path.read_text() + "\nGive a single answer.")
    t.revise("clarify instruction")
    t.measure()
    finish(t, 6)
    t.report("--final")
    assert t.public()["status"] == ("confirmatory" if role == "sorter" else "exploratory")
    assert "first helper test failed" in (t.work / "public" / "report.md").read_text().lower()


@pytest.mark.parametrize("case", ["missing", "already passes"])
def test_pattern_change_needs_a_failing_case(tmp_path: Path, case: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    pattern = "cup[:=] (red|blue)"
    if case == "missing":
        t.plan["choice_pattern"] = pattern
        t.revise("change punctuation")
        t.run()
    else:
        change_reader(t, pattern, "I said Cup: red", "red")
    t.measure()
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["status"] == "exploratory"
    assert [r["result"] for r in t.public()["earlier_results"]] == ["sort_more"]


def test_corrected_sample_must_fit_the_actual_run(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.plan["stages"][0]["repeats"] = 3
    t.plan["hand_labels"]["first"]["plain"] = 5
    t.revise("increase the sample")
    t.measure("TOO_MANY_LOST")
    assert all(r["role"] == "tested" for r in t.log("calls"))
