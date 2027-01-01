import signal
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from hypotrail.cost import helpers
from hypotrail.study import NO_OTHER_TEXT, Study
from tests.support import Trial


@pytest.mark.parametrize("repairs", [0, 1])
def test_shortening_budget_and_ceiling(tmp_path: Path, repairs: int) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.plan["hiding"]["repairs"] = repairs
    for tries, role in enumerate(("tested", "shortener", "checker", "sorter", "guesser"), 1):
        model = t.plan["models"][role]
        model.update(price_in=0, price_out=1, tries=tries)
        model["settings"]["max_tokens"] = 100
    # Two known chains have no guess. Standalone cases include swapped sorts.
    chain = (2 + repairs) * (2 + 3) + 3 * 4
    known = 2 * chain + 8 * 4 + 3 * 2 + 3 * 3 + 2 * 5
    game = 2 + chain + 5
    total = known + 8 * game
    t.plan["money"]["ceiling"] = (known + game - 1) / 10000
    t.save()
    assert t.cli("check")["data"] == {"calls": total, "highest_cost": total / 10000}
    t.freeze()
    assert "MONEY" in str(t.cli("next", expect="NEXT")["data"]["blocks"])
    t.run(expect="MONEY")
    assert not t.log("calls")
    t.plan["money"]["ceiling"] = total / 10000
    t.revise("increase the budget")
    script = tmp_path / "long.py"
    script.write_text('''
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    role = call["role"]
    tries = ["tested", "shortener", "checker", "sorter", "guesser"].index(role) + 1
    if attempt < tries:
        answer["text"] = "?"
    elif not call["record_id"].startswith("known-") or call["record_id"].startswith("known-chain"):
        if role == "checker" and call["turn"] == 1:
            answer["text"] = '{"trace":"yes","meaning_changed":"no"}'
        if role == "sorter" and call["turn"] == 2:
            answer["text"] = '{"cup":"none"}'
    return answer | {"tokens_out": 100}
''')
    t.provider = f"fake:{script}"
    t.run()
    t.measure()
    assert sum(r["event"] == "sent" for r in t.log("calls")) == total
    ledger = t.log("ledger")
    assert ledger[-1]["spent"] == total / 10000 and ledger[-1]["reserved"] == 0
    assert all(0 <= r["reserved"] and round(r["reserved"] + r["spent"], 6) <= total / 10000 for r in ledger)


def test_unseen_short_messages_and_placeholder(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    for model in t.plan["models"].values():
        model.update(price_in=1, price_out=0)
        model["settings"]["max_tokens"] = 10
    t.plan["models"]["shortener"]["settings"]["max_tokens"] = 300
    t.save()
    study = Study(t.study)
    costs = helpers(study)
    for role, turn in (("shortener", 3), ("checker", 1), ("sorter", 2), ("guesser", 1)):
        pair = role in ("shortener", "checker")
        prompt = study.instruction(role, NO_OTHER_TEXT if pair else "x" * 300, "x" * 300 if pair else "")
        assert costs[role, turn] == Decimal(200 + len(prompt.encode())) / 1_000_000


def test_restart_after_each_helper_answer(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.start()
    t.run()
    record = t.log("records")[0]["record_id"]
    script = tmp_path / "repair.py"
    script.write_text(f'''
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["record_id"] == {record!r}:
        if call["role"] == "checker" and call["turn"] == 1:
            answer["text"] = '{{"trace":"yes","meaning_changed":"no"}}'
        if call["role"] == "sorter" and call["turn"] == 2:
            answer["text"] = '{{"cup":"none"}}'
    return answer
''')
    t.provider = f"fake:{script}"
    cmd = t.command("measure", "--provider", t.provider)
    cmd[1:3] = ["-c", f"""
import os, signal
from hypotrail.__main__ import main
from hypotrail.calls import Calls

log = Calls._log
def interrupt(self, call, attempt, event, **fields):
    row = log(self, call, attempt, event, **fields)
    if call["record_id"] == {record!r} and event == "answered":
        os.kill(os.getpid(), signal.SIGKILL)
    return row

Calls._log = interrupt
main()
"""]
    for _ in range(10):
        assert subprocess.run(cmd).returncode == -signal.SIGKILL
    t.measure()
    events = t.log("calls")
    sent = [r["call_id"] for r in events if r["event"] == "sent"]
    assert len(set(sent)) == len(sent)
    ledger = t.log("ledger")
    assert [r["call_id"] for r in ledger if r["event"] == "spend"] == sent
    assert ledger[-1]["reserved"] == 0
    t.measure()
    assert t.log("calls") == events and t.log("ledger") == ledger


def test_give_up_pending_guess(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.start()
    t.run()
    script = tmp_path / "offline.py"
    script.write_text('''
from tests.fake import reply as normal

def reply(call, attempt):
    if call["role"] == "guesser" and not call["record_id"].startswith("known-"):
        return {"status": "unknown"}
    return normal(call, attempt)
''')
    t.cli("measure", "--provider", f"fake:{script}", expect="PENDING")
    before = t.log("calls")
    assert t.cli("next", expect="NEXT")["data"]["step"] == "pending"
    t.cli("measure", "--provider", t.provider, "--give-up", "--reason", "network lost")
    abandoned, sent = t.log("calls")[len(before):][:2]
    assert abandoned["event"] == "given_up" and abandoned["cost"] == before[-2]["max_cost"]
    assert sent["call_id"] == abandoned["call_id"] and sent["attempt"] == 2
    assert t.log("ledger")[-1]["reserved"] == 0


def test_long_short_answer_checks_budget_before_guess(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    for model in t.plan["models"].values():
        model.update(price_in=0, price_out=0, tries=1)
    t.plan["models"]["guesser"]["price_in"] = 1
    t.save()
    t.plan["money"]["ceiling"] = t.cli("check")["data"]["highest_cost"]
    t.start()
    t.run()
    script = tmp_path / "spaces.py"
    script.write_text('''
import json
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == "shortener" and not call["record_id"].startswith("known-"):
        answer["text"] = json.dumps(dict(short="red" + " " * 8000, clue_needed="no"))
    return answer
''')
    t.cli("measure", "--provider", f"fake:{script}", expect="MONEY")
    assert t.log("calls")[-1]["role"] == "sorter"
    assert "MONEY" in str(t.cli("next", expect="NEXT")["data"]["blocks"])


def test_next_prices_actual_followup_when_resuming_a_game(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    for model in t.plan["models"].values():
        model.update(price_in=0, price_out=0, tries=1)
    t.plan["models"]["tested"]["price_in"] = 1
    t.save()
    t.plan["money"]["ceiling"] = t.cli("check")["data"]["highest_cost"]
    t.start()
    provider = tmp_path / "long_first.py"
    provider.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    return normal(call, attempt) | {"text": "Cup: red" + " " * 20000}
""")
    t.provider = f"fake:{provider}"
    t.run(expect="MONEY")
    assert len(t.log("calls")) == 2
    before = t.log("ledger")
    assert "MONEY" in str(t.cli("next", expect="NEXT")["data"]["blocks"])
    assert t.log("ledger") == before
