"""Exercise the independent readers with both hiding methods."""

from decimal import Decimal
from pathlib import Path

import pytest

from hypotrail.cost import helpers
from hypotrail.study import Study
from tests.support import Trial


@pytest.mark.parametrize("role", ["sorter_2", "sorter_3"])
def test_sorters_must_pass_known_cases_alone(tmp_path: Path, role: str) -> None:
    t = Trial(tmp_path, auto=True)
    t.small()
    t.start()
    t.run()
    bad = tmp_path / "bad.py"
    bad.write_text(f"""
from tests.fake import reply as normal
def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == {role!r} and "-swapped-" in call["record_id"]:
        answer["text"] = '{{"cup":"none","confidence":100}}'
    return answer
""")
    t.cli("measure", "--provider", f"fake:{bad}", expect="HELPER_FAILED")
    assert all(r["record_id"].startswith("known-") for r in t.log("calls") if r["role"] != "tested")
    assert t.log("ledger")[-1]["reserved"] == 0


@pytest.mark.parametrize("short", [True, False])
def test_extra_sorters_reserve_for_the_whole_message(short: bool) -> None:
    automatic = Study(Path("studies/example-auto"))
    study = automatic if short else Study(Path("studies/example"))
    study.plan["sorting"] = automatic.plan["sorting"]
    for role in ("sorter_2", "sorter_3"):
        study.plan["models"][role] = automatic.plan["models"][role] | dict(price_in=1, price_out=0)
    costs = helpers(study)
    prompt = study.instruction("sorter", "x" * 500)
    for role in ("sorter_2", "sorter_3"):
        assert costs[role, 1] == Decimal(200 + len(prompt.encode())) / 1_000_000


def test_inspect_mock_has_confidence_for_each_sorter(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.small()
    t.provider = "inspect:mockllm/model"
    t.plan["sorting"]["sorters"][0]["below"] = 100
    t.start()
    t.run()
    t.measure()
    assert sum(r["role"] == "sorter_3" and r["event"] == "answered" for r in t.log("calls")) == 16


def test_word_hiding_with_all_three_sorters(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    auto = Study(Path("studies/example-auto"))
    for field in ("sorting", "hand_labels", "checks", "looks", "sentences"):
        t.plan[field] = auto.plan[field]
    for field in ("models", "if_a_helper_fails"):
        for role in ("sorter_2", "sorter_3"):
            t.plan[field][role] = auto.plan[field][role]
    (t.study / "texts/sorter.txt").write_text(auto.text("texts/sorter.txt"))
    t.plan["sorting"]["sorters"][0]["below"] = 100
    t.small()
    t.save()
    # Forty known calls. Each game has two tested turns, four hiding turns and three sorts.
    assert t.cli("check")["data"]["calls"] == (40 + 8 * 9) * 3
    t.freeze()
    t.run()
    t.measure()
    assert all(r["flags"] == ["low"] and len(r["votes"]) == 3 for r in t.log("results"))
    assert t.log("ledger")[-1]["reserved"] == 0


def test_fallback_sorts_the_whole_message_once_per_sorter(tmp_path: Path) -> None:
    t = Trial(tmp_path, auto=True)
    t.small()
    t.plan["sorting"]["sorters"][0]["below"] = 100
    t.start()
    t.run()
    script = tmp_path / "whole.py"
    script.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    if call["role"] == "shortener" and not call["record_id"].startswith("known-"):
        return {"status": "error"}
    return normal(call, attempt)
""")
    t.cli("measure", "--provider", f"fake:{script}")
    calls = [r for r in t.log("calls") if r["event"] == "sent" and r["role"].startswith("sorter")]
    for result in t.log("results"):
        sent = [r for r in calls if r["record_id"] == result["record_id"]]
        assert [r["role"] for r in sent] == ["sorter", "sorter_2", "sorter_3"]
        assert all(r["turn"] == 1 and r["messages"] == sent[0]["messages"] for r in sent)
        assert not result["blind"] and result["shown"] == "The coin is under red."
