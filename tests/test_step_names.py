from pathlib import Path

import pytest

from tests.support import Trial, git


@pytest.mark.parametrize("name", [
    "7-reader", "-reader", "plan", "open-fields", "check", "freeze", "push", "run", "pending",
    "repair", "measure", "label", "look", "final-report", "release", "finished",
])
def test_invalid_hand_step_name(tmp_path: Path, name: str) -> None:
    t = Trial(tmp_path, guided=True)
    t.plan["by_hand"][0]["name"] = name
    t.save()
    assert name in t.cli("check", expect="PLAN_INCOMPLETE")["message"]


@pytest.mark.parametrize("command", ["check", "next"])
def test_secret_step_cannot_poison_later_checks(tmp_path: Path, command: str) -> None:
    t = Trial(tmp_path, guided=True)
    name = "sk-abcdefgh12345"
    step = t.plan["by_hand"][0]
    step["name"] = name
    t.save()
    args = ("check",) if command == "check" else ("next", "--done", name, "--note", "Read the claim")
    assert name not in t.cli(*args, expect="SECRET")["message"]
    assert not t.log("proofs")
    step["name"] = "read-scope"
    t.save()
    t.cli("check")
    t.cli("next", "--done", "read-scope", "--note", "Reviewed the claim", expect="SAVED")
    t.freeze()
    assert name not in git(t.remote, "show", "HEAD:steps.jsonl")


@pytest.mark.parametrize(("name", "note", "code"), [
    ("plain-7-wrong", "Reviewed the sample", "LEAK"),
    ("sample", "Seven wrong", "LEAK"),
    ("sample", "Password = hidden", "SECRET"),
])
def test_proof_privacy_while_sorting(tmp_path: Path, name: str, note: str, code: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.plan["by_hand"] = [dict(name=name, before="report --look", do="Review the sample.",
                              files=["plan:hand_labels"], proof={"kind": "word"})]
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    message = t.cli("next", "--done", name, "--note", note, expect=code)["message"]
    if name == "sample":
        assert "--note" in message and "--seen" not in message
    assert not t.log("proofs")


def test_plan_with_unpaired_surrogate(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["cases_of_the_sentence"]["text"] = "\ud800"
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")
