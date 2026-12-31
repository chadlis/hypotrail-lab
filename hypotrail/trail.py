import csv
import hashlib
import io
import json
import os
import secrets
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .privacy import check_answers, check_blind, check_files, scan
from .study import Json, Refusal, Study, now

_STEPS = {"check", "freeze", "start", "stop", "end", "measure", "sort", "look", "final", "release"}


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

    def _git(self, *args: str, index: str = "", data: bytes = b"") -> str:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        if index:
            env["GIT_INDEX_FILE"] = index
        result = subprocess.run(
            ["git", "-c", "user.name=Hypotrail", "-c", "user.email=hypotrail@localhost",
             "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.root, env=env, input=data, capture_output=True, check=True,
        )
        return result.stdout.decode().strip()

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

    def _verify_worktree(self) -> bool:
        status = self._git("status", "--porcelain", "--ignored")
        if not status:
            return True
        # The commit lands before the working copy append. Only finish an exact prefix.
        if status not in ("M steps.jsonl", "M calls.jsonl"):
            return False
        path = self.root / status.removeprefix("M ")
        if path.is_symlink() or not path.is_file():
            return False
        prefix = path.read_bytes()
        committed = self._git("show", f"HEAD:{path.name}").encode() + b"\n"
        if not committed.startswith(prefix):
            return False
        with path.open("ab") as file:
            file.write(committed[len(prefix):])
        return not self._git("status", "--porcelain", "--ignored")

    def preflight(self, step: str, *, reason: str = "", seen: str = "",
                  remote: str = "", number: int = 0) -> None:
        if step not in _STEPS:
            raise ValueError("Unexpected step")
        try:
            if step == "check":
                check_files(self.study)
            scan("reason", reason.encode())
            scan("seen", seen.encode())
            scan("remote", remote.encode(), remote=True)
            # Only extend a history checked by us, including any delayed commits.
            if self.root.exists() and any(self.root.iterdir()):
                tip = (self.closed / "trail-tip").read_text()
                if (not (self.root / ".git").is_dir() or self._git("rev-parse", "HEAD") != tip
                        or not self._verify_worktree()):
                    raise Refusal("SECRET", "Cannot verify changes in the trail.")
            if self.blind:
                previous = self.root / f"freeze-{number - 1}" if step == "freeze" else None
                check_blind(self.study, reason, seen, previous)
        except (OSError, UnicodeError, subprocess.CalledProcessError):
            raise Refusal("SECRET", "Cannot check the trail.") from None

    def record(self, step: str, *, reason: str = "", seen: str = "", remote: str = "",
               number: int = 0, reports: dict[str, bytes] | None = None,
               accepted: set[str] | None = None) -> bool:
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
        message = f"{step} {stamp[:13]}:00 UTC"
        scan("commit message", message.encode())
        try:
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
            additions["steps.jsonl"] = (json.dumps(entry) + "\n").encode()
            scan("steps.jsonl", additions["steps.jsonl"])
        except (OSError, ValueError, LookupError, TypeError, AttributeError, csv.Error, StopIteration):
            raise Refusal("SECRET", "Cannot check the files for this step.") from None
        if "calls.jsonl" in additions:
            prior = self.root / "calls.jsonl"
            if prior.exists():
                additions["calls.jsonl"] = additions["calls.jsonl"].removeprefix(prior.read_bytes())
        try:
            return self._commit(step, message, additions, remote, number)
        except (OSError, subprocess.CalledProcessError):
            raise Refusal("PUSH_FAILED", "Could not record this step in Git.") from None

    def _commit(self, step: str, message: str, additions: dict[str, bytes],
                remote: str, number: int) -> bool:
        tip = self.closed / "trail-tip"
        parents: list[str] = []
        if not tip.exists():
            self._git("init", "--quiet")
        else:
            parents = ["-p", tip.read_text()]

        # A rejected freeze must leave the previous tip and files untouched.
        with TemporaryDirectory(dir=self.closed) as temp:
            index = str(Path(temp).resolve() / "index")
            if parents:
                self._git("read-tree", "HEAD", index=index)
            for name, data in additions.items():
                path = self.root / name
                if path.exists() and name.endswith(".jsonl"):
                    data = path.read_bytes() + data
                blob = self._git("hash-object", "-w", "--stdin", data=data)
                self._git("update-index", "--add", "--cacheinfo", "100644", blob, name, index=index)
            tree = self._git("write-tree", index=index)
            commit = self._git("commit-tree", tree, *parents, "-m", message)
            arrived = self._push(commit, remote, step == "freeze")
            if step == "freeze":
                (self.closed / f"freeze-{number}.sha").write_text(commit)
            self._git("update-ref", "HEAD", commit)
            Path(index).replace(self.root / ".git/index")
            tip.write_text(commit)
        for name, data in additions.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab" if name.endswith(".jsonl") else "wb") as file:
                file.write(data)
        return arrived

    def _push(self, commit: str, remote: str, freeze: bool) -> bool:
        origin = "origin" in self._git("remote").splitlines()
        if freeze:
            if not remote or remote.startswith("-"):
                raise Refusal("PUSH_FAILED", "Provide a remote for the freeze.")
            if Path(remote).exists():
                remote = str(Path(remote).resolve())
        elif not origin:
            return False  # The first check travels with its freeze.
        branch = self._git("symbolic-ref", "HEAD")
        delayed = self.closed / "delayed"
        try:
            self._git("push", "--", remote or "origin", f"{commit}:{branch}")
            delayed.unlink(missing_ok=True)
        except subprocess.CalledProcessError:
            if freeze:
                raise
            delayed.touch()
            return False
        if freeze:
            self._git("remote", "set-url" if origin else "add", "origin", remote)
        return True

    def arrived(self, number: int) -> bool:
        try:
            freeze = (self.closed / f"freeze-{number}.sha").read_text()
            branch = self._git("symbolic-ref", "HEAD")
            remote = self._git("ls-remote", "--exit-code", "origin", branch).split()[0]
            self._git("merge-base", "--is-ancestor", freeze, remote)
            return True
        except (OSError, subprocess.CalledProcessError):
            return False
