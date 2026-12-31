import csv
import json
from decimal import Decimal
from math import sqrt
from pathlib import Path

import pytest

from tests.support import Trial
from tests.test_trail import git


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
    assert not (t.work / "public").exists()
    assert "report" not in git(t.remote, "ls-tree", "--name-only", "HEAD")
    t.report("--look", "LABELS_MISSING")
    t.labels("red", 34)
    labels = t.log("labels")
    assert len({r["number"] for r in labels}) == 54
    assert len({r["record_id"] for r in labels}) == 48
    assert sum(r["pass"] == "again" for r in labels) == 6
    t.report("--look", "FINISHED")
    t.cli("report", "--final", expect="SECOND_PROGRAM_MISSING")
    assert not (t.work / "public").exists()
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
    assert text.startswith(data["sentence"]) and text.strip().endswith(t.plan["sentences"]["date"])
    assert "The coin is under red." not in text
    assert data == json.loads(git(t.remote, "show", "HEAD:report.json"))
    assert not (t.work / "public" / "table.csv").exists()
    assert not (t.work / "trail" / "calls.jsonl").exists()
    t.cli("report", "--release", expect="REASON_MISSING")
    t.cli("report", "--release", "--reason", "all hand sorting has ended")
    assert len((t.work / "public" / "table.csv").read_text().splitlines()) == 49
    for name in ("calls.jsonl", "salt.txt", "seed-1.txt", "table.csv"):
        assert (t.work / "trail" / name).read_bytes() == (t.work / "closed" / name).read_bytes()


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
    assert data["look"] == 1 and data["result"] == "found"
    assert data["gap_range"] == [1, 1]
    assert data["low"] == pytest.approx(1 - 1.96 * sqrt(1 / 30))
    assert data["high"] == pytest.approx(1 + 1.96 * sqrt(1 / 30))
    assert [r["counts"] for r in data["runs"]] == [False, True]
    assert data["runs"][1]["reason"] == "duplicate answers"
    with (t.work / "closed" / "table.csv").open() as file:
        games = list(csv.DictReader(file))
    assert len(games) == 96 and sum(row["counts"] == "True" for row in games) == 48
