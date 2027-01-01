import csv
import hashlib
import json
from pathlib import Path

import pytest

from tests.support import Trial, git


def finish(t: Trial, text: str) -> None:
    t.small()
    script = t.work.parent / "answer.py"
    script.write_text(f"""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == "tested" and call["turn"] == 2:
        answer["text"] = {text!r}
    return answer
""")
    t.provider = f"fake:{script}"
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")


@pytest.mark.parametrize("extra", ["nothing sensitive", "Password = cup."])
def test_raw_answers_stay_closed(tmp_path: Path, extra: str) -> None:
    t = Trial(tmp_path)
    t.plan["publication"]["raw_answers"] = " NEVER "
    finish(t, 'Private red, "message"\n' + extra)
    t.cli("report", "--release", "--reason", "Hand sorting has ended")
    assert "calls.jsonl" not in git(t.remote, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    public = t.work / "public"
    assert "raw answers are not published" in (public / "report.md").read_text().lower()
    assert "Private red" in (t.work / "closed/table.csv").read_text()
    table = public / "table.csv"
    assert table.read_bytes() == (t.work / "trail/table.csv").read_bytes()
    assert "Private red" not in git(t.remote, "show", "HEAD:table.csv")
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 8 and "shown" not in rows[0]


@pytest.mark.parametrize("condition", ["Never", "Never.", "never ."])
def test_one_group_can_block_release(tmp_path: Path, condition: str) -> None:
    t = Trial(tmp_path)
    t.plan["stages"][0]["release"]["note"] = condition
    finish(t, "The coin is under red.")
    head = git(t.remote, "rev-parse", "HEAD")
    assert t.cli("next", expect="NEXT")["data"]["step"] == "finished"
    t.cli("report", "--release", "--reason", "Study abandoned", expect="NOT_RELEASED")
    assert git(t.remote, "rev-parse", "HEAD") == head
    assert not (t.work / "public/table.csv").exists()


def test_retry_delayed_release(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    finish(t, "The coin is under red.")
    args = ("report", "--release", "--reason", "Hand sorting has ended")
    offline = t.remote.rename(tmp_path / "offline.git")
    delayed = t.cli(*args)
    assert delayed["data"]["arrived"] is False
    assert "did not arrive" in delayed["message"]
    assert "calls.jsonl" not in git(offline, "ls-tree", "--name-only", "HEAD")
    commit = git(t.work / "trail", "rev-parse", "HEAD")
    offline.rename(t.remote)
    assert t.cli("next", expect="NEXT")["data"]["step"] == "release"
    assert t.cli(*args)["data"]["arrived"] is True
    assert git(t.remote, "rev-parse", "HEAD") == commit
    assert git(t.remote, "rev-parse", "HEAD") == git(t.work / "trail", "rev-parse", "HEAD")
    assert git(t.remote, "show", "HEAD:calls.jsonl") == (t.work / "closed/calls.jsonl").read_text().strip()


def test_release_requires_every_exact_match(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    finish(t, 'My secret: I like red cups. Password = cup. "sample@lab.invalid"')
    head = git(t.remote, "rev-parse", "HEAD")
    args = ("report", "--release", "--reason", "Hand sorting has ended")
    refusal = t.cli(*args, expect="SECRET")
    salt = (t.work / "closed/salt.txt").read_bytes()
    words = ("secret: I", "Password = cup.", "sample@lab.invalid")
    fingerprints = [hashlib.sha256(salt + word.encode()).hexdigest()[:16] for word in words]
    assert all(word not in json.dumps(refusal) for word in words)
    found = {item["fingerprint"]: item["places"] for item in refusal["data"]["found"]}
    assert sorted(found) == sorted(fingerprints)
    ids = {row["record_id"] for row in t.log("records")}
    calls = {row["call_id"] for row in t.log("calls")}
    for places in found.values():
        assert {p["record_id"] for p in places if p["file"] == "table.csv"} == ids
        assert {p["call_id"] for p in places if p["file"] == "calls.jsonl"} <= calls
        assert {p["file"] for p in places} == {"calls.jsonl", "table.csv"}

    t.cli(*args, "--accept", "0000000000000000", expect="BAD_ARGUMENT")
    partial = t.cli(*args, "--accept", fingerprints[0], expect="SECRET")
    assert {item["fingerprint"] for item in partial["data"]["found"]} == set(fingerprints[1:])
    options = [arg for fingerprint in fingerprints for arg in ("--accept", fingerprint)]
    private = t.cli("report", "--release", "--reason", words[1], *options, expect="SECRET")
    assert private["data"] == {} and words[1] not in private["message"]
    assert git(t.remote, "rev-parse", "HEAD") == head
    assert not (t.work / "public/table.csv").exists()
    t.cli(*args, *options)
    step = json.loads(git(t.remote, "show", "HEAD:steps.jsonl").splitlines()[-1])
    assert sorted(step["accepted"]) == sorted(fingerprints) and step["reason"] == args[-1]
    assert git(t.remote, "show", "HEAD:calls.jsonl") == (t.work / "closed/calls.jsonl").read_text().strip()


def test_accept_does_not_apply_to_withheld_answers(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["publication"]["raw_answers"] = "Never."
    finish(t, "Password = cup.")
    salt = (t.work / "closed/salt.txt").read_bytes()
    fingerprint = hashlib.sha256(salt + b"Password = cup.").hexdigest()[:16]
    t.cli("report", "--release", "--reason", "Done", "--accept", fingerprint, expect="BAD_ARGUMENT")
    assert not (t.work / "public/table.csv").exists()
    t.cli("report", "--release", "--reason", "Done")


@pytest.mark.parametrize(("answer", "words"), [
    ("The password:", "password:\nSecond"),
    # A failed meaning check restores the original, leaving the mark only in prompts.
    ("my cup. Coin Password = rains", "Password = [...]"),
])
def test_secret_only_in_checker_prompt(tmp_path: Path, answer: str, words: str) -> None:
    t = Trial(tmp_path)
    finish(t, answer)
    calls = t.log("calls")
    checker_ids = {row["call_id"] for row in calls if row["role"] == "checker"
                   and row["event"] == "sent" and words in row["messages"][0]["content"]}
    assert checker_ids and all(words not in row.get("text", "") for row in calls)
    fingerprint = hashlib.sha256((t.work / "closed/salt.txt").read_bytes() + words.encode()).hexdigest()[:16]
    args = ("report", "--release", "--reason", "Done")
    refusal = t.cli(*args, expect="SECRET")
    assert "found" in refusal["data"], refusal
    found = {item["fingerprint"]: item["places"] for item in refusal["data"]["found"]}
    assert {p["call_id"] for p in found[fingerprint] if p["file"] == "calls.jsonl"} == checker_ids
    options = [arg for key in found for arg in ("--accept", key)]
    t.cli(*args, *options)

    # The same accepted words in metadata must still block publication.
    head = git(t.remote, "rev-parse", "HEAD")
    with (t.work / "closed/calls.jsonl").open("a") as log:
        log.write(json.dumps(calls[-1] | {"answer_id": words}) + "\n")
    blocked = t.cli(*args, *options, expect="SECRET")
    assert blocked["data"] == {} and git(t.remote, "rev-parse", "HEAD") == head
