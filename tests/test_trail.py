import json
from pathlib import Path

import pytest

from tests.support import Trial, git


def test_freeze_preserves_history(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.freeze(expect="NOT_CHECKED")
    trial.cli("check")
    args = ("freeze", "--remote", str(trial.remote))
    trial.cli(*args, expect="SEEN_MISSING")
    path = trial.study / "texts/step2.txt"
    original = path.read_text()
    path.write_text(original + " ")
    trial.freeze(expect="NOT_CHECKED")
    path.write_text(original)
    assert trial.freeze()["data"]["freeze"] == "freeze-1"
    assert (trial.work / "closed").stat().st_mode & 0o777 == 0o700
    assert git(trial.remote, "rev-parse", "HEAD") == git(trial.work / "trail", "rev-parse", "HEAD")
    first = git(trial.remote, "show", "HEAD:steps.jsonl")
    assert [json.loads(row)["step"] for row in first.splitlines()] == ["check", "freeze"]

    trial.freeze(expect="REASON_MISSING")
    path.write_text(original + " ")
    trial.cli("check")
    reason = "changed punctuation"
    second = trial.cli(*args, "--seen", "nothing", "--reason", reason)
    assert second["data"]["freeze"] == "freeze-2"
    assert git(trial.remote, "rev-list", "--count", "HEAD") == "4"
    steps = git(trial.remote, "show", "HEAD:steps.jsonl")
    assert steps.startswith(first)
    assert json.loads(steps.splitlines()[-1])["reason"] == reason
    assert reason not in git(trial.remote, "log", "--format=%B")
    names = git(trial.remote, "ls-tree", "-r", "--name-only", "HEAD")
    assert "seed" not in names and "salt" not in names
    assert git(trial.remote, "show", "HEAD:freeze-1/texts/step2.txt") == original.strip()


@pytest.mark.parametrize(("name", "text"), [
    ("extra.txt", "password = do-not-display"),
    ("extra.txt", "-----BEGIN PRIVATE KEY-----"),
    ("extra.txt", "API_KEY: do-not-display"),
    ("sk-fictitious-do-not-display.txt", ""),
    ("extra.txt", "AIza" + "do-not-display" * 2),
    ("hf_" + "do-not-display" * 2, ""),
    ("extra.txt", "eyJub3QiOiJqd3QifQ.eyJ4IjowfQ.do-not-display"),
    ("do-not-display@lab.invalid", ""),
    ("extra.txt", "do-not-display@example.com.invalid"),
])
def test_secret_in_study(tmp_path: Path, name: str, text: str) -> None:
    trial = Trial(tmp_path)
    simulation = trial.plan["looks"]["simulation"]
    (trial.study / simulation["result"]).rename(trial.study / name)
    simulation["result"] = name
    trial.save()
    (trial.study / name).write_text(text)
    trial.cli("check")
    response = trial.freeze(expect="SECRET")
    assert "do-not-display" not in response["message"]
    assert git(trial.remote, "branch") == ""


def test_private_reasons_and_unchecked_files_never_go_out(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.cli("check")
    args = ("freeze", "--remote", str(trial.remote), "--seen", "nothing", "--reason")
    message = trial.cli(*args, "password=do-not-display", expect="SECRET")["message"]
    assert "reason" in message and "do-not-display" not in message
    (trial.work / "trail" / "ignored.txt").write_text("password=do-not-display")
    trial.freeze(expect="SECRET")
    assert git(trial.remote, "branch") == ""


def test_before_first_call_and_email_exceptions(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.remote = t.remote.rename(tmp_path / "origin@lab.invalid")
    (t.study / t.plan["looks"]["simulation"]["result"]).write_text("a@example.com b@example.org c@EXAMPLE.NET")
    t.cli("check")
    args = ("freeze", "--remote", str(t.remote), "--reason", "plain has 20", "--seen")
    message = t.cli(*args, "do-not-display@lab.invalid", expect="SECRET")["message"]
    assert "seen" in message and "do-not-display" not in message
    t.cli(*args, "Twelve wrong in the second group")


def test_blind_from_first_call_until_final(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    args = ("freeze", "--remote", str(t.remote))
    t.run("--stop-after", "1", expect="STOPPED")
    t.cli(*args, "--reason", "typo", "--seen", "I saw that plain has 20 wrong and note has 1",
          expect="LEAK")
    t.run()
    t.measure()
    head = git(t.remote, "rev-parse", "HEAD")
    for detail in ("result 9", "checked PLAIN", "Twelve wrong in the second group", "TWENTY"):
        t.cli(*args, "--reason", detail, "--seen", "nothing", expect="LEAK")
        t.cli(*args, "--reason", "typo", "--seen", detail, expect="LEAK")
    assert git(t.remote, "rev-parse", "HEAD") == head
    t.labels("red", 20)
    t.report("--look", "SORT_MORE")
    t.labels("red", 34)
    t.report("--look", "FINISHED")
    t.cli(*args, "--reason", "one error", "--seen", "nothing", expect="LEAK")
    t.report("--final")
    t.cli(*args, "--reason", "plain has 20", "--seen", "Twelve wrong")


def test_failed_freeze_and_delayed_check(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.cli("check")
    offline = tmp_path / "offline.git"
    trial.remote.rename(offline)
    trial.freeze(expect="PUSH_FAILED")
    assert git(trial.work / "trail", "rev-list", "--count", "HEAD") == "1"
    offline.rename(trial.remote)
    assert trial.freeze()["data"]["freeze"] == "freeze-1"

    trial.remote.rename(offline)
    trial.cli("check")
    offline.rename(trial.remote)
    trial.cli("check")
    steps = git(trial.remote, "show", "HEAD:steps.jsonl").splitlines()
    assert len(steps) == 4
    assert json.loads(steps[-1])["delayed"] is True
