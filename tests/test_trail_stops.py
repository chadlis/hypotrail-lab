"""Stop a separate CLI process at each durable change to the trail."""

import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from tests.support import Trial, git


def interrupt_command() -> None:
    step, point = sys.argv[1:3]
    del sys.argv[1:3]
    work = Path(sys.argv[sys.argv.index("--work") + 1])
    trail, closed = work / "trail", work / "closed"
    branch = (trail / ".git/HEAD").read_text().split()[1]
    local = trail / ".git" / branch
    tip = closed / "trail-tip"
    markers = {"push": work.parent / "remote.git" / branch, "branch": local, "tip": tip}

    def files() -> dict[Path, int]:
        return {p: p.stat().st_size for p in trail.rglob("*")
                if ".git" not in p.parts and p.is_file() and p.stat().st_size}

    def arm(frame: FrameType, event: str, arg: object) -> Any:
        if frame.f_code.co_name != "record" or frame.f_locals.get("step") != step:
            return None
        before, sizes = tip.read_text().strip(), files()

        def watch(current: FrameType, event: str, arg: object) -> Any:
            if current.f_code.co_filename != frame.f_code.co_filename:
                return None
            if point == "note":
                reached = (closed / "trail-pending.json").exists()
            elif point == "index":
                reached = local.read_text().strip() != before and not git(trail, "diff", "--cached", "--name-only")
            elif point == "file":
                reached = tip.read_text().strip() != before and files() != sizes
            else:
                marker = markers[point]
                reached = marker.exists() and marker.read_text().strip() != before
            if reached:
                os.kill(os.getpid(), signal.SIGKILL)
            return watch

        sys.settrace(watch)
        return watch

    sys.settrace(arm)
    runpy.run_module("hypotrail", run_name="__main__")


if __name__ == "__main__":
    interrupt_command()


def commands(t: Trial) -> dict[str, tuple[str, ...]]:
    return {
        "freeze": ("freeze", "--remote", str(t.remote), "--seen", "nothing", "--seed", "13"),
        "end": ("run", "--provider", t.provider),
        "sort": ("label",),
        "final": ("report", "--final", "--second", "tests/second.py"),
        "release": ("report", "--release", "--reason", "Sorting ended"),
    }


def advance(t: Trial, step: str, args: tuple[str, ...]) -> None:
    t.cli(*args, stdin="red\nred\n", expect="NOTHING_TO_SORT" if step == "sort" else "DONE")
    if step == "end":
        t.measure()
        t.labels("red", 4)
        t.report("--look", "SORT_MORE")
        t.labels("red", 4, "SHOWN")
    if step == "sort":
        t.report("--look", "FINISHED")


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("progress")
    t = Trial(base / "live")
    t.small()
    t.save()
    t.cli("check")
    for step, args in commands(t).items():
        shutil.copytree(base / "live", base / step)
        if step != "release":
            advance(t, step, args)
    return base


@pytest.mark.parametrize("step", ["freeze", "end", "sort", "final", "release"])
@pytest.mark.parametrize("point", ["note", "push", "branch", "index", "tip", "file"])
def test_finish_after_kill(tmp_path: Path, snapshots: Path, step: str, point: str) -> None:
    t = Trial(tmp_path)
    shutil.copytree(snapshots / step, tmp_path, dirs_exist_ok=True)
    trail = t.work / "trail"
    if step != "freeze":
        git(trail, "remote", "set-url", "origin", str(t.remote))
    actions = commands(t)
    cmd = t.command(*actions[step])
    cmd[2:3] = ["tests.test_trail_stops", step, point]
    killed = subprocess.run(cmd, input="red\nred\n", text=True, capture_output=True)
    assert killed.returncode == -signal.SIGKILL, (killed.stdout, killed.stderr)

    landed = git(t.remote, "rev-parse", "HEAD") if point != "note" else None
    names = list(actions)
    for name in names[names.index(step):]:
        advance(t, name, actions[name])
    if landed:
        git(t.remote, "merge-base", "--is-ancestor", landed, "HEAD")
    assert not git(trail, "status", "--porcelain")
    assert git(trail, "rev-parse", "HEAD") == git(t.remote, "rev-parse", "HEAD")
    assert not (t.work / "closed/trail-pending.json").exists()
    steps = git(t.remote, "show", "HEAD:steps.jsonl").splitlines()
    assert [json.loads(row)["step"] for row in steps] == [
        "check", "freeze", "start", "end", "measure", "sort", "look", "sort", "sort", "look", "final", "release"
    ]
    assert len(t.log("labels")) == 10
    # Eight games of five calls plus twenty known helper calls.
    calls = [r["call_id"] for r in t.log("calls") if r["event"] == "sent"]
    assert len(calls) == len(set(calls)) == 60
    assert t.log("ledger")[-1]["spent"] == 0.00102
    assert t.public()["result"] == "not_found"
    assert (t.work / "public/table.csv").read_bytes() == (trail / "table.csv").read_bytes()


def test_retry_new_run_after_its_end_was_pushed(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    copies = tmp_path / "copies.py"
    copies.write_text("""
from tests.fake import reply as normal

def reply(call, attempt):
    return normal(call, attempt) | {"answer_id": "same"}
""")
    t.cli("run", "--provider", f"fake:{copies}")
    t.measure("COPIES")
    args = ("run", "--new-run", "--reason", "duplicate calls", "--provider", t.provider)
    cmd = t.command(*args)
    cmd[2:3] = ["tests.test_trail_stops", "end", "push"]
    assert subprocess.run(cmd, capture_output=True).returncode == -signal.SIGKILL
    calls = t.log("calls")
    pushed = git(t.remote, "rev-parse", "HEAD")
    t.cli(*args)
    assert t.log("calls") == calls
    assert git(t.work / "trail", "rev-parse", "HEAD") == pushed
    t.cli(*args, expect="NO_RUN_LEFT")


@pytest.mark.parametrize("step", ["measure", "sort"])
def test_label_offline_after_stop_before_push(tmp_path: Path, step: str) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    if step == "sort":
        t.measure()
        cmd = t.command("label")
    else:
        cmd = t.command("measure", "--provider", t.provider)
    cmd[2:3] = ["tests.test_trail_stops", step, "note"]
    killed = subprocess.run(cmd, input="red\n" * 4, text=True, capture_output=True)
    assert killed.returncode == -signal.SIGKILL
    offline = t.remote.rename(tmp_path / "offline.git")
    t.cli("label", "--show", expect="SHOWN" if step == "measure" else "NOTHING_TO_SORT")
    assert (t.work / "closed/delayed").exists()
    offline.rename(t.remote)
    if step == "measure":
        t.labels("red", 4)
    t.report("--look", "SORT_MORE")
    steps = git(t.remote, "show", "HEAD:steps.jsonl").splitlines()
    assert [json.loads(row)["step"] for row in steps][-3:] == ["measure", "sort", "look"]
    assert git(t.work / "trail", "rev-parse", "HEAD") == git(t.remote, "rev-parse", "HEAD")
    assert not (t.work / "closed/delayed").exists()


def test_retry_interrupted_measure_once(tmp_path: Path) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    cmd = t.command("measure", "--provider", t.provider)
    cmd[2:3] = ["tests.test_trail_stops", "measure", "note"]
    assert subprocess.run(cmd, capture_output=True).returncode == -signal.SIGKILL
    results = t.log("results")
    t.measure()
    assert t.log("results") == results
    steps = git(t.remote, "show", "HEAD:steps.jsonl").splitlines()
    assert [json.loads(row)["step"] for row in steps][-2:] == ["end", "measure"]
    assert git(t.remote, "rev-parse", "HEAD") == git(t.work / "trail", "rev-parse", "HEAD")
