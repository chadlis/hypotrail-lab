"""The same eight notes with four different levels of hand checking."""

import csv
import json
from pathlib import Path

import pytest

from hypotrail.sorting import sensitivity
from hypotrail.study import Counts, Json, Study
from tests.support import Trial, git


def setup(trial: Trial, level: str) -> None:
    trial.small()
    trial.plan["sorting"].update(level=level, random_per_group=int(level == "random"))
    if level in ("random", "all"):
        del trial.plan["sorting"]["supposes"]["groups"]
    trial.start()
    trial.run()


def finish(t: Trial) -> Json:
    assert t.cli("next", expect="NEXT")["data"]["command"] == "report --look"
    t.report("--look", "FINISHED")
    assert t.cli("next", expect="NEXT")["data"]["command"] == "report --final"
    t.report("--final")
    assert t.cli("report", "--release", "--reason", "Stage complete")["data"]["arrived"]
    return t.public()


@pytest.mark.parametrize(("level", "labels", "main", "limit"), [
    ("automatic", 0, 0, "Sorted by models only. Nobody checked it by hand."),
    ("flagged", 4, 2, "A mistake on which the models agree and are sure stays hidden."),
    ("random", 6, 2, "One group can still have more mistakes than the other, up to this limit."),
    ("all", 8, 4, "One person checked every message. The mistakes of this person are not measured."),
])
def test_levels(tmp_path: Path, level: str, labels: int, main: int, limit: str) -> None:
    t = Trial(tmp_path, auto=True)
    setup(t, level)
    # Two messages per group fall below the threshold. Only the main sorter calls them wrong.
    flagged = [g["record_id"] for g in t.log("records") if g["layout"] == 0]
    script = tmp_path / "sort.py"
    script.write_text(f'''
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if call["record_id"] in {flagged!r} and call["role"] == "sorter":
        row["text"] = '{{"cup":"blue","confidence":75}}'
    return row
''')
    t.provider = f"fake:{script}"
    t.measure()
    sample = t.work / "closed/sample-1.json"
    first = sample.read_bytes()
    t.measure()
    assert first == sample.read_bytes()
    assert len(json.loads(first)) == labels
    if labels:
        data = t.cli("label", "--show", expect="SHOWN")["data"]
        assert set(data) == {"number", "text", "left"} and data["left"] == labels
        t.report("--look", "LABELS_MISSING")
        t.labels("blue", labels)
    else:
        t.cli("label", expect="NOTHING_TO_SORT")
        assert "label" not in t.cli("next", expect="NEXT")["data"]["done"]
    assert t.log("ledger")[-1]["reserved"] == 0
    history = git(t.remote, "log", "-p", "--all", "--", "steps.jsonl", "README.md")
    public = t.work / "public"
    for text in (history, (public / "report.tex").read_text(), (public / "README.md").read_text()):
        for private in ("confidence", "flagged", "sorter_wrong", "flag_low", "The coin is under red."):
            assert private not in text
    assert not (public / "report.json").exists()
    data = finish(t)
    assert data["result"] == "not_found" and data["look"] == 1 and data["status"] == "confirmatory"
    assert data["sentence"].endswith("Mistakes of the sorting could also hide a difference.")
    for g in data["groups"].values():
        assert g["main_wrong"] == main
        assert g["flagged"] == g["flag_low"] == g["flag_disagree"] == 2
        assert g["flag_failed"] == g["flag_changed"] == 0
        assert g["sorter_wrong"] == 2 and g["sorter_2_wrong"] == g["sorter_3_wrong"] == 0
        assert g["third_read"] == g["third_changed"] == g["third_added"] == 2
        assert g["third_missed"] == g["sorter_3_failed"] == 0
        assert g["flagged_checked"] == g["flagged_changed"] == g["flagged_missed"] == (2 if labels else 0)
        assert g["hand_checked"] == labels // 2
        if level == "random":
            assert g["random_mistakes"] == g["random_checked"] == g["random_upper"] == 1
        if level == "all":
            assert g["agreed"] == g["added"] == 0 and g["missed"] == 4
        if level == "automatic":
            assert g["unflagged"] == 2 and g["unflagged_wrong"] == 0
    with (public / "table.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert sum(r["main_wrong"] == "True" for r in rows) == main * 2
    assert sum(r["sorter_confidence"] == "75" for r in rows) == 4
    for name in ("report.md", "report.tex"):
        text = (public / name).read_text()
        opening = text.split("Results", 1)[0]
        for group, row in t.plan["sorting"]["supposes"].get("groups", {}).items():
            assert f"In {group}, we suppose about 1 mistake in 100 messages. {row['source']}" in opening
        assert "are enough for the interval to contain zero" not in opening
        assert "So mistakes of the sorting alone could explain this result." not in opening
        assert limit in text
        assert "No confidence number was tested for this question." in text
        assert "The interval does not count the mistakes of the sorting." in text
        assert "The numbers that flag a message were chosen before the sorting" in text
        assert "The first look uses model counts" not in text


def test_retries_and_independent_sorters(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["checks"][1]["limit"] = 1
    setup(t, "automatic")
    script = tmp_path / "failure.py"
    script.write_text('''
import json
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if not call["record_id"].startswith("known-"):
        role = call["role"]
        if role == "sorter":
            row["text"] = json.dumps(dict(cup="blue", confidence=[True, 76.0, 76][attempt-1]))
        if role == "sorter_2":
            row["text"] = json.dumps(dict(cup="blue", confidence=[-1, 101, "85"][attempt-1]))
        if role == "sorter_3":
            row["text"] = '{"cup":"red"}'
    return row
''')
    t.provider = f"fake:{script}"
    t.measure()
    sent = [r for r in t.log("calls") if r["event"] == "sent" and r["role"].startswith("sorter")
            and not r["record_id"].startswith("known-")]
    assert len(sent) == 8 * 4 * 3
    assert all(r["messages"] == sent[0]["messages"] for r in sent)
    for result in t.log("results"):
        assert result["flags"] == ["failed"] and result["model_value"] == "blue"
        assert result["votes"]["sorter"]["confidence"] == 76
    data = finish(t)
    for g in data["groups"].values():
        assert g["main_wrong"] == g["sorter_2_failed"] == g["sorter_3_failed"] == 4


def test_level_change_is_exploratory(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    setup(t, "automatic")
    t.measure()
    t.plan["sorting"]["level"] = "all"
    t.revise("add hand checking")
    t.measure()
    t.labels("red", 8)
    data = finish(t)
    assert data["status"] == "exploratory"
    assert "sorting" in data["freezes"][-1]["changes"]


def test_examples_share_calculation_and_legacy_files_stay_closed(tmp_path: Path) -> None:
    assert len({Path("studies", folder, "functions.py").read_bytes()
                for folder in ("example", "example-short", "example-auto")}) == 1
    t = Trial(tmp_path, short=True)
    t.small()
    t.start()
    t.run()
    t.measure()
    assert not any("votes" in row or "flags" in row for row in t.log("results"))
    assert not any(c["role"] in ("sorter_2", "sorter_3") for c in t.log("calls"))
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert "sorting" not in t.public()
    assert "main_wrong" not in t.public()["groups"]["note"]
    assert "votes" not in (t.work / "closed/table.csv").read_text()


@pytest.mark.parametrize(("threshold", "outcome"), [(75, "found"), (76, "fragile")])
def test_conditional_conclusion(tmp_path: Path, threshold: int, outcome: str) -> None:
    t = Trial(tmp_path, auto=True)
    sorting = t.plan["sorting"]
    sorting["solid_from"]["mistakes_in_100"] = threshold
    sorting["supposes"]["groups"]["note"]["mistakes_in_100"] = 75
    setup(t, "automatic")
    high = [g["record_id"] for g in t.log("records") if g["group"] == "plain"]
    script = tmp_path / "difference.py"
    script.write_text(f'''
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if call["record_id"] in {high!r} and call["role"].startswith("sorter"):
        row["text"] = '{{"cup":"blue","confidence":98}}'
    return row
''')
    t.provider = f"fake:{script}"
    t.measure()
    data = finish(t)
    assert data["result"] == outcome and data["gap_range"] == [1, 1]
    assert data["sentence"] == (t.plan["sentences"][outcome].rstrip(".") +
                                ", if the sorting makes fewer than 75.0 mistakes in 100 messages in one group only.")
    for case in data["sorting"]["erase"].values():
        assert case["zero"] == 4 and case["interval"] == 3
    for name in ("report.md", "report.tex"):
        text = (t.work / "public" / name).read_text()
        assert t.plan["sentences"]["found"] not in text
        opening = text.split("Results")[0]
        for field in (data["sentence"], sorting["solid_from"]["reason"], sorting["supposes"]["similar"],
                      sorting["supposes"]["other"][0], sorting["supposes"]["groups"]["note"]["source"],
                      "sceptical", "So mistakes of the sorting alone could explain this result."):
            assert field in opening


def test_too_many_lost_has_no_condition(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.small()
    t.start()
    provider = tmp_path / "lost.py"
    provider.write_text('from tests.fake import reply as normal\n'
                        'def reply(call, attempt): return dict(normal(call, attempt), text="")\n')
    t.provider = f"fake:{provider}"
    t.run()
    t.measure(expect="TOO_MANY_LOST")
    t.report("--final")
    data = t.public()
    assert data["sentence"] == t.plan["sentences"]["too_many_lost"]
    assert "erase" not in data["sorting"]


def test_flagged_empty_sample_goes_to_look(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    setup(t, "flagged")
    t.measure()
    assert "Next — Notes sorted by hand" not in (t.work / "public/README.md").read_text()
    assert finish(t)["groups"]["plain"]["flagged"] == 0


def test_sensitivity_reuses_interval_without_recalculating_priors(monkeypatch: pytest.MonkeyPatch) -> None:
    study = Study(Path("studies/example-auto"))

    def unexpected() -> None:
        pytest.fail("Only the endpoints are needed to erase the result.")

    monkeypatch.setattr(study.functions, "NormalDist", unexpected)
    groups = {"plain": Counts(100, 95, 5, {}, 0, sorting={"main_wrong": 53}),
              "note": Counts(100, 92, 8, {}, 0, sorting={"main_wrong": 14})}
    check = sensitivity(study, groups)
    assert check["condition_in_100"] == 19.5
    assert [row["zero"] for row in check["erase"].values()] == [39, 38]
    assert [row["interval"] for row in check["erase"].values()] == [19, 18]
    assert groups["plain"].sorting["main_wrong"] == 53


def test_unmodified_example_needs_no_hand_step(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True, guided=True)
    t.cli("check")
    t.freeze()
    t.run()
    t.measure()
    assert finish(t)["groups"]["plain"]["hand_checked"] == 0
    assert not t.log("labels")


def test_only_the_kept_main_vote_can_flag_a_change(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.plan["sorting"]["sorters"].pop()
    del t.plan["models"]["sorter_2"], t.plan["if_a_helper_fails"]["sorter_2"]
    setup(t, "automatic")
    restored = [g["record_id"] for g in t.log("records") if g["layout"] == 0]
    script = tmp_path / "changed.py"
    script.write_text(f'''
import json
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    if not call["record_id"].startswith("known-"):
        if call["role"] == "sorter":
            last = "red" if call["record_id"] in {restored!r} else "blue"
            cup, confidence = [("red", 20), ("blue?", 80), (last, 92)][call["turn"] - 1]
            row["text"] = json.dumps(dict(cup=cup, confidence=confidence))
        if call["role"] == "sorter_3":
            row["text"] = '{{"cup":"blue","confidence":5}}'
    return row
''')
    t.provider = f"fake:{script}"
    t.measure()
    for r in t.log("results"):
        fixed = r["record_id"] in restored
        assert r["flags"] == ([] if fixed else ["changed"])
        assert r["votes"]["sorter"]["confidence"] == (92 if fixed else 80)
        assert ("sorter_3" in r["votes"]) != fixed
    for g in finish(t)["groups"].values():
        assert g["flag_changed"] == g["third_missed"] == g["main_wrong"] == 2
        assert g["unflagged_wrong"] == g["sorter_wrong"] == 0
