from pathlib import Path

import pytest

from tests.support import Trial


def interrupted(tmp_path: Path, command: str, tries: int = 3) -> Trial:
    t = Trial(tmp_path)
    t.small()
    t.plan["models"]["tested"]["tries"] = tries
    t.start()
    if command == "measure":
        t.run()
    script = tmp_path / "offline.py"
    script.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    if call["turn"] == 1 and attempt == 1:
        return {"status": "unknown"}
    return normal(call, attempt)
""")
    t.cli(command, "--provider", f"fake:{script}", expect="PENDING")
    return t


@pytest.mark.parametrize("command", ["run", "measure"])
def test_author_controls_give_up(tmp_path: Path, command: str) -> None:
    t = interrupted(tmp_path, command)
    before = t.log("calls"), t.log("ledger")
    args = [command, "--provider", t.provider, "--give-up"]
    t.cli(*args, expect="REASON_MISSING")
    t.cli(*args, "--reason", "plain", expect="LEAK")
    t.cli(*args, "--reason", "sk-abcdefgh12345", expect="SECRET")
    assert before == (t.log("calls"), t.log("ledger"))
    suggestion = t.cli("next", expect="NEXT")
    step = suggestion["data"]
    assert step["owner"] == "together" and step["command"] == command
    assert f"{command} --give-up --reason" in suggestion["message"] + " ".join(step["blocks"])
    t.cli(*args, "--reason", "connection dropped")
    abandoned = [r for r in t.log("calls") if r["event"] == "given_up"]
    assert len(abandoned) == (8 if command == "run" else 1)
    assert all(r["reason"] == "connection dropped" for r in abandoned)
    t.cli(*args, "--reason", "connection dropped", expect="NOTHING_PENDING")


def test_lookup_before_giving_up_and_charge_only_unknown_calls(tmp_path: Path) -> None:
    t = interrupted(tmp_path, "run")
    script = tmp_path / "lookup.py"
    script.write_text("""
from tests.fake import reply
lookups = 0

def lookup(call, attempt):
    global lookups
    lookups += 1
    if lookups == 8:
        return reply(call, attempt)
    return {"status": "unknown"}
""")
    t.provider = f"fake:{script}"
    t.run("--give-up", "--reason", "lost connection")
    calls = t.log("calls")
    sent = [r for r in calls if r["event"] == "sent" and r["turn"] == 1 and r["attempt"] == 1]
    abandoned = [r for r in calls if r["event"] == "given_up"]
    assert len(abandoned) == len(sent) - 1 == 7
    for initial, event in zip(sent[:-1], abandoned):
        key = initial["call_id"]
        maximum = (len(initial["messages"][0]["content"].encode()) + 200 + 500 * 2) / 1_000_000
        assert event["call_id"] == key and event["reason"] == "lost connection" and event["attempt"] == 1
        assert [r["attempt"] for r in calls if r["call_id"] == key and r["event"] == "sent"] == [1, 2]
        payments = [r["amount"] for r in t.log("ledger") if r["call_id"] == key and r["event"] == "spend"]
        assert payments == [maximum, 0.000017]
    assert not (t.work / "public/report.json").exists()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert data["given_up"] == 7 and data["give_up_reasons"] == ["lost connection"]
    report = (t.work / "public/report.md").read_text()
    assert "7 calls" in report and "lost connection" in report


def test_last_try_and_interrupted_spend(tmp_path: Path) -> None:
    t = interrupted(tmp_path, "run", tries=1)
    t.run("--give-up", "--reason", "timeout")
    assert [r["event"] for r in t.log("calls")].count("sent") == 8
    ledger = t.work / "closed/ledger.jsonl"
    before = t.log("ledger")
    index = max(i for i, row in enumerate(before) if row["event"] == "spend")
    ledger.write_bytes(b"".join(ledger.read_bytes().splitlines(keepends=True)[:index]))
    t.measure("TOO_MANY_LOST")
    recovered = [r for r in t.log("ledger") if r["event"] == "spend"]
    assert recovered == [r for r in before if r["event"] == "spend"]
    t.report("--final")
    assert t.public()["given_up"] == 8
