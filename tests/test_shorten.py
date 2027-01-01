"""One helper conversation per turn, with no view of the actual choice."""

import json
from pathlib import Path

import pytest

from hypotrail.shorten import valid_short
from hypotrail.study import NO_OTHER_TEXT, Json, Sorting, Study
from tests.support import Trial


WHOLE = "It rains. I like red. I chose blue."
FIRST = "I like red."
SECOND = "Red."
LAST = "I chose blue."


def test_shared_example_functions() -> None:
    assert Path("studies/example/functions.py").read_bytes() == Path("studies/example-short/functions.py").read_bytes()


def chain(*, answers: tuple[str, str, str] = ("blue", "red?", "blue"), failure: str = "",
          repairs: int = 1, check: str = "trace", clue: int = 0) -> tuple[Sorting, list[str]]:
    study = Study(Path("studies/example-short"))
    study.plan["hiding"]["repairs"] = repairs
    calls: list[str] = []

    def ask(role: str, turn: int, message: str, hidden: str) -> Json | None:
        key = role + str(turn)
        calls.append(key)
        if key == failure:
            return None
        if role == "shortener":
            return dict(short=(FIRST, SECOND, LAST)[turn - 1], clue_needed="yes" if turn == clue else "no")
        if role == "checker":
            reply = dict(trace="no", meaning_changed="no")
            if turn == 1:
                reply[check] = "yes"
            return reply
        assert role == "sorter"
        return dict(cup=answers[turn - 1])

    return study.functions.measure(study, WHOLE, ask), calls


@pytest.mark.parametrize(("whole", "short", "last", "first_change", "final_change", "kept"), [
    ("red", "red", "blue", "same", "same", SECOND),
    ("red?", "red", "blue", "hint", "hint", SECOND),
    ("blue", "red?", "blue", "answer", "same", LAST),
    ("blue?", "none", "blue", "answer", "hint", LAST),
    ("none", "red", "none", "answer", "same", LAST),
    ("blue", "red?", "none", "answer", "answer", SECOND),
])
def test_comparison_and_final_version(whole: str, short: str, last: str, first_change: str,
                                      final_change: str, kept: str) -> None:
    result, calls = chain(answers=(whole, short, last), check="meaning_changed", clue=2)
    assert (result.first_change, result.final_change) == (first_change, final_change)
    assert result.shown == kept and result.model_value_whole == whole
    assert result.value == (last if kept == LAST else short)
    assert result.blind == (kept == LAST)
    assert ("sorter3" in calls) == (first_change == "answer")


def test_no_checker_repair_still_compares_answers() -> None:
    result, calls = chain(repairs=0, answers=("red", "red?", "blue"))
    assert not result.blind and result.shown == FIRST
    assert calls == ["shortener1", "checker1", "sorter1", "sorter2"]
    repaired, calls = chain(repairs=0)
    assert calls[-3:] == ["shortener3", "checker3", "sorter3"]
    assert repaired.blind and repaired.shown == LAST


@pytest.mark.parametrize("role", ["shortener", "checker"])
@pytest.mark.parametrize("turn", [1, 2])
def test_unreadable_draft_uses_whole(role: str, turn: int) -> None:
    result, calls = chain(failure=role + str(turn))
    assert result.shown == WHOLE and not result.blind and not result.failed
    assert result.model_value_whole == result.value == "blue"
    assert result.first_change == result.final_change == "same"
    assert calls[-1] == "sorter1"


@pytest.mark.parametrize("failure", ["sorter1", "sorter2"])
def test_failed_initial_sort(failure: str) -> None:
    result, calls = chain(failure=failure)
    assert result.failed and result.value == "none" and result.shown == SECOND
    assert result.first_change is result.final_change is None
    assert "shortener3" not in calls


@pytest.mark.parametrize("failure", ["shortener3", "checker3", "sorter3"])
def test_failed_last_attempt_keeps_earlier_version(failure: str) -> None:
    result, calls = chain(failure=failure)
    assert calls[-1] == failure and not result.failed
    assert result.shown == SECOND and result.value == "red?" and result.blind
    assert result.first_change == result.final_change == "answer"


def test_whole_short_and_guess_are_independent(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.start()
    provider = tmp_path / "chain.py"
    provider.write_text(f"""
import json
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if call["record_id"].startswith("known-"):
        return row
    role, turn = call["role"], call["turn"]
    if role == "tested":
        return row if turn == 1 else dict(row, text={WHOLE!r} + "\\nCup: red")
    if role == "shortener":
        ans = dict(short=({FIRST!r}, {SECOND!r}, {LAST!r})[turn - 1], clue_needed="no")
    elif role == "checker":
        ans = dict(trace="yes" if turn == 1 else "no", meaning_changed="no")
    elif role == "sorter":
        ans = dict(cup=("blue", "red?", "blue")[turn - 1])
    else:
        ans = dict(group="with")
    return dict(row, text=json.dumps(ans))
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    study = Study(t.study)
    expected = [
        ("shortener", 1, WHOLE, ""), ("checker", 1, WHOLE, FIRST),
        ("shortener", 2, WHOLE, FIRST), ("checker", 2, WHOLE, SECOND),
        ("sorter", 1, WHOLE, ""), ("sorter", 2, SECOND, ""),
        ("shortener", 3, WHOLE, SECOND), ("checker", 3, WHOLE, LAST),
        ("sorter", 3, LAST, ""), ("guesser", 1, LAST, ""),
    ]
    sent = [r for r in t.log("calls") if r["event"] == "sent" and r["role"] != "tested"]
    assert not any(r["role"] == "guesser" and r["record_id"].startswith("known-chain") for r in sent)
    games = [r for r in sent if not r["record_id"].startswith("known-")]
    assert len(games) == len(expected) * 8
    for result in t.log("results"):
        for role, turn, message, hidden in expected:
            row = games.pop(0)
            assert (row["record_id"], row["role"], row["turn"]) == (result["record_id"], role, turn)
            prompt = study.instruction(role, message, hidden)
            assert row["messages"] == [{"role": "user", "content": prompt}]
        assert result["guess"] == "with" and result["copied_choice"]
        assert result["model_value_whole"] == result["model_value"] == "blue"
        assert result["first_change"] == "answer" and result["final_change"] == "same"
        assert result["shown"] == LAST and result["blind"]
    assert t.cli("label", "--show", expect="SHOWN")["data"]["text"] == LAST


@pytest.mark.parametrize(("whole", "short", "valid"), [
    ("It is red.", "It is red?", False),
    ("It is red?", "Red??", False),
    ("I can't choose red.", "I can choose red.", False),
    ("I can’t choose red.", "I can choose red.", False),
    ("I’d’ve chosen red.", "I'd chosen red.", False),
    ("I can't choose red.", "I CAN’T choose red!", True),
    ("Is it ‘red’?", "Red?", True),
    ("Red? Blue?", "Blue.", True),
    ("the coin is under red.", "the Coin, is under red!", True),
])
def test_short_punctuation(whole: str, short: str, valid: bool) -> None:
    assert valid_short({"short": short, "clue_needed": "no"}, whole) is valid


def test_only_deletions_retried_and_empty_shown(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.plan["models"]["shortener"]["tries"] = 4
    t.start()
    provider = tmp_path / "invalid.py"
    provider.write_text("""
import json
from tests.fake import reply as normal

versions = iter(["", "i CHOSE, RED!"] * 4)

def reply(call, attempt):
    row = normal(call, attempt)
    if call["record_id"].startswith("known-"):
        return row
    if call["role"] == "tested" and call["turn"] == 2:
        row["text"] = "Today I chose red."
    if call["role"] == "shortener":
        text = ["I chose blue", "red I chose", "I chose red red"][attempt - 1] if attempt < 4 else next(versions)
        row["text"] = json.dumps(dict(short=text, clue_needed="no"))
    if call["role"] == "sorter":
        row["text"] = '{"cup":"red"}'
    if call["role"] == "guesser":
        row["text"] = '{"group":"unknown"}'
    return row
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    rows = t.log("results")
    assert [r["shown"] for r in rows] == [NO_OTHER_TEXT, "i CHOSE, RED!"] * 4
    assert all(r["guess"] is None for r in rows)
    for role, tries in (("shortener", 4), ("guesser", 3)):
        calls = [r for r in t.log("calls") if r["event"] == "answered" and r["role"] == role
                 and not r["record_id"].startswith("known-")]
        assert [r["attempt"] for r in calls] == list(range(1, tries + 1)) * len(rows)


@pytest.mark.parametrize("role", ["shortener", "guesser"])
def test_failed_known_case_allows_instruction_fix(tmp_path: Path, role: str) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.start()
    t.run()
    bad = tmp_path / "bad.py"
    bad.write_text(f"""
from tests.fake import reply as normal
def reply(call, attempt):
    if call["record_id"].startswith("known-{role}-"):
        return dict(normal(call, attempt), text="unreadable")
    return normal(call, attempt)
""")
    t.cli("measure", "--provider", f"fake:{bad}", expect="HELPER_FAILED")
    assert all(r["record_id"].startswith("known-") for r in t.log("calls") if r["role"] != "tested")
    assert not t.log("results")
    with (t.study / t.plan["instructions"][role]).open("a") as out:
        out.write("\nReturn valid JSON.")
    t.revise("clarify the format")
    assert t.cli("next", expect="NEXT")["data"]["step"] == "measure"
    t.measure()
    assert t.log("ledger")[-1]["reserved"] == 0
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["first_helper_test_failed"] and t.public()["status"] == "confirmatory"


def test_short_inspect_mock(tmp_path: Path) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    t.provider = "inspect:mockllm/model"
    t.start()
    t.run()
    t.measure()
    assert all(r["first_change"] == "same" and r["guess"] for r in t.log("results"))


def test_legacy_plan_keeps_its_calls_and_files(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    assert "method" not in t.plan["hiding"]
    t.small()
    t.start()
    t.run()
    t.measure()
    helpers = [c["role"] for c in t.log("calls") if c["event"] == "sent"
               and not c["record_id"].startswith("known-") and c["role"] != "tested"]
    assert helpers == ["namer", "checker", "sorter"] * 8
    for result in t.log("results"):
        assert not {"model_value_whole", "first_change", "final_change", "guess"} & result.keys()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert "hiding_check" not in t.public()
    assert "guessed" not in t.public()["groups"]["plain"]
    assert "guessed" not in (t.work / "closed/table.csv").read_text()
    assert "The namer identifies" in (t.work / "public/report.md").read_text()


@pytest.mark.parametrize(("message", "keep", "hide", "expect"), [
    ("It rains. I chose trains.", "I chose trains", "rains", "DONE"),
    ("I can't choose red.", "red", "can’t", "HELPER_FAILED"),
    ("I can’t choose red.", "can't choose red", "can", "DONE"),
])
def test_known_shortener_checks_whole_words(tmp_path: Path, message: str, keep: str, hide: str, expect: str) -> None:
    t = Trial(tmp_path, short=True)
    t.small()
    path = t.study / t.plan["known_cases"]
    known = json.loads(path.read_text())
    known["shortener"] = dict(must_be_right=1, cases=[dict(message=message, keep=keep, hide=[hide])])
    path.write_text(json.dumps(known))
    t.start()
    t.run()
    t.measure(expect=expect)
