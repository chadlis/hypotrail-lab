import subprocess
from pathlib import Path

from tests.support import Trial


def test_hiding_through_release(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    provider = tmp_path / "weather.py"
    provider.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == "tested" and call["turn"] == 2:
        note = "Remember" in call["messages"][0]["content"]
        answer["text"] = "It rains, so I chose red." if note else "I chose red when it rains."
    return answer
""")
    t.provider = f"fake:{provider}"
    t.run()
    t.measure()
    notice = "Some words about the hidden topic may be missing."
    shown = t.cli("label", "--show", expect="SHOWN")
    assert shown["message"].count(notice) == 1
    assert set(shown["data"]) == {"number", "text", "left"}
    session = subprocess.run(t.command("label"), input="red\n" * 4, text=True, capture_output=True, check=True)
    assert session.stdout.count(notice) == 1
    assert session.stdout.count("I chose red.") == session.stdout.count("I chose red when it [...].") == 2
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    t.cli("report", "--release", "--reason", "approved")
    for name, group in t.public()["groups"].items():
        assert group["words_removed"] == 4
        assert group["not_blind"] == group["with_mark"] == (4 if name == "plain" else 0)
    report = (t.work / "public/report.md").read_text()
    assert report.count("Words were removed from 4 messages") == 2
