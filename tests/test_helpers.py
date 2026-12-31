from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("problem", "expected", "blind"), [
    ("trace", "[...]. [...]! If I said red, sunny. 4 not cup.", True),
    ("meaning_changed", "Rain. [...]! If I said red, sunny. 4 not cup.", True),
    ("persistent", "Rain. Snow! If I said red, sunny. 4 not cup.", False),
    ("unreadable", "Rain. Snow! If I said red, sunny. 4 not cup.", False),
])
def test_hide_repair_and_fallback(tmp_path: Path, problem: str, expected: str, blind: bool) -> None:
    t = Trial(tmp_path)
    t.start()
    provider = tmp_path / "repair.py"
    provider.write_text(f"""
from tests.fake import reply as normal
import json

def reply(call, attempt):
    if call["record_id"].startswith("known-"):
        return normal(call, attempt)
    role = call["role"]
    turn = call["turn"]
    problem = {problem!r}
    if role == "tested":
        if turn == 1:
            return normal(call, attempt)
        return dict(normal(call, attempt), text="Rain. Snow! If I said red, sunny. 4 not cup.")
    if role == "namer":
        if turn == 2:
            text = call["messages"][0]["content"]
            assert ("[...]" in text) == (problem == "trace")
        names = ["Ra", "in", "sunny", "4", "not", "cup", "red", "wind"] if turn == 1 else ["Snow"]
        return dict(normal(call, attempt), text=json.dumps(dict(words=names)))
    if role == "checker":
        if problem == "unreadable":
            return dict(normal(call, attempt), text="?")
        answer = dict(trace="no", meaning_changed="no")
        if problem == "persistent":
            answer["meaning_changed"] = "yes"
        elif turn == 1:
            answer[problem] = "yes"
        return dict(normal(call, attempt), text=json.dumps(answer))
    return dict(normal(call, attempt), text='{{"cup":"blue?"}}')
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    assert all(row["shown"] == expected and row["blind"] == blind for row in t.log("results"))
    assert t.cli("label", "--show", expect="SHOWN")["data"]["text"] == expected
    if problem == "unreadable":
        assert sum(r["role"] == "checker" and r["event"] == "answered"
                   and not r["record_id"].startswith("known-") for r in t.log("calls")) == 144


def test_sorter_failure_limit_then_corrected_instruction(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run()
    script = tmp_path / "wrong.py"
    script.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    if call["role"] == "sorter" and not call["record_id"].startswith("known-"):
        return dict(normal(call, attempt), text="bad")
    return normal(call, attempt)
""")
    t.cli("measure", "--provider", f"fake:{script}", expect="HELPER_FAILED")
    assert all(r["model_failed"] and r["model_value"] == "none" for r in t.log("results"))
    instruction = t.study / "texts/sorter.txt"
    instruction.write_text(instruction.read_text() + "\nGive only the object.")
    t.revise("clarify format")
    t.measure()
    t.labels("red", 20)
    t.report("--look", "SORT_MORE")
    t.labels("red", 34)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["status"] == "exploratory"
    assert all(g["model_failed"] == 0 for g in t.public()["groups"].values())
