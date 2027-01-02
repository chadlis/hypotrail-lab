import json
from pathlib import Path

from hypotrail.measure import trace
from hypotrail.study import State, Study
from tests.support import Trial


def test_point_names_are_checked_and_scored_without_stopping_the_study(tmp_path: Path) -> None:
    t = Trial(tmp_path, votes=True)
    t.small()
    path = t.study / t.plan["known_cases"]
    cases = json.loads(path.read_text())
    cases["sorter"]["first"][0]["points"] = ["old-cup"]
    path.write_text(json.dumps(cases))
    t.start()
    t.run()
    script = tmp_path / "points.py"
    script.write_text('''
import json
from tests.fake import reply as normal

def reply(call, attempt):
    row = normal(call, attempt)
    role = call["role"]
    if role.startswith("sorter"):
        answer = json.loads(row["text"])
        message = call["messages"][0]["content"].rsplit("Message: ", 1)[1].strip()
        answer["points"] = []
        if "last" in message.lower():
            answer["points"] = ["old-cup"] if role == "sorter_2" else ["unknown"]
        elif role == "sorter_2" and message in ("The coin is under red.", "Good luck!"):
            answer["points"] = ["old-cup"]
        elif role == "sorter" and not call["record_id"].startswith("known-"):
            answer["points"] = [["unknown"], "old-cup", []][attempt - 1]
        row["text"] = json.dumps(answer)
    return row
''')
    t.provider = f"fake:{script}"
    t.measure()
    games = [c for c in t.log("calls") if c["event"] == "answered" and c["role"] == "sorter"
             and not c["record_id"].startswith("known-")]
    assert len(games) == 8 * 2 * 3
    for row in t.log("results"):
        assert row["votes"]["sorter"]["points"] == []
        assert row["votes"]["sorter_2"]["points"] == ["old-cup"]
    stats = trace(Study(t.study), State.load(t.work))["old-cup"]
    assert stats["sorter"] == stats["sorter_3"] == dict(tests=2, named=0, known=3, mistakes=0, reliable=False)
    assert stats["sorter_2"] == stats["either"] == dict(tests=2, named=2, known=3, mistakes=1, reliable=False)
    assert t.log("ledger")[-1]["reserved"] == 0
