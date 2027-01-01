from pathlib import Path

from tests.support import Trial


def test_cut_answer_keeps_sent_pending_until_lookup(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    closed = t.work / "closed"
    calls = closed / "calls.jsonl"
    lines = calls.read_bytes().splitlines(keepends=True)
    # Interrupt the second answer before its spend and release.
    sent = b"".join(lines[:3])
    calls.write_bytes(sent + lines[3][:45])
    ledger = closed / "ledger.jsonl"
    entries = t.log("ledger")
    last_spend = max(i for i, row in enumerate(entries) if row["event"] == "spend")
    ledger.write_bytes(b"".join(ledger.read_bytes().splitlines(keepends=True)[:last_spend]))
    t.run(expect="PENDING")
    assert calls.read_bytes() == sent
    transport = tmp_path / "lookup.py"
    transport.write_text("from tests.fake import reply, reply as lookup\n")
    t.provider = f"fake:{transport}"
    t.run()
    events = t.log("calls")
    assert calls.read_bytes().startswith(sent)
    assert events[3]["event"] == "answered" and events[3]["call_id"] == events[2]["call_id"]
    assert len(events) == 192
    assert t.log("ledger")[-1]["spent"] == 0.001632


def test_cut_spend_does_not_repeat_or_lose_an_answer(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    ledger = t.work / "closed" / "ledger.jsonl"
    lines = ledger.read_bytes().splitlines(keepends=True)
    index = max(i for i, row in enumerate(t.log("ledger")) if row["event"] == "spend")
    ledger.write_bytes(b"".join(lines[:index]) + lines[index][:30])
    t.run()
    assert len(t.log("calls")) == 192
    assert t.log("ledger")[-1]["spent"] == 0.001632
    assert ledger.read_bytes().startswith(b"".join(lines[:index + 1]))


def test_repair_only_incomplete_json_at_end(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run()
    t.measure()
    closed = t.work / "closed"
    results = closed / "results.jsonl"
    first = results.read_bytes()
    with results.open("ab") as file:
        file.write(b'{"shown":"\xe2\x82')
    t.measure()
    assert results.read_bytes() == first + first
    t.labels("red", 1, "SHOWN")
    labels = closed / "labels.jsonl"
    whole = labels.read_bytes()
    labels.write_bytes(whole[:-1])  # Complete object, missing only the newline.
    t.labels("red", 1, "SHOWN")
    assert labels.read_bytes().startswith(whole)
    assert [r["seq"] for r in t.log("labels")] == [1, 2]


def test_interrupted_trail_append_uses_committed_bytes(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    steps = t.work / "trail" / "steps.jsonl"
    original = steps.read_bytes()
    steps.write_bytes(original[:-12])
    t.run("--stop-after", "1", expect="STOPPED")
    assert steps.read_bytes().startswith(original)
    # A different edit must still fail the trail's integrity check.
    steps.write_bytes(b"changed" + steps.read_bytes()[7:-12])
    t.run(expect="SECRET")
