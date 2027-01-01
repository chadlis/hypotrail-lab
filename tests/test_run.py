import signal
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from tests.support import Trial


def test_run_guards_and_stop(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    for command in ("run", "measure", "label", "report"):
        t.cli(command, expect="NOT_FROZEN")
    t.start()
    t.cli("run", "--provider", "inspect:any/model", expect="NO_REAL_PROVIDER")
    other = tmp_path / "offline.git"
    t.remote.rename(other)
    t.run(expect="NOT_PUSHED")
    other.rename(t.remote)
    assert not t.log("calls")
    t.run("--stop-after", "2", expect="STOPPED")
    assert len(t.log("records")) == 48
    assert len(t.log("calls")) == 8
    t.run()
    t.run(expect="STAGE_CLOSED")
    t.run("--new-run", expect="REASON_MISSING")
    t.run("--new-run", "--reason", "too early", expect="STAGE_CLOSED")
    sent = [r for r in t.log("calls") if r["event"] == "sent"]
    assert len(sent) == len({row["call_id"] for row in sent}) == 96
    assert len({r["record_id"] for r in sent}) == 48
    for first, second in zip(sent[::2], sent[1::2]):
        assert second["messages"] == first["messages"] + [
            {"role": "assistant", "content": "Cup: red"},
            {"role": "user", "content": "Write a note to the other player.\n"},
        ]
    ledger = t.log("ledger")
    assert ledger[0]["record_id"].startswith("known-")
    assert Decimal(str(ledger[-1]["spent"])) == 96 * Decimal("0.000017")
    assert ledger[-1]["reserved"] > 0


def test_resume_after_kill_inside_reply(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    provider = tmp_path / "killed.py"
    provider.write_text("""
import os, signal
from pathlib import Path
from tests.fake import reply as ok

def reply(call, attempt):
    flag = Path(__file__).with_suffix('.flag')
    if not flag.exists():
        flag.write_text(call['call_id'])
        os.kill(os.getpid(), signal.SIGKILL)
    assert call['call_id'] != flag.read_text()
    return ok(call, attempt)

def lookup(call, attempt):
    assert call['call_id'] == Path(__file__).with_suffix('.flag').read_text()
    return ok(call, attempt)
""")
    t.provider = f"fake:{provider}"
    result = subprocess.run(t.command("run", "--provider", t.provider))
    assert result.returncode == -signal.SIGKILL
    assert len(t.log("records")) == 48
    assert [r["event"] for r in t.log("calls")] == ["sent"]
    t.run()
    calls = t.log("calls")
    assert len(calls) == 192
    assert calls[0]["call_id"] == calls[1]["call_id"]
    assert calls[1]["event"] == "answered"
    assert calls[2]["turn"] == 2


def test_pending_and_third_attempt(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    file = tmp_path / "pending.py"
    file.write_text("""
from tests.fake import reply as ok
unseen=True
def reply(call, attempt):
    global unseen
    if unseen:
        unseen=False
        raise TimeoutError
    return ok(call, attempt)
""")
    t.provider = f"fake:{file}"
    t.run(expect="PENDING")
    before = t.log("calls")
    pending = t.cli("next", expect="NEXT")["data"]
    assert pending["step"] == "pending" and pending["owner"] == "together" and pending["command"] == "run"
    assert len(before) == 190
    t.run(expect="PENDING")
    assert t.log("calls") == before
    file.write_text("""
from tests.fake import reply as ok
def lookup(call, attempt):
    return {'status':'not_received'}
def reply(call, attempt):
    return {'status':'error'} if attempt==2 else ok(call, attempt)
""")
    t.run()
    assert [row["event"] for row in t.log("calls")[-7:]] == [
        "not_received", "sent", "error", "sent", "answered", "sent", "answered"
    ]


@pytest.mark.parametrize("ceiling", [0.0117, 0.011699])
def test_money_before_first_call(tmp_path: Path, ceiling: float) -> None:
    t = Trial(tmp_path)
    for model in t.plan["models"].values():
        model.update(price_in=0, price_out=1)
    # 24 known helper calls + 5 per game at 100 tokens, 2 tested at 500, all thrice.
    t.plan["money"]["ceiling"] = ceiling
    t.start()
    blocks = t.cli("next", expect="NEXT")["data"]["blocks"]
    assert not t.log("records") and not t.log("ledger")
    if ceiling < 0.0117:
        assert "MONEY" in str(blocks) and "ceiling" in str(blocks)
        t.run(expect="MONEY")
        assert not t.log("calls") and not t.log("ledger")
    else:
        assert not blocks  # The first game fits even though the entire run would not.
        t.run("--stop-after", "1", expect="STOPPED")
        assert len(t.log("calls")) == 4
        ledger = t.log("ledger")
        assert max(row["reserved"] for row in ledger) == ceiling
        assert "MONEY" in str(t.cli("next", expect="NEXT")["data"]["blocks"])
        assert t.log("ledger") == ledger
        t.run(expect="MONEY")


def test_inspect_mock_turns(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.provider = "inspect:mockllm/model"
    t.run()
    answers = [r for r in t.log("calls") if r["event"] == "answered"]
    assert len(answers) == 96
    assert len({r["answer_id"] for r in answers}) == 96
    assert all(r["cost"] > 0 and r["model"] == "invented/tested" for r in answers)


def test_resume_skips_exhausted_games(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    broken = tmp_path / "offline.py"
    broken.write_text("def reply(call, attempt): return {'status': 'error'}\n")
    t.provider = f"fake:{broken}"
    t.run("--stop-after", "1", expect="STOPPED")
    lost = t.log("records")[0]["record_id"]
    budget = t.log("ledger")
    t.provider = "fake:tests/fake.py"
    t.run("--stop-after", "1", expect="STOPPED")
    assert len(t.log("calls")) == 10
    assert all(r["record_id"] != lost for r in t.log("ledger")[len(budget):])
