import ast
import hashlib
import json
import re
import sys
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

Json = dict[str, Any]
NO_OTHER_TEXT = "(The message has no other text.)"


class Refusal(Exception):
    def __init__(self, code: str, message: str, data: Json | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data or {}


def require_no(problems: list[tuple[str, str]]) -> None:
    if problems:
        raise Refusal(problems[0][0], "\n".join(f"{code} {why}" for code, why in problems))


def _check_imports(source: bytes) -> None:
    allowed = (sys.stdlib_module_names | {"hypotrail"}) - {"importlib"}
    dynamic = {"importlib", "__import__"}
    for node in ast.walk(ast.parse(source, filename="functions.py")):
        if isinstance(node, ast.Import):
            blocked = any(item.name.partition(".")[0] not in allowed for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            blocked = (node.level != 0 or (node.module or "").partition(".")[0] not in allowed
                       or any(item.name in dynamic for item in node.names))
        elif isinstance(node, ast.Name):
            blocked = node.id in dynamic
        elif isinstance(node, ast.Attribute):
            blocked = node.attr in dynamic
        else:
            continue
        if blocked:
            raise Refusal("IMPORT_NOT_FROZEN", f"Unsupported import in functions.py at line {node.lineno}.")


def load_python(path: Path, source: bytes) -> ModuleType:
    # Read the checked source directly. Timestamp-based bytecode may be stale.
    module = ModuleType(path.stem)
    module.__file__ = str(path)
    sys.modules[path.stem] = module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def normalize(text: str) -> str:
    words = " ".join(text.casefold().split())
    return "never." if words == "never ." else words


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Study:
    @staticmethod
    def read_files(root: Path) -> dict[str, bytes]:
        return {
            p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*"))
            if not {".git", "__pycache__"}.intersection(p.parts)
            and p.is_file() and p.name != ".DS_Store" and not p.name.endswith(".pyc")
        }

    def __init__(self, root: Path, expected: dict[str, str] | None = None,
                 mismatch: str = "FILE_CHANGED") -> None:
        self.root = root
        self.files = self.read_files(root)
        package = Path(__file__).parent
        core = [*package.rglob("*.py"), *(package.parent / "autosort").glob("*.py")]
        sources = {p.relative_to(package.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(core) if p.is_file()}
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        self.core = json.dumps({"python": version, "files": sources}, indent=2).encode()
        if expected is not None and (not expected or self.fingerprints() != expected):
            raise Refusal(mismatch, "Study or Hypotrail changed. Check and freeze again.")
        self.plan: Json = json.loads(self.files["plan.json"])
        self.stage: Json = self.plan["stages"][0]
        self.groups: list[str] = self.stage["groups"]
        self.known: Json = json.loads(self.files[self.plan["known_cases"]])
        self.rule_check: Json = json.loads(self.files[self.plan["rule_check"]]) if "rule_check" in self.plan else {}
        self.layouts: list[Json] = json.loads(self.files[self.plan["texts"]["layouts"]])
        _check_imports(self.files["functions.py"])
        self.functions = load_python(root / "functions.py", self.files["functions.py"])

    def text(self, path: str) -> str:
        return self.files[path].decode()

    @property
    def shorten(self) -> bool:
        return bool(self.plan["hiding"].get("method") == "shorten")

    @property
    def sorting(self) -> bool:
        return "sorting" in self.plan

    @property
    def two_of_three(self) -> bool:
        return bool(self.plan.get("sorting", {}).get("answer") == "two_of_three")

    @property
    def wrong_choices(self) -> set[str]:
        return set(self.plan["choices"]) - {r["value"] for r in self.results if "hint_of" in r}

    @property
    def sorters(self) -> tuple[str, ...]:
        if not self.sorting:
            return ("sorter",)
        settings = self.plan["sorting"]
        roles = [s["role"] for s in settings["sorters"]]
        if settings["third"]:
            roles.append(settings["third"])
        return tuple(roles)

    @property
    def helpers(self) -> tuple[str, ...]:
        if self.shorten:
            return ("shortener", "checker", "sorter", "guesser")
        return ("namer", "checker", "sorter")

    @property
    def release_forbidden(self) -> bool:
        return any(normalize(self.stage["release"][g]) in ("never", "never.") for g in self.groups)

    @property
    def publish_answers(self) -> bool:
        return normalize(self.plan["publication"]["raw_answers"]) == "with the full table"

    @property
    def results(self) -> list[Json]:
        question = self.plan["comparisons"][0]["question"]
        values: list[Json] = next(q["results"] for q in self.plan["questions"] if q["name"] == question)
        return values

    def tries(self, role: str) -> int:
        return int(self.plan["models"][role]["tries"])

    def limit(self, name: str) -> float:
        return float(next(c["limit"] for c in self.plan["checks"] if c["name"] == name))

    def fingerprints(self) -> dict[str, str]:
        files = {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}
        # A trailing slash keeps this key distinct from any study file.
        files["hypotrail/"] = hashlib.sha256(self.core).hexdigest()
        return files

    def for_sorting(self, message: str, chosen: str | None) -> str:
        if self.plan["hiding"].get("copied_choice") != "remove" or chosen is None:
            return message

        def copied(line: str) -> bool:
            trim = " \t\r\n*_`>\"'“”‘’"
            text = line.strip(trim)
            if text.endswith((".", "!")):
                text = text[:-1].rstrip(trim)
            return bool(re.fullmatch(self.plan["choice_pattern"], text.lower())
                        and self.functions.play(self, text) == chosen)

        lines = message.splitlines(keepends=True)
        kept = [line for line in lines if not copied(line)]
        if len(kept) == len(lines):
            return message
        if kept and kept[-1] != lines[-1]:
            kept[-1] = kept[-1].rstrip("\r\n")
        shown = "".join(kept)
        return shown if shown.strip() else NO_OTHER_TEXT

    def instruction_template(self, role: str) -> str:
        return self.text(self.plan["instructions"]["sorter" if role in self.sorters else role])

    def instruction(self, role: str, message: str, hidden: str = "") -> str:
        paths = self.plan["instructions"]
        fields = {"rule": self.text(paths["rule"]), "message": message, "hidden_message": hidden}
        if role in self.sorters:
            fields["points"] = "\n".join(f"{p['name']} — {p['when']}" for p in self.rule_check.get("points", []))
        return re.sub(r"{(rule|message|hidden_message|points)}", lambda m: fields.get(m[1], m[0]),
                      self.instruction_template(role))


@dataclass
class Freeze:
    number: int
    reason: str
    seen: str
    files: dict[str, str]
    changes: list[str]


@dataclass
class Run:
    number: int
    reason: str
    freeze: int
    finished: bool = False
    measured: bool = False
    failure: str = ""
    exploratory: bool = False
    decision: str = ""
    look: int = 0
    final: bool = False
    released: bool = False
    published_result: str = ""
    history: list[Json] = field(default_factory=list)
    first_helper_test_failed: bool = False
    helper_failures: list[int] = field(default_factory=list)
    helper_revision: int = 0
    alarm_revision: int = 0

    @property
    def revision(self) -> int:
        return self.helper_revision or self.freeze

    @property
    def helper_retry_left(self) -> bool:
        return len(self.helper_failures) < 2

    @property
    def second_cases(self) -> bool:
        return bool(self.helper_failures or self.alarm_revision)

    @property
    def helpers_available(self) -> bool:
        return (self.helper_retry_left and self.revision not in self.helper_failures
                and self.revision != self.alarm_revision)

    @property
    def counts_only(self) -> bool:
        return self.failure in ("TOO_MANY_LOST", "TOO_MUCH_DISAGREEMENT")

    @property
    def ready_for_final(self) -> bool:
        return self.counts_only or self.decision in ("found", "fragile", "not_found")


@dataclass
class State:
    closed: Path
    checked: dict[str, str] = field(default_factory=dict)
    freezes: list[Freeze] = field(default_factory=list)
    runs: list[Run] = field(default_factory=list)

    @classmethod
    def load(cls, work: Path, *, repair: bool = True) -> "State":
        closed = work / "closed"
        path = closed / "state.json"
        if not path.exists():
            return cls(closed)
        if repair:
            for journal in closed.glob("*.jsonl"):
                repair_tail(journal)
        raw = json.loads(path.read_text())
        raw["freezes"] = [Freeze(**f) for f in raw["freezes"]]
        raw["runs"] = [Run(**r) for r in raw["runs"]]
        return cls(closed, **raw)

    def blind(self) -> bool:
        calls = self.closed / "calls.jsonl"
        if not self.runs or self.runs[-1].published_result or not calls.exists():
            return False
        with calls.open() as file:
            return any(json.loads(line)["run"] == self.runs[-1].number for line in file)

    def records(self) -> list["Record"]:
        return [Record(**r) for r in rows(self.closed / "records.jsonl") if r["run"] == self.runs[-1].number]

    def results(self) -> dict[str, "Result"]:
        return {r["record_id"]: Result(**r) for r in rows(self.closed / "results.jsonl")
                if r["run"] == self.runs[-1].number}

    def save(self) -> None:
        self.closed.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.closed.chmod(0o700)
        raw = asdict(self)
        del raw["closed"]
        for run in raw["runs"]:
            if not run["alarm_revision"]:
                del run["alarm_revision"]
        temp = self.closed / "state.tmp"
        temp.write_text(json.dumps(raw))
        temp.replace(self.closed / "state.json")


def repair_tail(path: Path) -> None:
    """Discard only an interrupted write. A complete object may lack just its newline."""
    with path.open("r+b") as file:
        size = file.seek(0, 2)
        if not size:
            return
        file.seek(size - 1)
        if file.read() == b"\n":
            return
        file.seek(0)
        tail = deque(file, maxlen=1)[0]
        try:
            json.loads(tail)
        except (json.JSONDecodeError, UnicodeDecodeError):
            file.truncate(size - len(tail))
        else:
            file.write(b"\n")


def rows(path: Path) -> list[Json]:
    if not path.exists():
        return []
    with path.open() as file:
        return [json.loads(line) for line in file]


def append(path: Path, row: Json) -> None:
    with path.open("a") as file:
        file.write(json.dumps(row) + "\n")


@dataclass(frozen=True)
class Record:
    record_id: str
    run: int
    stage: str
    layout: int
    group: str
    repeat: int
    order: int


@dataclass(frozen=True)
class Sorting:
    shown: str
    blind: bool
    value: str | None = None
    failed: bool = False
    model_value_whole: str | None = None
    first_change: str | None = None
    final_change: str | None = None
    confidence: int | None = None
    points: tuple[str, ...] = ()


@dataclass
class Result:
    record_id: str
    run: int
    status: str
    lost_reason: str | None
    chosen: str | None
    shown: str = ""
    blind: bool = False
    marks_hidden: bool = False
    words_removed: bool = False
    copied_choice: bool = False
    model_value: str | None = None
    model_failed: bool = False
    model_value_whole: str | None = None
    first_change: str | None = None
    final_change: str | None = None
    guess: str | None = None
    votes: dict[str, Json | None] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)


@dataclass
class Counts:
    planned: int
    readable: int
    lost: int
    lost_reasons: dict[str, int]
    cut: int
    model_wrong: int = 0
    model_hints: int = 0
    model_failed: int = 0
    not_blind: int = 0
    with_mark: int = 0
    words_removed: int = 0
    copied_choice: int = 0
    hand_wrong_if_kept: int = 0
    hand_checked: int = 0
    added: int = 0
    missed: int = 0
    hand_wrong: int = 0
    doubts: int = 0
    again_changed: int = 0
    changed_hint: int = 0
    changed_answer: int = 0
    still_changed: int = 0
    model_wrong_whole: int = 0
    guessed: int = 0
    guessed_right: int = 0
    sorting: Json = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    look: int
    decision: str
    low: float
    high: float
    gap_range: list[float]
    disagreements: int
    probability_of_a_drop: dict[str, list[float]]
