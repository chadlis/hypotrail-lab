import json
from collections.abc import Sequence
from math import sqrt
from pathlib import Path

import pytest

from tests.second import calculate
from tests.support import Trial


def ballots(path: Path, plain: Sequence[tuple[str | None, ...]], note: Sequence[tuple[str | None, ...]],
            *, checked: bool = False) -> dict[str, object]:
    plan = json.loads(Path("studies/example-auto/plan.json").read_text())
    plan["sorting"].update(answer="two_of_three", if_three_differ="none",
                           level="flagged" if checked else "automatic")
    (path / "plan.json").write_text(json.dumps(plan))
    roles = ("sorter", "sorter_2", "sorter_3")
    with (path / "records.jsonl").open("w") as records, (path / "results.jsonl").open("w") as results:
        for group, messages in (("plain", plain), ("note", note)):
            for i, values in enumerate(messages):
                row = dict(record_id=f"{group}-{i}", run=1, group=group)
                print(json.dumps(row), file=records)
                votes = {role: {"value": value} if value else None for role, value in zip(roles, values)}
                # The saved answer and status are deliberately unreliable.
                print(json.dumps(dict(**row, status="ok", chosen="red", model_value="red", votes=votes,
                                      flags=["failed"] if None in values else [])), file=results)
    if checked:
        label = {"record_id": "plain-0", "value": "blue", "pass": "first"}
        (path / "labels.jsonl").write_text(json.dumps(label))
    return calculate(path, path, 1)


def test_second_reconstructs_drop_and_counts_only_wrong_choice_differences(tmp_path: Path) -> None:
    plain = [("blue", "blue"), ("red", "blue", "blue"), (None, "blue", "blue"), ("blue", "blue")]
    note = [("red", "blue", "none"), ("red", "none", "red"), ("none", "none"), ("red", "red")]
    result = ballots(tmp_path, plain, note)
    assert result["decision"] == "found" and result["fewest"] == 3
    assert result["low"] == pytest.approx(1 - 1.96 * sqrt(10 / 6**3))
    assert result["against_low"] == pytest.approx(.5 - 1.96 * sqrt(16 / 6**3))


def test_fewest_is_a_count_even_when_the_smaller_share_is_in_the_other_group(tmp_path: Path) -> None:
    plain = [("blue", "blue")] * 18 + [(None, None)] * 4
    note = [("blue", "blue")] * 7 + [("red", "red")] * 15
    # Five mistakes in plain or six in note remove the drop, though 6/22 is less than 5/18.
    assert ballots(tmp_path, plain, note)["fewest"] == 5


def test_second_reconstructs_loss_and_hand_recovery(tmp_path: Path) -> None:
    plain = [(None, "blue", "red"), ("blue", "blue")]
    note = [("red", "red")] * 2
    result = ballots(tmp_path, plain, note)
    assert result["decision"] == "not_found" and result["fewest"] is None
    expected = .5 - 1.96 * sqrt(.25 * 2 / 27 + .125 + 3 / 64)
    assert result["against_low"] == result["low"] == pytest.approx(expected)
    recovered = ballots(tmp_path, plain, note, checked=True)
    assert recovered["decision"] == "found" and recovered["fewest"] == 1


def test_report_rejects_wrong_fewest_or_against_low(tmp_path: Path) -> None:
    trial = Trial(tmp_path, votes=True)
    trial.small()
    trial.start()
    trial.run()
    plain = [r["record_id"] for r in trial.log("records") if r["group"] == "plain"]
    provider = tmp_path / "drop.py"
    provider.write_text(f'''
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if call["record_id"] in {plain!r} and call["role"].startswith("sorter"):
        row["text"] = '{{"cup":"blue","confidence":90,"points":[]}}'
    return row
''')
    trial.provider = f"fake:{provider}"
    trial.measure()
    valid = calculate(trial.work / "closed", trial.study, 1)
    assert valid["fewest"] == 3
    script = tmp_path / "wrong.py"
    for field in ("fewest", "against_low"):
        script.write_text(f"print({json.dumps(valid | {field: 99})!r})")
        trial.cli("report", "--look", "--second", str(script), expect="PROGRAMS_DISAGREE")
    trial.report("--look", "FINISHED")
