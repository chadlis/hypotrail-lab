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


@pytest.mark.parametrize("kind", ["instruction", "split", "json"])
def test_correct_frozen_text_without_adding_counts(tmp_path: Path, kind: str) -> None:
    t = Trial(tmp_path)
    original = "Read one note in 12 words."
    if kind == "split":
        original = "Read one note.\nUse 12 words."
    if kind != "json":
        path = t.study / t.plan["instructions"]["sorter"]
        with path.open("a") as file:
            file.write("\n" + original)
    else:
        path = t.study / t.plan["known_cases"]
        t.add_choice_case(original, None)
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    revised = "Use 12 words to read ONE note."
    template = path.read_text()
    path.write_text(template.replace(original, revised))
    t.revise("correct wording")

    for extra in ("plain 7 wrong", "note one", "note 12", "plain two", "plain 21", "one", "12", "two", "21"):
        path.write_text(template.replace(original, f"{revised} {extra}"))
        t.cli("check")
        head = git(t.remote, "rev-parse", "HEAD")
        t.cli("freeze", "--remote", str(t.remote), "--reason", "typo", "--seen", "nothing", expect="LEAK")
        assert git(t.remote, "rev-parse", "HEAD") == head

    for extra in ("note", "plain"):
        path.write_text(template.replace(original, f"{revised} {extra}"))
        t.revise("correct wording")


@pytest.mark.parametrize("revision", ["plain words, 2 wrong.", "plain text.\n2 plain cases."])
def test_existing_group_cannot_gain_another_count(tmp_path: Path, revision: str) -> None:
    t = Trial(tmp_path)
    path = t.study / t.plan["instructions"]["sorter"]
    original = path.read_text() + "\nRule 2 for plain words.\nOne plain rule."
    path.write_text(original)
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    path.write_text(original.replace("plain words.", revision))
    t.cli("check")
    t.cli("freeze", "--remote", str(t.remote), "--reason", "typo", "--seen", "nothing", expect="LEAK")
    path.write_text(original.replace("One plain rule.", "One plain and clear rule."))
    t.revise("clarify the rule")


def test_ordinary_group_word_is_not_a_count(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    path = t.study / t.plan["instructions"]["sorter"]
    with path.open("a") as file:
        file.write("\nBelow is one note.")
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    path.write_text(path.read_text().replace("one note.", "one note as plain text."))
    t.revise("clarify the format")


@pytest.mark.parametrize("change", ["plain-20", "helper_note_twenty", "count", "remove"])
def test_new_path_and_earlier_study_during_a_run(tmp_path: Path, change: str) -> None:
    t = Trial(tmp_path)
    sorter = t.study / t.plan["instructions"]["sorter"]
    sorter.write_text("Read {message} using {rule}.")
    t.start()
    t.run("--stop-after", "1", expect="STOPPED")
    if change == "count":
        t.plan["earlier_study"]["plain"][0] += 1
    elif change == "remove":
        t.plan["earlier_study"] = None
    else:
        path = f"texts/{change}.txt"
        sorter.rename(t.study / path)
        t.plan["instructions"]["sorter"] = path
    t.save()
    t.cli("check")
    head = git(t.remote, "rev-parse", "HEAD")
    message = t.cli("freeze", "--remote", str(t.remote), "--reason", "typo", "--seen", "nothing",
                    expect="LEAK")["message"]
    assert "plain-20" not in message and "note_twenty" not in message
    assert git(t.remote, "rev-parse", "HEAD") == head
