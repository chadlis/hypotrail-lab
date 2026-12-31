import os
import shutil
from pathlib import Path

import pytest

from tests.support import Trial, git


@pytest.mark.parametrize("change", [False, True])
def test_disconnected_after_receiving_freeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             change: bool) -> None:
    t = Trial(tmp_path)
    t.cli("check")
    offline = tmp_path / "offline.git"
    wrapper = tmp_path / "git"
    wrapper.write_text(f"""#!/usr/bin/env python3
import os, subprocess, sys
args = sys.argv[1:]
status = subprocess.call([{shutil.which("git")!r}, *args])
if not status and 'push' in args:
    os.rename({str(t.remote)!r}, {str(offline)!r})
    sys.exit(1)
sys.exit(status)
""")
    wrapper.chmod(0o700)
    original = os.environ["PATH"]
    monkeypatch.setenv("PATH", f"{tmp_path}:{original}")
    t.freeze("PUSH_FAILED")
    monkeypatch.setenv("PATH", original)
    offline.rename(t.remote)
    taken = git(t.remote, "rev-parse", "HEAD")
    if change:
        moved = "texts/revised.txt"
        (t.study / t.plan["texts"]["step2"]).rename(t.study / moved)
        t.plan["texts"]["step2"] = moved
        t.save()
        t.cli("check")
    assert t.freeze()["data"]["freeze"] == "freeze-1"
    if change:
        folder = t.work / "trail/freeze-1"
        assert {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()} == {
            p.relative_to(t.study) for p in t.study.rglob("*") if p.is_file()
        }
        git(t.remote, "merge-base", "--is-ancestor", taken, "HEAD")
    else:
        assert git(t.remote, "rev-parse", "HEAD") == taken
        assert (t.work / "closed/trail-tip").read_text() == taken
    t.run("--stop-after", "1", expect="STOPPED")


def test_only_missing_or_cut_files_are_restored(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    trail = t.work / "trail"
    layout = trail / "freeze-1/texts/layouts.json"
    original = layout.read_bytes()
    layout.unlink()
    plan = trail / "freeze-1/plan.json"
    plan.write_bytes(plan.read_bytes()[:31])
    t.cli("check")
    assert layout.read_bytes() == original
    assert git(trail, "status", "--porcelain") == ""

    before = git(t.remote, "rev-parse", "HEAD")
    layout.write_bytes(b"edited")
    plan.unlink()
    t.cli("check", expect="SECRET")
    assert layout.read_bytes() == b"edited"
    assert git(t.remote, "rev-parse", "HEAD") == before


def test_another_remote_history_stays_untouched(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.start()
    before = git(t.remote, "rev-parse", "HEAD")
    other = git(t.remote, "-c", "user.name=Other", "-c", "user.email=other@localhost",
                "commit-tree", "HEAD^{tree}", "-p", before, "-m", "Unrelated")
    git(t.remote, "update-ref", "HEAD", other)
    for _ in range(2):
        t.cli("freeze", "--remote", str(t.remote), "--seen", "nothing", "--reason", "retry", expect="PUSH_FAILED")
        assert git(t.work / "trail", "rev-parse", "HEAD") == before
        assert git(t.remote, "rev-parse", "HEAD") == other
