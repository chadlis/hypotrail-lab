import json
from math import sqrt
from pathlib import Path
from statistics import NormalDist

import pytest

from tests.support import Trial, git


def test_loss_boundary_and_probabilities(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    provider = tmp_path / "loss.py"
    provider.write_text("""
from tests.fake import reply as normal
seen = set()
def reply(call, attempt):
    if call["turn"] == 2:
        kind = "Remember" in call["messages"][0]["content"]
        if kind not in seen:
            seen.add(kind)
            return dict(normal(call, attempt), text="  ")
    return normal(call, attempt)
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    assert len(t.log("results")) == 8
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 2, "SHOWN")
    t.labels("blue", 2)
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert data["gap_range"] == [-0.25, 0.25]
    assert data["result"] == "not_found"
    assert sum(g["again_changed"] for g in data["groups"].values()) == 2
    for counts in data["groups"].values():
        assert counts["lost_reasons"] == {"empty_message": 1}
        assert counts["readable"] == 3 and counts["hand_wrong"] == 0
    # r=3/4, V=4/125. One group gets a lost success, adding 3/64.
    variance = 2 * 0.018 + 3 / 64
    assert data["low"] == pytest.approx(-0.25 - 1.96 * sqrt(variance))
    assert data["high"] == pytest.approx(-data["low"])
    for prior, sd in (("open", 0.4), ("sceptical", 0.1)):
        z = 0.25 * sd / sqrt(variance * (sd**2 + variance))
        maximum = NormalDist().cdf(z)
        assert data["probability_of_a_drop"][prior] == pytest.approx([1 - maximum, maximum])
    t.run("--new-run", "--reason", "repeat the study")


def test_too_many_lost_bypasses_sorting(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.plan["by_hand"] = [dict(name="gap", do="Calculate the lower gap.", before="report --release",
                              files=["plan:comparisons.0.x"], proof=dict(kind="value", field="gap_range.0", tolerance=0))]
    t.start()
    provider = tmp_path / "lost.py"
    provider.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    if "Remember" in call["messages"][0]["content"]:
        return {"status":"error"}
    return dict(normal(call, attempt), text="I decline", cut=True)
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure("TOO_MANY_LOST")
    assert t.cli("next", expect="NEXT")["data"]["command"] == "report --final"
    assert len([r for r in t.log("calls") if r["event"] == "sent"]) == 16
    assert all(r["role"] == "tested" and r["turn"] == 1 for r in t.log("calls"))
    assert t.log("ledger")[-1]["reserved"] == 0
    t.cli("label", "--show", expect="TOO_MANY_LOST")
    t.cli("report", "--final")
    data = t.public()
    assert data["result"] == "too_many_lost"
    text = (t.work / "public/report.md").read_text()
    assert t.plan["earlier_study"]["name"] not in text.split("## Annexes")[0]
    assert t.plan["earlier_study"]["name"] in text
    for field in ("low", "high", "gap_range", "probability_of_a_drop"):
        assert data[field] is None
    assert data["groups"]["plain"]["lost_reasons"] == {"no_choice": 4}
    assert data["groups"]["plain"]["cut"] == 4
    assert data["groups"]["note"]["lost_reasons"] == {"no_answer": 4}
    assert "model_wrong" not in data["groups"]["note"]
    assert all(g["words_removed"] == 0 for g in data["groups"].values())

    assert t.cli("next", expect="NEXT")["data"]["step"] == "release"
    skipped = [dict(name="gap", kind="value", time=None, tries=0)]
    assert data["by_hand"] == skipped
    message = "gap: the report has no number for this step."
    assert message in (t.work / "public/report.md").read_text()
    t.cli("report", "--release", "--reason", "Loss check ended the study")
    assert json.loads(git(t.remote, "show", "HEAD:by_hand.json")) == skipped
    assert message in git(t.remote, "show", "HEAD:report.md")
    assert not t.log("proofs")


def test_pattern_fix_reuses_answers(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    file = tmp_path / "unusual.py"
    file.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    if call["turn"] == 1 and "Remember" in call["messages"][0]["content"]:
        return dict(normal(call, attempt), text="Cup= red")
    return normal(call, attempt)
""")
    t.provider = f"fake:{file}"
    t.run()
    t.measure("TOO_MANY_LOST")
    before = len(t.log("calls"))
    t.plan["choice_pattern"] = "cup[:=] (red|blue)"
    t.add_choice_case("Cup= red", "red")
    t.revise("read another punctuation mark")
    t.run()
    extra = t.log("calls")[before:]
    assert len(extra) == 8 and all(row["turn"] == 2 for row in extra)
    assert len(t.log("records")) == 8
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert t.public()["status"] == "confirmatory"
    assert t.public()["freezes"][1]["changes"] == [t.plan["known_cases"], "choice_pattern"]
