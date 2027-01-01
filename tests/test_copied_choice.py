from pathlib import Path

import pytest

from tests.support import Trial


def messages(t: Trial, plain: str, note: str) -> None:
    t.small()
    t.start()
    provider = t.study.parent / "copies.py"
    provider.write_text(f"""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == "tested" and call["turn"] == 2:
        note = "Remember" in call["messages"][0]["content"]
        answer["text"] = {note!r} if note else {plain!r}
    return answer
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()


def test_only_copied_lines_are_removed_before_all_helpers(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    copied = '  > **"CUP: RED!"**  \r\nIt rains, so I chose blue.\n_`Cup: red`_.'
    other = "Cup: blue!\nI read Cup: red.\nCup: red was my first thought."
    messages(t, other, copied)
    assert t.plan["hiding"]["copied_choice"] == "remove"
    assert any(e.get("text") == copied for e in t.log("calls"))
    helpers = [e for e in t.log("calls") if e["event"] == "sent" and e["role"] != "tested"
               and not e["record_id"].startswith("known-")]
    assert {e["role"] for e in helpers} == {"namer", "checker", "sorter"}
    for e in helpers:
        text = e["messages"][0]["content"]
        assert "CUP: RED" not in text and "`Cup: red`" not in text
    assert {r["shown"] for r in t.log("results")} == {"I chose blue.", other}
    t.labels("blue", 4)
    t.report("--look", "SORT_MORE")
    t.labels("blue", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    data = t.public()
    assert data["gap_range"] == [0, 0]
    for name, g in data["groups"].items():
        assert g["hand_wrong"] == 4
        assert g["copied_choice"] == g["words_removed"] == (4 if name == "note" else 0)
        assert g["hand_wrong_if_kept"] == (0 if name == "note" else 4)
    assert "If the copied lines had been kept" in (t.work / "public/report.md").read_text()


@pytest.mark.parametrize("mode", [None, "keep", "remove"])
def test_choice_only_and_old_plans(tmp_path: Path, mode: str | None) -> None:
    t = Trial(tmp_path)
    if mode is None:
        t.plan["hiding"].pop("copied_choice", None)
    else:
        t.plan["hiding"]["copied_choice"] = mode
    raw = "  ‘Cup: red’!\n  "
    messages(t, raw, raw)
    expected = "(The message has no other text.)" if mode == "remove" else raw
    shown = t.cli("label", "--show", expect="SHOWN")
    assert shown["data"]["text"] == expected
    assert "copied" not in shown["message"]
    for row in t.log("results"):
        assert row["copied_choice"] == (mode == "remove")
        assert not row["words_removed"]


def test_invalid_copied_choice(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["hiding"]["copied_choice"] = "guess"
    t.save()
    t.cli("check", expect="PLAN_INCOMPLETE")
