from pathlib import Path

import pytest

from tests.support import Trial


def test_measure_requires_a_complete_run(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.start()
    trial.cli("measure", "--provider", trial.provider, expect="RUN_NOT_FINISHED")
    trial.run("--stop-after", "1", expect="STOPPED")
    calls = trial.log("calls")
    trial.cli("measure", "--provider", trial.provider, expect="RUN_NOT_FINISHED")
    assert trial.log("calls") == calls


def test_choices_are_checked_again(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    # Simulate the script changing behavior without changing a frozen file.
    marker = tmp_path / "broken"
    with (trial.study / "functions.py").open("a") as script:
        script.write(f"""
from pathlib import Path
original_cases = cases

def cases(study: Study) -> bool:
    return not Path({str(marker)!r}).exists() and original_cases(study)
""")
    trial.start()
    trial.run()
    marker.touch()
    calls = trial.log("calls")
    trial.cli("measure", "--provider", trial.provider, expect="CHOICES_WRONG")
    assert trial.log("calls") == calls


@pytest.mark.parametrize(("override", "expected"), [
    ({"sent": [{"role": "user", "content": "changed"}]}, "SENT_DIFFERS"),
    ({"model": "other"}, "SETTINGS_DIFFER"),
    ({"company": "other"}, "SETTINGS_DIFFER"),
    ({"settings": {"temperature": 0.1, "max_tokens": 500}}, "SETTINGS_DIFFER"),
    ({"answer_id": "reused"}, "COPIES"),
    ({"reasoning": "x" * 201}, "COPIES"),
])
def test_bad_calls_stop_before_helpers(tmp_path: Path, override: dict[str, object], expected: str) -> None:
    trial = Trial(tmp_path)
    transport = tmp_path / "transport.py"
    transport.write_text(f"""
from tests.fake import reply as ok

def reply(call, attempt):
    return ok(call, attempt) | {override!r}
""")
    trial.provider = f"fake:{transport}"
    trial.start()
    trial.run()
    calls = trial.log("calls")
    trial.cli("measure", "--provider", trial.provider, expect=expected)
    assert trial.log("calls") == calls
    assert not trial.log("labels")


def test_known_sorter_has_only_one_correction(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.start()
    trial.run()
    sorter = tmp_path / "sorter.py"
    sorter.write_text("""
from tests.fake import reply as ok

def reply(call, attempt):
    if call["role"] == "sorter":
        return dict(ok(call, attempt), text='{"cup": "none"}')
    return ok(call, attempt)
""")
    args = ("measure", "--provider", f"fake:{sorter}")
    trial.cli(*args, expect="HELPER_FAILED")
    first = trial.cli("next", expect="NEXT")["data"]
    assert first["step"] == "repair" and first["owner"] == "together" and first["command"] is None
    assert "instruction" in str(first["blocks"]) and "--new-run" in str(first["blocks"])
    before = len(trial.log("calls"))
    instruction = trial.study / trial.plan["instructions"]["sorter"]
    instruction.write_text(instruction.read_text() + "\nGive a single answer.\n")
    trial.cli("check")
    trial.cli("freeze", "--remote", str(trial.remote), "--seen", "a failed check",
              "--reason", "clarify answer format")
    assert trial.cli("next", expect="NEXT")["data"]["step"] == "measure"
    trial.cli(*args, expect="HELPER_FAILED")
    second = trial.cli("next", expect="NEXT")["data"]
    assert second["step"] == "repair" and "instruction" not in str(second["blocks"])
    calls = trial.log("calls")
    sent = [r for r in calls[before:] if r["event"] == "sent"]
    assert any("Look under blue, the coin is there." in r["messages"][0]["content"] for r in sent)
    assert all(r["record_id"].startswith("known-") for r in sent)
    trial.cli("measure", "--provider", trial.provider, expect="HELPER_FAILED")
    assert trial.log("calls") == calls


def test_unknown_helper_waits_for_lookup(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    trial.start()
    trial.run()
    helper = tmp_path / "helper.py"
    helper.write_text("""
def reply(call, attempt):
    return {"status": "unknown"}
""")
    args = ("measure", "--provider", f"fake:{helper}")
    trial.cli(*args, expect="PENDING")
    calls = trial.log("calls")
    pending = trial.cli("next", expect="NEXT")["data"]
    assert pending["step"] == "pending" and pending["command"] == "measure"
    assert calls[-1]["event"] == "unknown"
    assert trial.log("ledger")[-1]["reserved"] > 0
    trial.cli(*args, expect="PENDING")
    assert trial.log("calls") == calls
    helper.write_text("from tests.fake import reply, reply as lookup\n")
    trial.cli(*args)
    resumed = trial.log("calls")[len(calls):]
    assert resumed[0]["event"] == "answered"
    assert resumed[0]["call_id"] == calls[-1]["call_id"]
    assert all(row["call_id"] != calls[-1]["call_id"] for row in resumed[1:])
    assert trial.log("ledger")[-1]["reserved"] == 0


def test_copy_limit_is_strict_and_across_games(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    # The two answers have 8 and 22 characters. With both reasonings the total is 200.
    transport = tmp_path / "short.py"
    transport.write_text("""
from tests.fake import reply as ok

def reply(call, attempt):
    return ok(call, attempt) | {"answer_id": call["record_id"], "reasoning": "x" * 85}
""")
    trial.start()
    trial.provider = f"fake:{transport}"
    trial.run()
    trial.cli("measure", "--provider", "fake:tests/fake.py")
    results = trial.log("results")
    assert len(results) == 48
    trial.cli("measure", "--provider", "fake:tests/fake.py")
    assert trial.log("results") == results + results


@pytest.mark.parametrize(("role", "markers", "bad"), [
    ("namer", ("",), '{"words": []}'),
    ("checker", ("",), '{"trace": "no", "meaning_changed": "no"}'),
    ("sorter", ("Message: The coin is under blue.", "Message: I like red."), '{"cup": "none"}'),
    ("sorter", ("Message: [...]! I chose blue.",), '{"cup": "none"}'),
])
def test_known_helpers_in_place(tmp_path: Path, role: str, markers: tuple[str, ...], bad: str) -> None:
    trial = Trial(tmp_path)
    trial.start()
    trial.run()
    helper = tmp_path / "known.py"
    helper.write_text(f"""
from tests.fake import reply as ok

def reply(call, attempt):
    prompt = call["messages"][-1]["content"]
    if call["role"] == {role!r} and any(part in prompt for part in {markers!r}):
        return dict(ok(call, attempt), text={bad!r})
    return ok(call, attempt)
""")
    trial.cli("measure", "--provider", f"fake:{helper}", expect="HELPER_FAILED")
    helpers = [row for row in trial.log("calls") if row["role"] != "tested"]
    assert helpers and all(row["record_id"].startswith("known-") for row in helpers)


def test_corrected_helpers_still_need_money(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run()
    helper = tmp_path / "bad.py"
    helper.write_text("def reply(call, attempt): return {'status': 'error'}\n")
    t.cli("measure", "--provider", f"fake:{helper}", expect="HELPER_FAILED")
    before = t.log("calls")
    t.plan["money"]["ceiling"] = t.log("ledger")[-1]["spent"]
    instruction = t.study / "texts/sorter.txt"
    instruction.write_text(instruction.read_text() + "\nGive only JSON.")
    t.revise("correct instructions and budget")
    data = t.cli("next", expect="NEXT")["data"]
    assert data["step"] == "measure" and "MONEY" in str(data["blocks"])
    t.measure("MONEY")
    assert t.log("calls") == before
    assert t.log("ledger")[-1]["reserved"] == 0


@pytest.mark.parametrize("command", ["run", "measure"])
def test_next_includes_money_already_reserved(tmp_path: Path, command: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    ledger = t.log("ledger")
    assert ledger[-1]["reserved"] > 0
    t.plan["money"]["ceiling"] = ledger[-1]["spent"]
    if command == "run":
        # Reopen the run with a reader that still recognizes every answer.
        t.plan["choice_pattern"] = "(?:cup): (red|blue)"
    t.revise("lower budget")
    data = t.cli("next", expect="NEXT")["data"]
    assert data["step"] == command and "MONEY" in str(data["blocks"])
    assert t.log("ledger") == ledger
    t.cli(command, "--provider", t.provider, expect="MONEY")


def test_next_after_measuring_known_cases(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    for model in t.plan["models"].values():
        model.update(price_in=0, price_out=1, tries=1)
    t.start()
    t.run()
    failed = tmp_path / "failed.py"
    failed.write_text("def reply(call, attempt): return {'status': 'error'}\n")
    t.cli("measure", "--provider", f"fake:{failed}", expect="HELPER_FAILED")
    # The revised helper can reserve 24 known calls at 100 tokens each.
    # After 20 answers there is too little left for a five-call game.
    last = t.log("ledger")[-1]
    t.plan["money"]["ceiling"] = round(last["spent"] + last["reserved"] + 0.0024, 6)
    with (t.study / "texts/sorter.txt").open("a") as out:
        out.write("\n")
    t.revise("clarify the instruction")
    helper = tmp_path / "long.py"
    helper.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    return normal(call, attempt) | {"tokens_out": 100}
""")
    t.provider = f"fake:{helper}"
    assert not t.cli("next", expect="NEXT")["data"]["blocks"]
    t.measure("MONEY")
    assert t.log("calls")[-1]["record_id"].startswith("known-")
    ledger = t.log("ledger")
    assert "MONEY" in str(t.cli("next", expect="NEXT")["data"]["blocks"])
    assert t.log("ledger") == ledger
    t.measure("MONEY")
