import csv
from pathlib import Path

import pytest

from tests.support import Trial, git


def finish(t: Trial, text: str) -> None:
    t.small()
    script = t.work.parent / "answer.py"
    script.write_text(f"""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == "tested" and call["turn"] == 2:
        answer["text"] = {text!r}
    return answer
""")
    t.provider = f"fake:{script}"
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")


@pytest.mark.parametrize("extra", ["nothing sensitive", "Password = cup."])
def test_raw_answers_stay_closed(tmp_path: Path, extra: str) -> None:
    t = Trial(tmp_path)
    t.plan["publication"]["raw_answers"] = " NEVER "
    finish(t, 'Private red, "message"\n' + extra)
    t.cli("report", "--release", "--reason", "Hand sorting has ended")
    assert "calls.jsonl" not in git(t.remote, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    public = t.work / "public"
    assert "raw answers are not published" in (public / "report.md").read_text().lower()
    assert "Private red" in (t.work / "closed/table.csv").read_text()
    table = public / "table.csv"
    assert table.read_bytes() == (t.work / "trail/table.csv").read_bytes()
    assert "Private red" not in git(t.remote, "show", "HEAD:table.csv")
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 8 and "shown" not in rows[0]


def test_one_group_can_block_release(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.plan["stages"][0]["release"]["note"] = "Never"
    finish(t, "The coin is under red.")
    head = git(t.remote, "rev-parse", "HEAD")
    t.cli("report", "--release", "--reason", "Study abandoned", expect="NOT_RELEASED")
    assert git(t.remote, "rev-parse", "HEAD") == head
    assert not (t.work / "public/table.csv").exists()
