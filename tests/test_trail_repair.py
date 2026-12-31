import os
import shutil
from pathlib import Path

import pytest

from tests.support import Trial, git


def disconnect_freeze(t: Trial, monkeypatch: pytest.MonkeyPatch, *args: str) -> Path:
    tmp_path = t.work.parent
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
    t.cli("freeze", "--remote", str(t.remote), "--seen", "nothing", "--seed", "13", *args,
          expect="PUSH_FAILED")
    monkeypatch.setenv("PATH", original)
    return offline


@pytest.mark.parametrize("change", [False, True])
def test_disconnected_after_receiving_freeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             change: bool) -> None:
    t = Trial(tmp_path)
    t.cli("check")
    offline = disconnect_freeze(t, monkeypatch)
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


@pytest.mark.parametrize("change", [False, True])
def test_wrong_address_does_not_block_first_freeze(tmp_path: Path, change: bool) -> None:
    t = Trial(tmp_path)
    t.cli("check")
    t.cli("freeze", "--remote", str(tmp_path / "wrong"), "--seen", "nothing", expect="PUSH_FAILED")
    if change:
        t.plan["question"] += " Revised."
        t.save()
        t.cli("check")
    assert t.freeze()["data"]["freeze"] == "freeze-1"
    assert git(t.remote, "show", "HEAD:freeze-1/plan.json") == (t.study / "plan.json").read_text().strip()


def test_check_offline_after_first_freeze_was_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = Trial(tmp_path)
    t.small()
    t.save()
    t.cli("check")
    offline = disconnect_freeze(t, monkeypatch)
    taken = git(offline, "rev-parse", "HEAD")
    # The unconfirmed commit must survive Git cleanup during a long outage.
    assert taken in git(t.work / "trail", "rev-list", "--all").splitlines()
    t.cli("check")
    t.freeze("PUSH_FAILED")  # Another offline try must not lose the accepted commit.
    offline.rename(t.remote)
    assert t.freeze()["data"]["freeze"] == "freeze-1"
    git(t.remote, "merge-base", "--is-ancestor", taken, "HEAD")
    t.run()
    t.measure()


@pytest.mark.parametrize("taken", [False, True])
def test_failed_second_freeze_while_sorting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: bool) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    t.measure()
    t.labels("red", 1, "SHOWN")
    if taken:
        offline = disconnect_freeze(t, monkeypatch, "--reason", "review")
    else:
        t.cli("freeze", "--remote", str(tmp_path / "wrong"), "--seen", "nothing",
              "--reason", "review", expect="PUSH_FAILED")
    t.labels("red", 1, "SHOWN")
    if taken:
        offline.rename(t.remote)
    accepted = git(t.remote, "rev-parse", "HEAD")
    t.labels("red", 2)
    git(t.remote, "merge-base", "--is-ancestor", accepted, "HEAD")
    assert git(t.remote, "rev-parse", "HEAD") == git(t.work / "trail", "rev-parse", "HEAD")
    assert not (t.work / "trail/freeze-2").exists()
    t.report("--look", "SORT_MORE")
    t.labels("red", 6)
    t.report("--look", "FINISHED")
    t.report("--final")
    assert len(t.public()["freezes"]) == 1
