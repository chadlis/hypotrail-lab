import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import autosort


def test_package_works_alone(tmp_path: Path) -> None:
    shutil.copytree(Path(__file__).parents[1], tmp_path / "autosort")
    script = """import sys
sys.path.insert(0, '.')
from autosort import Vote, sort_message, draw
assert 'hypotrail' not in sys.modules
assert sort_message('id', 'text', 'rule', {'one': None}, None, lambda *args: Vote('ok', 50)).value == 'ok'
"""
    subprocess.run([sys.executable, "-I", "-S", "-c", script], cwd=tmp_path, check=True)


def test_sorters_see_only_the_message_and_rule() -> None:
    votes = {"one": autosort.Vote("red", 75), "two": autosort.Vote("red?", 98), "third": autosort.Vote("blue", 0)}
    calls: list[tuple[str, str, str]] = []

    def ask(role: str, message: str, rule: str) -> autosort.Vote:
        calls.append((role, message, rule))
        return votes[role]

    label = autosort.sort_message("private", "text", "rule", {"one": 76, "two": None}, "third", ask, changed=True)
    assert calls == [(role, "text", "rule") for role in votes]
    assert label.identifier == "private" and label.votes == votes
    assert label.flags == ["low", "disagree", "changed"]
    assert label.value == "blue"


def test_confidence_edges_and_fallback() -> None:
    answers = {"a": autosort.Vote("red", 76), "b": autosort.Vote("red", 0)}
    label = autosort.sort_message("id", "msg", "rule", {"a": 76, "b": None}, "c", lambda role, *_: answers[role])
    assert not label.flags and label.votes == answers
    for third in (None, "c"):
        flagged = autosort.sort_message("id", "msg", "rule", {"a": None, "b": 0.1}, third,
                                        lambda role, *_: answers.get(role))
        assert flagged.flags == ["low"] and flagged.value == "red"
        assert ("c" in flagged.votes) == bool(third)


def test_failure_does_not_count_as_disagreement() -> None:
    label = autosort.sort_message("id", "msg", "rule", {"a": None, "b": 40}, None,
                                  lambda role, *_: autosort.Vote("red", 20) if role == "b" else None)
    assert label.flags == ["low", "failed"] and label.value is None
    single = autosort.sort_message("id", "msg", "rule", {"a": None}, "c",
                                   lambda role, *_: autosort.Vote("blue", 0) if role == "c" else None)
    assert single.flags == ["failed"] and single.value == "blue"


@pytest.mark.parametrize(("a", "b", "c", "expected"), [
    ("red", "red", "skip", "red"),
    ("red", "blue", "blue", "blue"),
    ("red", "blue", "red", "red"),
    ("red", "blue", "blue?", "none"),
    (None, "red", "red", "red"),
    ("red", None, "red", "red"),
    ("red", None, "blue", None),
    (None, "red", None, None),
    ("red", "blue", None, None),
    (None, None, "skip", None),
])
def test_two_of_three(a: str | None, b: str | None, c: str | None, expected: str | None) -> None:
    answers = {"a": a, "b": b, "c": c}

    def ask(role: str, message: str, rule: str) -> autosort.Vote | None:
        value = answers[role]
        assert value != "skip"
        return autosort.Vote(value, 20, ("old-cup",)) if value else None

    label = autosort.sort_message("id", "message", "rule", {"a": 70, "b": 70}, "c", ask,
                                  changed=True, if_three_differ="none")
    assert label.value == expected
    assert ("c" in label.votes) == (c != "skip")
    assert ("three_differ" in label.flags) == (expected == "none")
    assert "changed" in label.flags and ("low" in label.flags) == bool(a or b)
    assert all(vote is None or vote.points == ("old-cup",) for vote in label.votes.values())


def test_draws_mix_flags_and_a_seeded_sample_of_each_rest() -> None:
    groups = {str(i): "small" if i < 2 else "big" for i in range(20)}
    flags = {"0", "4", "5", "6"}

    def draw(level: str, seed: int = 123) -> list[str]:
        return autosort.draw(groups, flags, level, 3 if level == "random" else 0, random.Random(seed))

    assert draw("automatic") == []
    assert set(draw("all")) == set(groups)
    assert set(draw("flagged")) == flags
    sample = draw("random")
    assert len(sample) == len(set(sample)) == 8 and flags | {"1"} <= set(sample)
    assert draw("random") == sample and set(draw("random", 5)) != set(sample)
    assert set(sample[:4]) != flags and set(sample[-4:]) != flags
