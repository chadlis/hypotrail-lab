import json
from pathlib import Path
from typing import Any

from tests.support import Trial, git


def word(name: str, before: str) -> dict[str, Any]:
    return dict(name=name, do=f"Review the {name}.", before=before,
                files=["plan:prediction.text"], proof={"kind": "word"})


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
