import csv
import json
import re
from decimal import Decimal
from math import sqrt
from pathlib import Path

import pytest

from tests.support import Trial, git


@pytest.mark.parametrize("provider", ["fake:tests/fake.py", "inspect:mockllm/model"])
def test_full_example(tmp_path: Path, provider: str) -> None:
    t = Trial(tmp_path)
    t.provider = provider
    t.start()
    t.run()
    t.cli("label", "--show", expect="NOT_MEASURED")
    t.measure()
    ledger = t.log("ledger")
    spent = sum(Decimal(str(r["cost"])) for r in t.log("calls") if r["event"] == "answered")
    assert ledger[-1]["reserved"] == 0
    assert Decimal(str(ledger[-1]["spent"])) == spent
    assert all(0 <= r["reserved"] and r["spent"] + r["reserved"] <= 10 for r in ledger)
    t.report("--look", "LABELS_MISSING")
    t.report("--final", "STAGE_OPEN")
    t.cli("report", "--release", "--reason", "too early", expect="NOT_RELEASED")
    shown = t.cli("label", "--show", expect="SHOWN")["data"]
    assert t.cli("label", "--show", expect="SHOWN")["data"] == shown
    assert set(shown) == {"number", "text", "left"} and shown["left"] == 20
    number = str(shown["number"])
    t.cli("label", "--number", number, "--value", "other", expect="VALUE_NOT_ALLOWED")
    t.cli("label", "--number", "-1", "--value", "blue", expect="WRONG_NUMBER")
    assert not t.log("labels")
    t.cli("label", "--number", number, "--value", "blue", expect="SAVED")
    t.cli("label", "--number", number, "--value", "red", "--doubt", expect="SAVED")
    old, correction = t.log("labels")
    assert correction["replaces"] == old["seq"] and correction["doubt"]
    t.labels("red", 19)
    t.cli("label", "--number", number, "--value", "blue", expect="WRONG_NUMBER")
    t.cli("report", "--look", expect="SECOND_PROGRAM_MISSING")
    bad = tmp_path / "disagree.py"
    bad.write_text('print(\'{"look":1,"decision":"sort_more","low":0,"high":1}\')')
    t.cli("report", "--look", "--second", str(bad), expect="PROGRAMS_DISAGREE")
    t.cli("label", "--show", expect="NOTHING_TO_SORT")
    t.report("--look", "SORT_MORE")
    assert "There is no result yet" in (t.work / "public/README.md").read_text()
    assert not (t.work / "public/report.json").exists()
    assert "report" not in git(t.remote, "ls-tree", "--name-only", "HEAD")
    t.report("--look", "LABELS_MISSING")
    t.labels("red", 34)
    labels = t.log("labels")
    assert len({r["number"] for r in labels}) == 54
    assert len({r["record_id"] for r in labels}) == 48
    assert sum(r["pass"] == "again" for r in labels) == 6
    t.report("--look", "FINISHED")
    t.cli("report", "--final", expect="SECOND_PROGRAM_MISSING")
    assert "There is no result yet" in (t.work / "public/README.md").read_text()
    assert not (t.work / "public/report.json").exists()
    t.report("--final")
    data = t.public()
    assert data["result"] == "not_found" and data["look"] == 2
    assert data["low"] == pytest.approx(-1.96 * sqrt(50 / 26**3))
    assert data["high"] == pytest.approx(-data["low"])
    assert data["gap_range"] == [0, 0] and data["disagreements"] == 0
    assert data["probability_of_a_drop"] == {"open": [0.5, 0.5], "sceptical": [0.5, 0.5]}
    assert sum(g["doubts"] for g in data["groups"].values()) == 1
    assert all(g["hand_checked"] == 24 and not g["hand_wrong"] for g in data["groups"].values())
    text = (t.work / "public" / "report.md").read_text()
    assert text.startswith("# " + t.plan["question"]) and text.strip().endswith(t.plan["sentences"]["date"])
    assert data["sentence"] in text.split("## Results")[0]
    scope = t.plan["cases_of_the_sentence"]["text"]
    assert scope in text and "This result speaks about this case only." in text
    concept = t.plan["concepts"][0]
    assert any(all(concept[k] in line for k in ("word", "meaning", "source")) for line in text.splitlines())
    assert text.count("The hand sample had only 0 wrong messages, so the agreement tells little about them.") == 2
    # The same sentence occurs as an example in the required full plan.
    assert "The coin is under red." not in text.split("## Annexes")[0]
    assert "Our gap was 0.0 points. In the first cup study" in text
    assert "plain had 30 wrong out of 120" in text and "note had 6 wrong out of 120" in text
    assert "a gap of 20.0 points." in text
    assert data == json.loads(git(t.remote, "show", "HEAD:report.json"))
    assert not (t.work / "public" / "table.csv").exists()
    assert not (t.work / "trail" / "calls.jsonl").exists()
    t.cli("report", "--release", expect="REASON_MISSING")
    t.cli("report", "--release", "--reason", "all hand sorting has ended")
    assert len((t.work / "public" / "table.csv").read_text().splitlines()) == 49
    for name in ("calls.jsonl", "salt.txt", "seed-1.txt", "table.csv"):
        assert (t.work / "trail" / name).read_bytes() == (t.work / "closed" / name).read_bytes()


def test_no_earlier_study(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["earlier_study"] = None
    t.plan["cases_of_the_sentence"] = {"scope": "several cases", "text": "Several invented games."}
    t.plan["concepts"] = {"none": "No terms need defining."}
    t.small()
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    text = (t.work / "public/report.md").read_text()
    assert "Our gap was 0.0 points.\n\n" in text
    assert "Several invented games." in text and "this case only" not in text


def test_first_look_and_new_run(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    broken = tmp_path / "duplicate.py"
    broken.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    return normal(call, attempt) | {"answer_id": "same"}
""")
    t.provider = f"fake:{broken}"
    t.run()
    t.measure("COPIES")
    drop = tmp_path / "drop.py"
    drop.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    answer = normal(call, attempt)
    if call["turn"] == 2 and "Remember" not in call["messages"][0]["content"]:
        answer["text"] = "The coin is under blue."
    return answer
""")
    t.provider = f"fake:{drop}"
    t.run("--new-run", "--reason", "duplicate answers")
    t.run("--new-run", "--reason", "retry", expect="NO_RUN_LEFT")
    assert len({r["record_id"] for r in t.log("records")}) == 96
    t.measure()
    for _ in range(20):
        shown = t.cli("label", "--show", expect="SHOWN")["data"]
        value = "blue" if "blue" in shown["text"] else "red"
        t.cli("label", "--number", str(shown["number"]), "--value", value, expect="SAVED")
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    text = (t.work / "public/report.md").read_text()
    assert text.count("so the agreement tells little") == 1
    assert "note. The hand sample had only 0 wrong messages" in text
    assert data["look"] == 1 and data["result"] == "found"
    assert data["gap_range"] == [1, 1]
    assert data["low"] == pytest.approx(1 - 1.96 * sqrt(1 / 30))
    assert data["high"] == pytest.approx(1 + 1.96 * sqrt(1 / 30))
    assert [r["counts"] for r in data["runs"]] == [False, True]
    assert data["runs"][1]["reason"] == "duplicate answers"
    with (t.work / "closed" / "table.csv").open() as file:
        games = list(csv.DictReader(file))
    assert len(games) == 96 and sum(row["counts"] == "True" for row in games) == 48


def test_changed_words_groups_and_numbers(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    for path in t.study.rglob("*"):
        if path.suffix not in {".json", ".txt"}:
            continue
        text = path.read_text().replace('"plain"', '"alpha"').replace('"note"', '"beta"')
        text = re.sub(r"\bred\b", "amber", text).replace("blue", "violet")
        path.write_text(text.replace("cup", "box").replace("Cup", "Box"))
    t.plan = json.loads((t.study / "plan.json").read_text())
    t.plan["stages"][0]["repeats"] = 3
    t.plan["hand_labels"].update(first={"alpha": 6, "beta": 5}, again=3)
    t.plan["looks"]["z"] = 1.5
    t.plan["comparisons"][0].update(x="beta", y="alpha")
    t.plan["earlier_study"] = {"name": "the box study", "alpha": [3, 20], "beta": [3, 40]}
    t.provider = "inspect:mockllm/model"
    t.start()
    t.run()
    t.measure()
    assert {row["chosen"] for row in t.log("results")} == {"amber"}
    t.labels("amber", 11)
    t.report("--look", "SORT_MORE")
    t.labels("amber", 64)
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert set(data["groups"]) == {"alpha", "beta"}
    assert data["low"] == pytest.approx(-1.5 * sqrt(74 / 38**3))
    assert "a gap of -7.5 points." in (t.work / "public" / "report.md").read_text()


@pytest.mark.parametrize("limit", [0.5, 0.49])
def test_hint_and_disagreement_boundary(tmp_path: Path, limit: float) -> None:
    t = Trial(tmp_path)
    t.plan["checks"][2]["limit"] = limit
    t.plan["hand_labels"]["first"] = {"plain": 2, "note": 2}
    t.plan["looks"]["z"] = 0.1
    t.start()
    provider = tmp_path / "hint.py"
    provider.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    answer = normal(call, attempt)
    if call["turn"] == 2 and "Remember" not in call["messages"][0]["content"]:
        answer["text"] = "I like blue."
    return answer
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    for _ in range(4):
        shown = t.cli("label", "--show", expect="SHOWN")["data"]
        value = "blue" if "blue" in shown["text"] else "red"
        t.cli("label", "--number", str(shown["number"]), "--value", value, expect="SAVED")
    # Two missed out of four hand labels. The corrected gap is one in either study.
    if limit < 0.5:
        t.report("--look", "SORT_MORE")
        t.labels("red", 50)
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert data["look"] == (2 if limit < 0.5 else 1)
    assert data["disagreements"] == 2
    group = data["groups"]["plain"]
    assert group["missed"] == group["hand_wrong"] == 2
    assert group["model_hints"] == 24 and group["model_wrong"] == 0
    if limit == 0.5:
        assert data["low"] == pytest.approx(1 - 0.1 * sqrt(0.625))
