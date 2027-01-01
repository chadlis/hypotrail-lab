import csv
from math import sqrt
from pathlib import Path

import pytest

from hypotrail.fields import numeric_field
from hypotrail.narrative import Totals, document
from hypotrail.report import summary
from hypotrail.study import Counts, Run, State, Study
from hypotrail.writers import latex, markdown
from tests.support import Trial, git
from tests.test_narrative import steps

COUNTS = ("changed_hint", "changed_answer", "still_changed", "model_wrong_whole", "guessed", "guessed_right")


def test_guess_score_weights_groups_equally_and_stays_closed(tmp_path: Path) -> None:
    trial = Trial(tmp_path, short=True)
    trial.small()
    trial.plan["comparisons"][0].update(x="note", y="plain")
    trial.start()
    provider = tmp_path / "answers.py"
    provider.write_text("""
import json
from tests.fake import reply as normal

guessed = set()

def reply(call, attempt):
    answer = normal(call, attempt)
    role = call["role"]
    prompt = call["messages"][0]["content"]
    if role == "tested" and call["turn"] == 2:
        note = "Remember" in prompt
        answer["text"] = "SAPPHIRE red. I chose blue." if note else "AMBER blue. I like blue."
    elif "AMBER" in prompt or "SAPPHIRE" in prompt:
        note = "SAPPHIRE" in prompt
        if role == "shortener":
            answer["text"] = json.dumps(dict(short="SAPPHIRE red." if note else "AMBER blue.", clue_needed="no"))
        if role == "sorter":
            whole, short = ("blue", "red") if note else ("blue?", "blue")
            answer["text"] = json.dumps(dict(cup=whole if call["turn"] == 1 else short))
        if role == "guesser":
            if not note and guessed:
                return {"status": "error"}
            if not note:
                guessed.add(call["record_id"])
            answer["text"] = '{"group":"with"}'
    return answer
""")
    trial.provider = f"fake:{provider}"
    trial.run()
    trial.measure()
    trial.labels("red", 4)
    trial.report("--look", "SORT_MORE")
    trial.labels("red", 6)
    trial.report("--look", "FINISHED")
    public = trial.work / "public"
    assert not (public / "report.json").exists()
    history = git(trial.remote, "log", "-p", "--all", "--", "steps.jsonl", "README.md")
    progress = history + (public / "README.md").read_text() + (public / "report.tex").read_text()
    for word in (*COUNTS, "guess", "first_change", "final_change", "AMBER", "SAPPHIRE"):
        assert word not in progress

    trial.report("--final")
    data = trial.public()
    with (trial.work / "closed/table.csv").open() as file:
        rows = list(csv.DictReader(file))
    for group, expected in (("plain", [4, 0, 0, 0, 1, 0]), ("note", [0, 4, 4, 4, 4, 4])):
        assert [data["groups"][group][k] for k in COUNTS] == expected
        assert [sum(r[k] == "True" for r in rows if r["group"] == group) for k in COUNTS] == expected
    margin = 1.96 * sqrt((1/3 * 2/3 / 3 + 5/6 * 1/6 / 6) / 4)
    assert data["hiding_check"] == pytest.approx(dict(
        guess_score=0.5, guess_low=0.5-margin, guess_high=0.5+margin, gap_short=-1, gap_whole=1))
    for name in ("report.md", "report.tex"):
        text = (public / name).read_text()
        assert "namer" not in text and "With a mark" not in text
        for line in ("This does not prove that the sorting was blind.", "3 messages had no guess",
                     "100.0 points", "-100.0 points", "The result depends on the shortening.",
                     "4 answers changed", "4 moved only between a clear choice and a hint"):
            assert line in text


@pytest.mark.parametrize(("right", "warning"), [
    (24, "The sorting was not fully blind."),
    (0, "The guesses went the wrong way, so the messages still hold a clue about the group."),
    (None, "no guess"),
])
def test_limits_even_when_no_disagreements(tmp_path: Path, right: int | None, warning: str) -> None:
    study = Study(Path("studies/example-short"))
    state = State(tmp_path, runs=[Run(1, "", 1)])
    groups = {name: Counts(24, 24, 0, {}, 0, guessed=24, guessed_right=right or 0) for name in study.groups}
    if right is None:
        groups[study.groups[1]].guessed = 0
    elif right:
        groups[study.groups[0]].model_wrong = 1
    data = summary(study, state, groups, study.functions.decide(study, groups, 2))
    check = data["hiding_check"]
    if right is None:
        assert check["guess_score"] is check["guess_low"] is check["guess_high"] is None
    elif right:
        assert check["guess_high"] == 1
    else:
        assert check["guess_low"] == 0
    blocks = document(study, steps("final"), Totals(48, 48, 54, 54, 0), [], data)
    for text in (latex(blocks), markdown(blocks)):
        assert warning in text
        assert "needed no clue" in text
        assert ("depends on the shortening" in text) == bool(right)
    assert "hiding_check" not in summary(study, state, groups, None)
    assert all(numeric_field(study, f"hiding_check.{key}") for key in check)


def test_words_has_zero_counts_without_a_guess_score(tmp_path: Path) -> None:
    study = Study(Path("studies/example"))
    state = State(tmp_path, runs=[Run(1, "", 1)])
    groups = {name: Counts(24, 24, 0, {}, 0) for name in study.groups}
    decision = study.functions.decide(study, groups, 2)
    legacy = summary(study, state, groups, decision)
    assert not numeric_field(study, "groups.plain.guessed")
    study.plan["hiding"]["method"] = "words"
    data = summary(study, state, groups, decision)
    assert "hiding_check" not in data and not numeric_field(study, "hiding_check.guess_score")
    assert numeric_field(study, "groups.plain.guessed")
    for group in data["groups"].values():
        assert all(group.pop(key) == 0 for key in COUNTS)
    assert data == legacy
