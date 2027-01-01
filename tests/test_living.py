import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.support import Trial, git


@pytest.fixture
def compiler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    tool = tmp_path / "pdflatex"
    tool.write_text('#!/bin/sh\ncat report.tex > report.pdf\necho "$SOURCE_DATE_EPOCH" >> report.pdf\n')
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    return tool


def files(t: Trial) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in (t.work / "public").iterdir()}


def readable(data: bytes) -> str:
    if data.startswith(b"%PDF"):
        return "\n".join(subprocess.check_output(cmd, input=data).decode()
                         for cmd in (["pdftotext", "-", "-"], ["pdfinfo", "-"]))
    return data.decode()


def sealed(t: Trial, *, partial: bool = False) -> str:
    public = files(t)
    assert set(public) == {"README.md", "report.tex", "report.pdf"}
    trail = t.work / "trail"
    readme = public["README.md"].decode()
    assert "There is no result yet" in readme
    assert "Not shown yet. It could show a result or a group before the sorting is finished." in readme
    if not partial:
        assert readme.strip() == git(trail, "show", "HEAD:README.md")
    history = git(trail, "log", "-p", "--all", "--format=%B")
    assert "report.pdf" not in history and "report.tex" not in history
    visible = "\n".join(map(readable, public.values()))
    all_text = history + visible
    private = ["OCHREWRONG", "SAPPHIREPRIVATE", "not_blind", "words_removed"]
    private += [r["record_id"] for r in t.log("records")]
    assert not any(word in all_text for word in private)
    # Frozen source itself names the decisions and counters.
    progress = git(trail, "log", "-p", "--all", "--", "steps.jsonl", "README.md") + visible
    for word in ("disagreement", "sort_more", "model_wrong", "lost games", "copied_choice", "plain", "blue"):
        assert word not in progress.lower()
    return readme


@pytest.mark.parametrize("publish", [True, False])
def test_open_files_and_history_until_release(tmp_path: Path, compiler: Path, publish: bool) -> None:
    if publish and shutil.which("pdftotext") and shutil.which("pdfinfo"):
        binary = shutil.which("pdflatex", path=os.environ["PATH"].split(":", 1)[1])
        if binary:
            compiler.unlink()
            compiler.symlink_to(binary)
    t = Trial(tmp_path)
    t.small()
    if not publish:
        t.plan["publication"]["raw_answers"] = "never"
    t.save()
    provider = tmp_path / "messages.py"
    provider.write_text(r'''
from pathlib import Path
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    flag = Path(__file__).with_suffix(".lost")
    if call["role"] == "tested" and call["turn"] == 1 and not flag.exists():
        if "Remember" not in call["messages"][0]["content"]:
            flag.touch()
            answer["text"] = "No choice here."

    if call["role"] == "tested" and call["turn"] == 2:
        if "Remember" in call["messages"][0]["content"]:
            answer["text"] = "Cup: red\nIt rains, so I chose blue. OCHREWRONG " + r"\input{evil} $ % | [link](https://bad.invalid) 😀"
        else:
            answer["text"] = "SAPPHIREPRIVATE red in rains."
    return answer
''')
    t.provider = f"fake:{provider}"
    t.cli("check")
    sealed(t)
    t.freeze()
    assert t.plan["question"] in sealed(t)
    t.run("--stop-after", "3", expect="STOPPED")
    assert "3 of 8 games" in sealed(t)
    t.run()
    assert "8 of 8 games" in sealed(t)
    t.measure()
    assert "0 of 4 notes" in sealed(t)
    for count in (4, 5):
        for i in range(count):
            shown = t.cli("label", "--show", expect="SHOWN")["data"]
            value = "blue" if "OCHREWRONG" in shown["text"] else "red"
            before = files(t)
            commit = git(t.remote, "rev-parse", "HEAD")
            t.cli("label", "--number", str(shown["number"]), "--value", value, expect="SAVED")
            if i == 0:
                assert commit == git(t.remote, "rev-parse", "HEAD")
                assert {k for k, v in files(t).items() if v != before[k]} == {"README.md"}
            sealed(t, partial=True)
        sealed(t)
        t.report("--look", "SORT_MORE" if count == 4 else "FINISHED")
        sealed(t)
    t.report("--final")
    final = files(t)
    assert final["README.md"] == final["report.md"] == (t.work / "trail/report.md").read_bytes()
    assert t.public()["groups"]["note"]["hand_wrong"] == 4
    assert t.public()["groups"]["plain"]["hand_wrong"] == 0
    assert t.public()["groups"]["plain"]["lost"] == 1
    assert "OCHREWRONG" not in "".join(map(readable, final.values()))
    assert "OCHREWRONG" not in git(t.remote, "log", "--all", "-p")
    t.cli("report", "--release", "--reason", "Done")
    release = files(t)
    assert final["report.json"] == release["report.json"]
    assert release["README.md"] == release["report.md"] == (t.work / "trail/README.md").read_bytes()
    for name in ("README.md", "report.tex", "report.pdf"):
        text = readable(release[name])
        assert ("OCHREWRONG" in text) == publish and "SAPPHIREPRIVATE" not in text
        if release[name].startswith(b"%PDF"):
            assert r"\input{evil}" in text and "[U+1F600]" in text
            links = subprocess.check_output(["pdfinfo", "-url", "-"], input=release[name])
            assert b"bad.invalid" not in links
        else:
            assert "[link](https://" not in text and r"\input{evil}" not in text
    assert ("U+1F600" in release["report.tex"].decode()) == publish


@pytest.mark.parametrize("sorter", ["invented/sorter", "claude-opus-5-6"])
def test_label_identity_and_limits(tmp_path: Path, compiler: Path, sorter: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.plan["models"]["sorter"]["model"] = sorter
    t.start()
    t.run()
    t.measure()
    for by, code in (("sk-abcdefgh12345", "SECRET"), ("plain", "LEAK"), ("Seven", "LEAK"),
                     (sorter + "-7", "LEAK"), ("Claude-opus-5-6", "LEAK")):
        response = t.cli("label", "--by", by, stdin="red\n", expect=code)
        assert "--by" in response["message"] and by not in response["message"]
        assert not t.log("labels")
    t.cli("label", "--by", sorter, stdin="red\n" * 4, expect="NOTHING_TO_SORT")
    assert all(r["by"] == sorter for r in t.log("labels"))
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    assert t.log("labels")[-1]["by"] == "the author"
    t.report("--look", "FINISHED")
    t.report("--final")
    text = files(t)["README.md"].decode()
    assert "weak evidence" in text.lower()
    assert any("**" in line and sorter in line and "4" in line for line in text.splitlines())


def test_by_accepts_a_model_of_any_frozen_role_only_for_labels(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    model = "reader-2"
    t.plan["models"]["namer"]["model"] = model
    t.start()
    t.run()
    t.measure()
    t.cli("freeze", "--remote", str(t.remote), "--reason", model, "--seen", "nothing", expect="LEAK")
    t.cli("label", "--by", model, stdin="red\n", expect="SHOWN")
    assert t.log("labels")[0]["by"] == model
    t.plan["models"]["namer"]["model"] = "reader-3"
    t.save()
    t.cli("label", "--by", "reader-3", stdin="red\n", expect="FILE_CHANGED")
    assert len(t.log("labels")) == 1


def test_failed_pdf_and_public_repair(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    original = files(t)
    head = git(t.remote, "rev-parse", "HEAD")
    shutil.rmtree(t.work / "public")
    t.cli("next", expect="NEXT")
    assert files(t) == original and git(t.remote, "rev-parse", "HEAD") == head
    compiler.write_text("#!/bin/sh\nexit 1\n")
    message = t.cli("run", "--provider", t.provider)["message"]
    assert "PDF was not made" in message and "failed" in message
    assert "report.pdf" not in files(t)
    assert files(t)["README.md"] == (t.work / "trail/README.md").read_bytes()


def test_missing_compiler_and_rejected_freeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = Trial(tmp_path)
    (tmp_path / "git").symlink_to(shutil.which("git") or "/usr/bin/git")
    monkeypatch.setenv("PATH", str(tmp_path))
    result = t.cli("check")
    assert "PDF was not made" in result["message"] and "pdflatex" in result["message"]
    before = files(t)
    t.cli("freeze", "--remote", str(tmp_path / "invalid"), "--seen", "nothing", expect="PUSH_FAILED")
    assert files(t) == before


def test_next_run_reopens_the_report(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    t.run("--new-run", "--reason", "another sample", "--stop-after", "1", expect="STOPPED")
    opened = files(t)
    assert "report.md" not in opened and "report.json" not in opened
    text = opened["README.md"].decode()
    assert "There is no result yet" in text and "1 of 8 games" in text
    assert "not_found" in text and "Planned and done" in text


@pytest.mark.parametrize("command", ["measure", "run"])
def test_recover_after_public_text_before_pdf(tmp_path: Path, compiler: Path, command: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    args = [command, "--provider", t.provider]
    if command == "measure":
        t.run()
    else:
        args += ["--stop-after", "3"]
    cmd = t.command(*args)
    cmd[1:3] = ["-c", """
import os
from hypotrail import publication
from hypotrail.__main__ import main

compile_pdf = publication.compile_pdf
def stop(public, stamp):
    if "0 of 8 games" not in (public / "README.md").read_text():
        os._exit(33)
    return compile_pdf(public, stamp)
publication.compile_pdf = stop
main()
"""]
    assert subprocess.run(cmd).returncode == 33
    head = git(t.remote, "rev-parse", "HEAD")
    fresh = files(t)
    assert "report.pdf" not in fresh
    before = t.log("calls")
    t.cli(*args, expect="DONE" if command == "measure" else "STOPPED")
    assert before == t.log("calls")
    assert git(t.remote, "rev-parse", "HEAD") == head
    assert files(t)["README.md"] == fresh["README.md"]
    assert files(t)["report.pdf"].startswith(fresh["report.tex"])


def test_same_plan_new_freeze_reopens_published_report(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.measure()
    t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    t.cli("report", "--release", "--reason", "Done")
    published = files(t)
    t.cli("check")
    assert files(t)["README.md"] == published["report.md"]
    t.revise("repeat the protocol")
    opened = files(t)
    assert set(opened) == {"README.md", "report.tex", "report.pdf"}
    assert "There is no result yet" in opened["README.md"].decode()
    assert "not_found" in opened["README.md"].decode()
    t.cli("report", "--release", "--reason", "Done", expect="NOT_RELEASED")
    t.report("--final")


def test_a_repair_cannot_publish_an_uncommitted_edit(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    (t.work / "trail/README.md").write_text("private change")
    (t.work / "public/README.md").unlink()
    t.cli("next", expect="SECRET")
    assert b"private change" not in b"".join(files(t).values())


def test_initial_report_checks_text_before_escaping(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.plan["question"] = "Example person@lab.invalid"
    t.save()
    t.cli("check", expect="SECRET")
    assert not (t.work / "public/README.md").exists()


def test_partial_label_checks_trail_before_updating_progress(tmp_path: Path, compiler: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.measure()
    item = t.cli("label", "--show", expect="SHOWN")["data"]
    before = files(t)
    path = t.work / "trail/steps.jsonl"
    path.write_text(path.read_text().replace('"games": 8', '"games": 999'))
    t.cli("label", "--number", str(item["number"]), "--value", "red", expect="SECRET")
    assert files(t) == before and not t.log("labels")
