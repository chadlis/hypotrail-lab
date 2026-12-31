import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support import Trial, git


def word(name: str, before: str) -> dict[str, Any]:
    return dict(name=name, do=f"Review the {name}.", before=before,
                files=["plan:prediction.text"], proof={"kind": "word"})


@pytest.mark.parametrize("field", ["runs.5.number", "freezes.0.number", "earlier_results.0.low", "by_hand.0.tries"])
def test_value_proof_rejects_history_fields(tmp_path: Path, field: str) -> None:
    t = Trial(tmp_path, guided=True)
    step = t.plan["by_hand"][-1]
    step["proof"]["field"] = field
    t.save()
    assert step["name"] in t.cli("check", expect="PLAN_INCOMPLETE")["message"]


def test_only_changed_proofs_reopen(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    step = word("instructions", "freeze")
    step["files"].append("texts/step2.txt")
    other = word("design", "freeze")
    other["files"] = ["plan:question"]
    t.plan["by_hand"] = [step, other]
    t.save()
    t.cli("check")
    blocked = t.freeze("STEP_MISSING")["message"]
    for item in (step, other):
        assert item["name"] in blocked and item["do"] in blocked
    assert git(t.remote, "branch") == ""

    done = ("next", "--done", "instructions")
    t.cli("next", "--done", "absent", "--note", "read", expect="BAD_ARGUMENT")
    t.cli(*done, "--value", "yes", expect="BAD_ARGUMENT")
    t.cli(*done, expect="REASON_MISSING")
    t.cli(*done, "--note", "password = do-not-display", expect="SECRET")
    t.plan["looks"]["number"] = 3
    t.save()
    t.cli(*done, "--note", "Read both pages", expect="NOT_BUILT")
    t.plan["looks"]["number"] = 2
    t.save()
    assert not t.log("proofs")
    t.cli(*done, "--note", "Read both pages", expect="SAVED")
    t.cli("next", "--done", "design", "--note", "Read the question", expect="SAVED")
    original = t.log("proofs")

    for change in ("file", "field", "step"):
        if change == "file":
            path = t.study / "texts/step2.txt"
            path.write_text(path.read_text() + "\n")
        elif change == "field":
            t.plan["prediction"]["text"] = "A smaller share."
        else:
            step["do"] = "Read the revised instructions."
        t.save()
        t.cli("check")
        message = t.freeze("STEP_MISSING")["message"]
        assert step["do"] in message and other["name"] not in message
        t.cli(*done, "--note", f"Reviewed the {change}", expect="SAVED")

    t.plan["already_seen"] = "An unrelated change."
    t.save()
    t.cli("check")
    t.freeze()
    proofs = t.log("proofs")
    assert proofs[:2] == original and len(proofs) == 5
    stamps = [r["fingerprints"] for r in proofs if r["step"] == "instructions"]
    assert len({json.dumps(s, sort_keys=True) for s in stamps}) == 4


def test_resume_requires_proof_for_a_changed_input(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.plan["by_hand"] = [word("prediction", "run")]
    t.start()
    done = ("next", "--done", "prediction", "--note", "Read the forecast")
    t.cli(*done, expect="SAVED")
    t.run("--stop-after", "1", expect="STOPPED")
    t.run("--stop-after", "1", expect="STOPPED")
    t.plan["prediction"]["text"] = "No difference."
    t.revise("correct wording")
    calls = t.log("calls")
    t.run(expect="STEP_MISSING")
    assert t.log("calls") == calls
    t.cli(*done, expect="SAVED")
    t.run()


def answer_examples(t: Trial) -> None:
    show = ("next", "--show", "practice")
    done = ("next", "--done", "practice", "--number")
    t.cli(*done, "1", "--value", "yes", expect="WRONG_NUMBER")
    for left in (2, 1):
        shown = t.cli(*show, expect="SHOWN")["data"]
        assert set(shown) == {"number", "text", "left"} and shown["left"] == left
        assert t.cli(*show, expect="SHOWN")["data"] == shown
        number = str(shown["number"])
        if left == 2:
            t.cli(*done, "-1", "--value", "yes", expect="WRONG_NUMBER")
            t.cli(*done, number, "--value", "other", expect="VALUE_NOT_ALLOWED")
            assert not t.log("proofs")
        saved = t.cli(*done, number, "--value", "yes", expect="SAVED")["data"]
        expected = "yes" if shown["text"] == "A" else "no"
        assert saved["expected"] == expected and saved["reason"] == f"Reason for {shown['text']}"
        if left == 2:
            t.cli(*done, number, "--value", "no", expect="WRONG_NUMBER")
            t.run(expect="STEP_MISSING")
    t.cli(*show, expect="NOTHING_TO_SORT")
    assert [r["value"] for r in t.log("proofs")] == ["yes", "yes"]


def test_steps_block_each_command_and_publish_the_summary(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    cases = [dict(text=text, expected=value, reason=f"Reason for {text}")
             for text, value in (("A", "yes"), ("B", "no"))]
    (t.study / "practice.json").write_text(json.dumps(cases))
    practice = dict(name="practice", do="Sort the examples.", before="run", files=["practice.json"],
                    proof=dict(kind="examples", file="practice.json", values=["yes", "no"]))
    gap = dict(name="gap", do="Calculate the lower gap.", before="report --release",
               files=["plan:comparisons.0.x"], proof=dict(kind="value", field="gap_range.0", tolerance=0.125))
    t.plan["by_hand"] = [practice, word("reader", "measure"), word("sample", "report --look"),
                         word("summary", "report --final"), gap]
    t.start()
    t.cli("next", "--done", "gap", "--value", "1", expect="STEP_NOT_READY")
    t.run(expect="STEP_MISSING")
    answer_examples(t)
    assert not t.log("calls") and not t.log("ledger")
    t.run()
    calls = t.log("calls")
    head = git(t.remote, "rev-parse", "HEAD")
    t.measure(expect="STEP_MISSING")
    assert t.log("calls") == calls
    reader = ("next", "--done", "reader", "--note")
    t.cli(*reader, "Twelve wrong", expect="LEAK")
    t.cli(*reader, "Read the parser", expect="SAVED")
    assert git(t.remote, "rev-parse", "HEAD") == head
    t.measure()
    assert "Read the parser" in git(t.remote, "show", "HEAD:steps.jsonl").splitlines()[-1]
    t.labels("red", 4)
    t.report("--look", "STEP_MISSING")
    t.cli("next", "--done", "sample", "--note", "Reviewed the draw", expect="SAVED")
    t.report("--look", "SORT_MORE")
    t.labels("blue", 1, "SHOWN")
    t.labels("red", 5)
    t.report("--look", "FINISHED")
    t.report("--final", "STEP_MISSING")
    public = t.work / "public"
    assert not (public / "report.json").exists()
    t.cli("next", "--done", "summary", "--note", "Reviewed the results", expect="SAVED")
    t.report("--final")

    steps = t.public()["by_hand"]
    assert [s["name"] for s in steps] == ["practice", "reader", "sample", "summary"]
    assert steps[0]["answers"] == 2 and steps[0]["as_expected"] == 1
    text = (public / "report.md").read_text()
    assert "practice: the author answered 2 examples before seeing the answers, 1 as expected." in text
    assert "reader: the author said it was done, on " in text
    check_release(t, steps)


def check_release(t: Trial, steps: list[dict[str, Any]]) -> None:
    public = t.work / "public"
    calculate = ("next", "--done", "gap", "--value")
    release = ("report", "--release", "--reason", "Sorting ended")
    t.cli(*release, expect="STEP_MISSING")
    # One wrong hand label among four games in its group. The other group has none.
    key = t.log("labels")[4]["record_id"]
    group = next(r["group"] for r in t.log("records") if r["record_id"] == key)
    lower = 0.25 if group == "plain" else -0.25
    # Editing the public copy must not change the answer to the proof.
    edited = t.public()
    edited["gap_range"][0] = 1
    (public / "report.json").write_text(json.dumps(edited))
    assert "0.25" not in t.cli(*calculate, "1", expect="VALUE_DIFFERS")["message"]
    t.cli(*release, expect="STEP_MISSING")
    assert not (public / "by_hand.json").exists()
    t.cli(*calculate, str(lower + 0.125), expect="SAVED")
    t.cli(*release)
    released = json.loads((public / "by_hand.json").read_text())
    assert released == json.loads(git(t.remote, "show", "HEAD:by_hand.json"))
    assert released[:-1] == steps
    assert released[-1]["name"] == "gap" and released[-1]["tries"] == 2
    assert all({"name", "kind", "time"} <= s.keys() for s in released)
    proofs = t.log("proofs")
    assert [r["seq"] for r in proofs] == list(range(1, 8))
    assert all(datetime.fromisoformat(r["time"]).utcoffset() == timedelta(0) for r in proofs)
    assert all(r["fingerprints"] for r in proofs)
    assert [float(r["value"]) for r in proofs if r["kind"] == "value"] == [1, lower + 0.125]


def test_changed_practice_reopens_without_losing_answers(tmp_path: Path) -> None:
    t = Trial(tmp_path, guided=True)
    practice = t.plan["by_hand"][1]
    practice.update(before="freeze", files=["texts/rule.txt"])
    t.plan["by_hand"] = [practice]
    t.save()
    t.cli("check")
    shown = t.cli("next", "--show", "practice", expect="SHOWN")["data"]
    t.cli("next", "--done", "practice", "--number", str(shown["number"]), "--value", "none", expect="SAVED")
    path = t.work / "closed/proofs.jsonl"
    original = path.read_bytes()
    with path.open("ab") as journal:
        journal.write(b'{"seq":2')
    assert t.cli("next", expect="NEXT")["data"]["left"] == 1
    assert path.read_bytes() == original
    examples = t.study / practice["proof"]["file"]
    examples.write_text(examples.read_text().replace("Both cups", "All cups"))
    t.cli("check")
    assert t.cli("next", expect="NEXT")["data"]["left"] == 2
    assert path.read_bytes() == original
