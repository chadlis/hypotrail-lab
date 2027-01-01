import csv
import hashlib
import io
import json
import os
import secrets
import subprocess
from collections import Counter
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory

from .labels import Labels
from .narrative import Totals
from .privacy import check_answers, check_blind, scan
from .publication import RESULT_FILES, Publication
from .study import Json, Refusal, State, Study, now, rows

_STEPS = {"check", "freeze", "start", "stop", "end", "measure", "sort", "look", "final", "release"}

_FREEZES = "refs/hypotrail/freezes/"
OFFLINE = "The remote does not answer. Reconnect before running."


def _freeze_refs(remote: str) -> str:
    return _FREEZES + hashlib.sha256(remote.encode()).hexdigest() + "/"


def _without_answers(table: Path) -> bytes:
    output = io.StringIO(newline="")
    with table.open(newline="") as file:
        reader = csv.reader(file)
        header = next(reader)
        shown = header.index("shown")
        writer = csv.writer(output)
        writer.writerow(header[:shown] + header[shown + 1:])
        for row in reader:
            writer.writerow(row[:shown] + row[shown + 1:])
    return output.getvalue().encode()


class Trail:
    def __init__(self, work: Path, study: Study, blind: bool = False) -> None:
        self.study = study
        self.blind = blind
        self.root = work / "trail"
        self.closed = work / "closed"
        self.pending = self.closed / "trail-pending.json"
        self.tip = self.closed / "trail-tip"
        self.interrupted = ""
        self.publication = Publication(work, study)

    def _git(self, *args: str, index: str = "", data: bytes = b"") -> str:
        return self._bytes(*args, index=index, data=data).decode().strip()

    def _bytes(self, *args: str, index: str = "", data: bytes = b"") -> bytes:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        if index:
            env["GIT_INDEX_FILE"] = index
        result = subprocess.run(
            ["git", "-c", "user.name=Hypotrail", "-c", "user.email=hypotrail@localhost",
             "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.root, env=env, input=data, capture_output=True, check=True,
        )
        return result.stdout

    def _payload(self, step: str, number: int) -> dict[str, bytes]:
        if step == "freeze":
            files = {f"freeze-{number}/{name}": data for name, data in self.study.files.items()}
            files[f"hypotrail-{number}.json"] = self.study.core
            return files
        if step == "release":
            paths = [self.closed / "salt.txt", *self.closed.glob("seed-*.txt")]
            if self.study.publish_answers:
                paths.extend([self.closed / "table.csv", self.closed / "calls.jsonl"])
            files = {p.name: p.read_bytes() for p in paths}
            if not self.study.publish_answers:
                files["table.csv"] = _without_answers(self.closed / "table.csv")
            return files
        return {}

    def _restore(self, commit: str, parent: str = "") -> None:
        """Only complete a prefix or replace the previous committed version of a file."""
        status = self._bytes("status", "--porcelain", "-z", "--ignored", "--untracked-files=all")
        repairs: dict[Path, bytes | None] = {}
        for entry in status.split(b"\0")[:-1]:
            change, name = entry[:2], os.fsdecode(entry[3:])
            path = self.root / name
            if (change not in (b" M", b" D", b"??") or path.is_symlink()
                    or path.resolve() != self.root.resolve() / name):
                raise Refusal("SECRET", "Cannot verify changes in the trail.")
            data = None if change == b"??" else self._bytes("cat-file", "blob", f"{commit}:{name}")
            if change != b" D":
                current = path.read_bytes()
                if data is None or not data.startswith(current):
                    if not parent or current != self._bytes("cat-file", "blob", f"{parent}:{name}"):
                        raise Refusal("SECRET", "Cannot verify changes in the trail.")
            repairs[path] = data
        for path, data in repairs.items():
            if data is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.name in ("calls.jsonl", "steps.jsonl") and path.parent == self.root:
                    with path.open("ab") as journal:
                        journal.write(data[journal.tell():])
                else:
                    path.write_bytes(data)
        if repairs and self._git("status", "--porcelain", "--ignored"):
            raise Refusal("SECRET", "Cannot verify changes in the trail.")

    def final_report(self) -> Json:
        """Read the committed report even if a working copy is edited or cut."""
        try:
            report: Json = json.loads(self._bytes("cat-file", "blob", "HEAD:report.json"))
            return report
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise Refusal("SECRET", "Cannot verify the final report in the trail.") from None

    def recorded(self, journal: Path) -> bool:
        """A last label can reach disk before Git even creates the sort commit."""
        salt = (self.closed / "salt.txt").read_bytes()
        last = json.loads((self.root / "steps.jsonl").read_bytes().splitlines()[-1])
        saved = last["fingerprints"].get(journal.name)
        return bool(saved == hashlib.sha256(salt + journal.read_bytes()).hexdigest())

    def _finish(self, note: Json, index: Path) -> None:
        commit, parent = note["commit"], note["parent"]
        self._git("update-ref", "HEAD", commit)
        if note["number"]:
            remote = note["remote"]
            if "origin" in self._git("remote").splitlines():
                self._git("remote", "set-url", "origin", remote)
            else:
                self._git("remote", "add", "origin", remote)
            (self.closed / f"freeze-{note['number']}.sha").write_text(commit)
        index.replace(self.root / ".git/index")
        self.tip.write_text(commit)
        self._restore(commit, parent)
        self.publication.publish()
        self.pending.unlink()

    def resume(self) -> None:
        """Finish a local step without requiring a connection to its remote."""
        if not self.pending.exists():
            return
        try:
            note = json.loads(self.pending.read_bytes())
            commit, parent = note["commit"], note["parent"]
            branch = self._git("symbolic-ref", "HEAD")
            head = self._git("for-each-ref", "--format=%(objectname)", branch)
            if branch != note["branch"] or head not in (parent, commit):
                raise Refusal("SECRET", "Cannot verify the trail branch.")
            if head != commit and note["number"]:
                # Private refs keep uncertain freezes reachable without changing HEAD.
                self._git("update-ref", _freeze_refs(note["remote"]) + commit, commit)
                self.pending.unlink()
                return
            if head != commit and note["remote"]:
                (self.closed / "delayed").touch()
            old_tree = self._git("rev-parse", f"{parent}^{{tree}}") if parent else self._git("mktree")
            if self._git("write-tree") not in (old_tree, self._git("rev-parse", f"{commit}^{{tree}}")):
                raise Refusal("SECRET", "Cannot verify the trail index.")
            with TemporaryDirectory(dir=self.closed) as temp:
                index = Path(temp).resolve() / "index"
                self._git("read-tree", commit, index=str(index))
                self._finish(note, index)
            self.interrupted = note["step"]
        except (OSError, ValueError, LookupError, subprocess.CalledProcessError):
            raise Refusal("SECRET", "Cannot recover the trail.") from None

    def recover(self, state: State) -> None:
        self.resume()
        count = None
        if state.runs and state.runs[-1].measured and not state.runs[-1].final:
            labels = Labels(state)
            if labels.waiting and state.freezes[-1].files == self.study.fingerprints():
                count = len(labels.saved)
        files, labels_changed = self.publication.repair_needed(count)
        if files or labels_changed:
            self.preflight("check")
            if files:
                self.publication.publish()
            if count is not None:
                self.publication.progress(count)

    def _prepare(self, entry: Json, files: dict[str, bytes], games: int | None) -> None:
        steps = rows(self.root / "steps.jsonl")
        state = State.load(self.closed.parent)
        step = entry["step"]
        study = self.study
        if step == "check" and state.freezes:
            # Until the new files pass freeze, use only the last approved plan.
            study = copy(study)
            study.plan = json.loads((self.closed / "plan.json").read_bytes())
            study.stage = study.plan["stages"][0]
        if step == "check":
            for text in (study.plan["question"], study.plan["cases_of_the_sentence"]["text"],
                         study.plan["prediction"].get("date")):
                scan("README.md", str(text).encode())
        planned = len(study.stage["groups"]) * study.stage["layouts"] * study.stage["repeats"]
        if games is None:
            games = int(steps[-1].get("totals", {}).get("games", 0)) if steps else 0
        saved = asked = 0
        sorters: Counter[str] = Counter()
        unchanged = step != "freeze" or bool(state.freezes and state.freezes[-1].files == study.fingerprints())
        if state.runs and state.runs[-1].measured and unchanged and step not in ("start", "end"):
            labels = Labels(state)
            saved = len(labels.saved)
            asked = len(labels.items) if entry.get("more") else saved + len(labels.waiting)
            if step in ("final", "release"):
                sorters.update(row.get("by", "the author") for row in labels.saved.values())
        ledger = rows(self.closed / "ledger.jsonl")
        totals = Totals(planned, games, saved, asked, ledger[-1]["spent"] if ledger else 0)
        self.publication.prepare(study, steps, entry, files, totals, sorters)

    def preflight(self, step: str, *, reason: str = "", seen: str = "", by: str = "",
                  remote: str = "", number: int = 0) -> None:
        if step not in _STEPS:
            raise ValueError("Unexpected step")
        try:
            scan("reason", reason.encode())
            scan("seen", seen.encode())
            scan("--by", by.encode())
            scan("remote", remote.encode(), remote=True)
            self.resume()
            if self.root.exists() and any(self.root.iterdir()):
                if not (self.root / ".git").is_dir():
                    raise Refusal("SECRET", "Cannot verify changes in the trail.")
                tip = self.tip.read_text() if self.tip.exists() else ""
                if self._git("for-each-ref", "--format=%(objectname)", self._git("symbolic-ref", "HEAD")) != tip:
                    raise Refusal("SECRET", "Cannot verify changes in the trail.")
                self._restore(tip)
            if self.blind:
                previous = self.root / f"freeze-{number - 1}" if step == "freeze" else None
                check_blind(self.study, previous, reason=reason, seen=seen, by=by)
        except (OSError, UnicodeError, subprocess.CalledProcessError):
            raise Refusal("SECRET", "Cannot check the trail.") from None

    def record(self, step: str, *, reason: str = "", seen: str = "", remote: str = "",
               number: int = 0, reports: dict[str, bytes] | None = None,
               accepted: set[str] | None = None, games: int | None = None, more: bool = False) -> bool:
        """Record the step locally and return whether the push arrived."""
        self.preflight(step, reason=reason, seen=seen, remote=remote, number=number)
        self.root.mkdir(parents=True, exist_ok=True)
        self.closed.mkdir(parents=True, mode=0o700, exist_ok=True)
        salt = self.closed / "salt.txt"
        if not salt.exists():
            salt.write_text(secrets.token_hex(32))
        key = salt.read_bytes()
        study = json.dumps(self.study.fingerprints()).encode()
        hashes = {"study": hashlib.sha256(key + study).hexdigest()}
        for path in self.closed.glob("*.jsonl"):
            hashes[path.name] = hashlib.sha256(key + path.read_bytes()).hexdigest()
        delayed = self.closed / "delayed"
        stamp = now()
        entry: Json = dict(step=step, time=stamp, reason=reason, seen=seen, fingerprints=hashes,
                           delayed=delayed.exists())
        if more:
            entry["more"] = True
        message = f"{step} {stamp[:13]}:00 UTC"
        scan("commit message", message.encode())
        try:
            if "proofs.jsonl" in hashes:
                # The trail itself records which notes have already travelled, even after a retry.
                sent = {note["seq"] for row in rows(self.root / "steps.jsonl") for note in row.get("notes", [])}
                notes = [{k: row[k] for k in ("seq", "step", "note")}
                         for row in rows(self.closed / "proofs.jsonl") if "note" in row and row["seq"] not in sent]
                if notes:
                    entry["notes"] = notes
            additions = self._payload(step, number)
            if reports:
                additions.update(reports)
            for name, data in additions.items():
                if step != "release" or name not in ("calls.jsonl", "table.csv"):
                    scan(name, data)
            if step == "release":
                check_answers(additions, key, accepted or set())
                if accepted:
                    entry["accepted"] = sorted(accepted)
            if self.interrupted == step or (step == "release" and delayed.exists()):
                same_remote = not remote or self._git("remote", "get-url", "origin") == (
                    str(Path(remote).resolve()) if Path(remote).exists() else remote)
                if (same_remote and self._same_step("HEAD", entry)
                        and all((self.root / k).read_bytes() == v for k, v in additions.items()
                                if k != "steps.jsonl")):
                    if not delayed.exists():
                        return True
                    return self._commit(entry, message, {}, remote, number)
            self._prepare(entry, additions, games)
            additions["steps.jsonl"] = (json.dumps(entry) + "\n").encode()
            scan("steps.jsonl", additions["steps.jsonl"])
        except (OSError, ValueError, LookupError, TypeError, AttributeError, csv.Error, StopIteration):
            raise Refusal("SECRET", "Cannot check the files for this step.") from None
        if "calls.jsonl" in additions:
            prior = self.root / "calls.jsonl"
            if prior.exists():
                additions["calls.jsonl"] = additions["calls.jsonl"].removeprefix(prior.read_bytes())
        try:
            return self._commit(entry, message, additions, remote, number)
        except (OSError, subprocess.CalledProcessError):
            raise Refusal("PUSH_FAILED", "Could not record this step in Git.") from None

    def _same_step(self, commit: str, entry: Json) -> bool:
        last = json.loads(self._bytes("cat-file", "blob", f"{commit}:steps.jsonl").splitlines()[-1])
        return all(last.get(k) == v for k, v in entry.items() if k not in ("time", "delayed"))

    def _remote_tip(self, remote: str, branch: str) -> str | None:
        """An empty tip means a missing branch. None means the remote did not answer."""
        try:
            tip = self._git("ls-remote", "--refs", "--", remote, branch).split()
        except subprocess.CalledProcessError:
            return None
        return tip[0] if len(tip) == 2 and tip[1] == branch else ""

    def _commit(self, entry: Json, message: str, additions: dict[str, bytes],
                remote: str, number: int) -> bool:
        step = entry["step"]
        parent = self.tip.read_text() if self.tip.exists() else ""
        if not parent:
            self._git("init", "--quiet")
        if step == "freeze":
            if not remote or remote.startswith("-"):
                raise Refusal("PUSH_FAILED", "Provide a remote for the freeze.")
            if Path(remote).exists():
                remote = str(Path(remote).resolve())
        elif "origin" in self._git("remote").splitlines():
            remote = "origin"
        branch = self._git("symbolic-ref", "HEAD")
        refs = self._git("for-each-ref", "--format=%(refname)", _FREEZES).splitlines() if remote else []
        if refs and not number:
            prefix = _freeze_refs(self._git("remote", "get-url", "origin"))
            refs = [ref for ref in refs if ref.startswith(prefix)]
        accepted = ""
        if refs:
            tip = self._remote_tip(remote, branch)
            if tip and any(ref.endswith("/" + tip) for ref in refs):
                accepted = tip
        if not additions and not accepted:
            return self._push(parent, remote, branch, False, refs)
        # A rejected freeze must leave the previous tip and files untouched.
        with TemporaryDirectory(dir=self.closed) as temp:
            index = str(Path(temp).resolve() / "index")
            if parent:
                self._git("read-tree", parent, index=index)
            if step in ("freeze", "start") and (self.root / "report.json").exists():
                stale = [*RESULT_FILES, "calls.jsonl", "salt.txt", *(p.name for p in self.root.glob("seed-*.txt"))]
                self._git("update-index", "--force-remove", "--", *stale, index=index)
            if number and (self.root / f"freeze-{number}").exists():
                # A stop can leave a committed freeze before the study adopted its number.
                names = self._bytes("ls-files", "-z", "--", f"freeze-{number}/")
                self._git("update-index", "--force-remove", "-z", "--stdin", data=names, index=index)
            for name, data in additions.items():
                path = self.root / name
                if path.exists() and name in ("steps.jsonl", "calls.jsonl"):
                    data = path.read_bytes() + data
                blob = self._git("hash-object", "-w", "--stdin", data=data)
                self._git("update-index", "--add", "--cacheinfo", "100644", blob, name, index=index)
            if (accepted and number and self._git("rev-parse", f"{accepted}^") == parent
                    and self._same_step(accepted, entry)):
                commit = accepted
                self._git("read-tree", commit, index=index)
            else:
                tree = self._git("write-tree", index=index)
                parents = ["-p", parent] if parent else []
                if accepted:
                    # Preserve the remote history, but keep the files of the local study.
                    parents.extend(["-p", accepted])
                commit = self._git("commit-tree", tree, *parents, "-m", message)
            note = dict(commit=commit, parent=parent, step=step, branch=branch, remote=remote, number=number)
            staged = Path(temp) / "pending"
            staged.write_text(json.dumps(note))
            staged.replace(self.pending)
            arrived = self._push(commit, remote, branch, step == "freeze", refs)
            self._finish(note, Path(index))
        return arrived

    def _push(self, commit: str, remote: str, branch: str, freeze: bool, refs: list[str]) -> bool:
        if not remote:
            return False  # The first check travels with its freeze.
        delayed = self.closed / "delayed"
        try:
            self._git("push", "--", remote, f"{commit}:{branch}")
        except subprocess.CalledProcessError:
            if freeze:
                self.resume()  # Protect the uncertain commit even if the outage lasts.
                raise
            delayed.touch()
            return False
        delayed.unlink(missing_ok=True)
        for ref in refs:
            self._git("update-ref", "-d", ref)
        return True

    def arrived(self, number: int) -> bool | None:
        """An unreachable remote tells us nothing about the freeze."""
        try:
            freeze = (self.closed / f"freeze-{number}.sha").read_text()
            branch = self._git("symbolic-ref", "HEAD")
            remote = self._remote_tip("origin", branch)
            if not remote:
                return None if remote is None else False
            self._git("merge-base", "--is-ancestor", freeze, remote)
            return True
        except (OSError, subprocess.CalledProcessError):
            return False
