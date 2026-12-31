import csv
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .privacy import check_blind, unlisted
from .study import Refusal, Study, now, require_no

_STEPS = {"check", "freeze", "start", "stop", "end", "measure", "sort", "look", "final", "release"}
_CREDENTIAL = re.compile(
    rb"""(?ix)
    -----BEGIN\s+(?:[\w-]+\s+)*PRIVATE\s+KEY
    | (?<![a-z0-9])(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|hf_)[a-z0-9_-]{6,}
    | eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+
    | (?<![a-z0-9])(?:api[ _-]?key|password|passwd|secret|access[ _-]?token|private[ _-]?key)
       ["']?\s*[:=]\s*\S
    | \bbearer\s+\S+
    | ://[^/\s:]+:[^/\s]+@
    """
)
_EMAIL = re.compile(rb"(?i)(?<=[a-z0-9._%+-])@((?:[a-z0-9-]+\.)+[a-z]{2,})\b")
_RESERVED = {b"example.com", b"example.org", b"example.net"}
_SENSITIVE_NAME = re.compile(
    r"(?i)(?:^|[/. _-])(?:\.env\b|id_(?:rsa|ed25519)|secrets?\b|password|api[-_]?key|private[-_]?key)"
    r"|\.(?:pem|key)$"
)


def _private_email(data: bytes) -> bool:
    return any(match[1].lower() not in _RESERVED for match in _EMAIL.finditer(data))


def _scan(name: str, data: bytes, *, remote: bool = False) -> None:
    encoded = name.encode()
    if _CREDENTIAL.search(encoded) or _private_email(encoded) or _SENSITIVE_NAME.search(name):
        raise Refusal("SECRET", "Possible credential in a file name.")
    if _CREDENTIAL.search(data) or (not remote and _private_email(data)):
        raise Refusal("SECRET", f"Possible credential in {name}.")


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
        errors: list[tuple[str, str]] = []
        try:
            if step == "check":
                extra = unlisted(self.study)
                for name in extra:
                    _scan(name, b"")
                if extra:
                    raise Refusal("FILE_NOT_LISTED", "Unlisted files: " + ", ".join(extra))
            _scan("reason", reason.encode())
            _scan("seen", seen.encode())
            _scan("remote", remote.encode(), remote=True)
            for name, data in self._payload(step, number).items():
                _scan(name, data)
            # Only extend a history checked by us, including any delayed commits.
            if self.root.exists() and any(self.root.iterdir()):
                tip = (self.closed / "trail-tip").read_text()
                if (not (self.root / ".git").is_dir() or self._git("rev-parse", "HEAD") != tip
                        or not self._verify_worktree()):
                    errors.append(("SECRET", "Cannot verify changes in the trail."))
            if self.blind and not errors:
                previous = self.root / f"freeze-{number - 1}" if step == "freeze" else None
                check_blind(self.study, reason, seen, previous)
        except Refusal as error:
            errors.append((error.code, str(error)))
        except (OSError, UnicodeError, subprocess.CalledProcessError):
            errors.append(("SECRET", "Cannot check the trail."))
        require_no(errors)

    def record(self, step: str, *, reason: str = "", seen: str = "", remote: str = "",
               number: int = 0, reports: dict[str, bytes] | None = None) -> None:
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
        entry = dict(step=step, time=stamp, reason=reason, seen=seen, fingerprints=hashes,
                     delayed=delayed.exists())
        additions = self._payload(step, number)
        if "calls.jsonl" in additions:
            prior = self.root / "calls.jsonl"
            if prior.exists():
                additions["calls.jsonl"] = additions["calls.jsonl"].removeprefix(prior.read_bytes())
        if reports:
            additions.update(reports)
        additions["steps.jsonl"] = (json.dumps(entry) + "\n").encode()
        message = f"{step} {stamp[:13]}:00 UTC"
        _scan("commit message", message.encode())
        for name, data in additions.items():
            _scan(name, data)
        try:
            self._commit(step, message, additions, remote, number)
        except (OSError, subprocess.CalledProcessError):
            raise Refusal("PUSH_FAILED", "Could not record this step in Git.") from None

    def _commit(self, step: str, message: str, additions: dict[str, bytes],
                remote: str, number: int) -> None:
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
            self._push(commit, remote, step == "freeze")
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

    def _push(self, commit: str, remote: str, freeze: bool) -> None:
        origin = "origin" in self._git("remote").splitlines()
        if freeze:
            if not remote or remote.startswith("-"):
                raise Refusal("PUSH_FAILED", "Provide a remote for the freeze.")
            if Path(remote).exists():
                remote = str(Path(remote).resolve())
        elif not origin:
            return  # The first check travels with its freeze.
        branch = self._git("symbolic-ref", "HEAD")
        delayed = self.closed / "delayed"
        try:
            self._git("push", "--", remote or "origin", f"{commit}:{branch}")
            delayed.unlink(missing_ok=True)
        except subprocess.CalledProcessError:
            if freeze:
                raise
            delayed.touch()
        if freeze:
            self._git("remote", "set-url" if origin else "add", "origin", remote)

    def arrived(self, number: int) -> bool:
        try:
            freeze = (self.closed / f"freeze-{number}.sha").read_text()
            branch = self._git("symbolic-ref", "HEAD")
            remote = self._git("ls-remote", "--exit-code", "origin", branch).split()[0]
            self._git("merge-base", "--is-ancestor", freeze, remote)
            return True
        except (OSError, subprocess.CalledProcessError):
            return False
