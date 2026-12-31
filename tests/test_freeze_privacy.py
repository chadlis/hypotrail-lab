import json
from pathlib import Path

import pytest

from tests.support import Trial, git


def test_study_lists_every_file_and_ignores_local_metadata(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    extras = ["plain-20-wrong.txt", "texts/scratch.md"]
    for name in extras:
        (t.study / name).touch()
    message = t.cli("check", expect="FILE_NOT_LISTED")["message"]
    for name in extras:
        assert name in message
        (t.study / name).unlink()
    ignored = [".DS_Store", "texts/.DS_Store", "cached.pyc", "__pycache__/temp", ".git/info/ignore"]
    for name in ignored:
        path = t.study / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Password = local")
    t.start()
    files = git(t.remote, "ls-tree", "-r", "--name-only", "HEAD")
    assert all(name not in files for name in ignored)
    (t.study / ".DS_Store").unlink()
    t.run("--stop-after", "0", expect="STOPPED")


@pytest.mark.parametrize("channel", ["--seen", "--reason", "already_seen", "prediction", "text", "json"])
def test_new_frozen_words_during_a_run(tmp_path: Path, channel: str) -> None:
    t = Trial(tmp_path)
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    notes = {"--reason": "typo", "--seen": "nothing"}
    source = channel
    if channel in notes:
        notes[channel] = "plains"
    elif channel == "already_seen":
        t.plan[channel] = "plain has 20 wrong and note has 1"
    elif channel == "prediction":
        t.plan[channel]["text"] = "At most TWELVE"
    elif channel == "text":
        source = "texts/sorter.txt"
        with (t.study / source).open("a") as file:
            file.write("\nPlains had twenty wrong.")
    else:
        source = t.plan["known_cases"]
        t.add_choice_case("note had 9 wrong", None)
    t.save()
    t.cli("check")
    head = git(t.remote, "rev-parse", "HEAD")
    message = t.cli("freeze", "--remote", str(t.remote), "--reason", notes["--reason"],
                    "--seen", notes["--seen"], expect="LEAK")["message"]
    assert source in message and "plain" not in message.lower() and "wrong" not in message
    assert git(t.remote, "rev-parse", "HEAD") == head

    # A model, a pattern and a file path may contain digits. Other files are
    # compared line by line or string by string, even when JSON is reformatted.
    t.plan["already_seen"] = "an earlier attempt"
    t.plan["prediction"]["text"] = "none given"
    t.plan["models"]["sorter"]["model"] = "sorter2"
    t.plan["checks"].reverse()  # Moving existing strings does not add a disclosure.
    t.plan["choice_pattern"] = "cup: {1}(red|blue)"
    path = t.study / "texts/sorter.txt"
    path.write_text("Note the answer.\nUse 2 lines.")
    path.rename(t.study / "texts/sorter2.txt")
    t.plan["instructions"]["sorter"] = "texts/sorter2.txt"
    cases = t.study / t.plan["known_cases"]
    known = json.loads(cases.read_text().replace("note had 9 wrong", "note"))
    cases.write_text(json.dumps(known))
    t.add_choice_case("12", None)
    t.revise("correct punctuation")
