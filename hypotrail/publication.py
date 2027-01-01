"""Prepare the public snapshot and publish only the edition adopted by Git."""

import csv
import hashlib
import io
import json
from dataclasses import asdict, replace
from pathlib import Path

from .narrative import Totals, document
from .privacy import scan
from .study import Json, Study, rows
from .writers import compile_pdf, latex, markdown

RESULT_FILES = ("report.md", "report.json", "table.csv", "by_hand.json")


def _write(path: Path, content: bytes) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(content)
    temp.replace(path)


def _milestones(steps: list[Json]) -> list[Json]:
    """Only public milestones from this run. Never pass journal fingerprints or notes."""
    active: list[Json] = []
    for row in steps:
        step = row["step"]
        if step == "start":
            active = [s for s in active if s["step"] == "freeze"][-1:]
        if step == "freeze":
            active = [s for s in active if s["step"] == "end"]
        if step == "measure":
            active = [s for s in active if s["step"] in ("freeze", "end")]
        active.append(dict(step=step, time=row["time"], more=row.get("more", False)))
    return active


def _previous(steps: list[Json]) -> list[Json]:
    return [s["opened"] for s in steps if "opened" in s]


class Publication:
    def __init__(self, work: Path, study: Study) -> None:
        self.study = study
        self.trail = work / "trail"
        self.public = work / "public"
        self.closed = work / "closed"
        self.printed = self.closed / "printed.json"
        self.warning = ""

    def _source(self, readme: bytes) -> Path:
        return self.closed / "editions" / hashlib.sha256(readme).hexdigest()

    def prepare(self, study: Study, steps: list[Json], entry: Json, files: dict[str, bytes],
                totals: Totals, sorters: dict[str, int]) -> None:
        entry["totals"] = asdict(totals)
        published = self.trail / "report.md"
        if entry["step"] == "check" and self.printed.exists() and published.exists():
            # A check has not yet replaced the frozen study behind this result.
            files["README.md"] = published.read_bytes()
            return
        earlier = _previous(steps)
        report: Json | None = None
        wrong: list[str] | None = None
        if entry["step"] == "final":
            final: Json = json.loads(files["report.json"])
            entry["opened"] = dict(freeze=len(final["freezes"]), **{
                k: final[k] for k in ("look", "result", "low", "high")})
            report = final
        if entry["step"] == "release":
            released: Json = json.loads((self.trail / "report.json").read_bytes())
            released["by_hand"] = json.loads(files["by_hand.json"])
            report = released
            earlier = earlier[:-1]  # The most recent final is the result being released.
            if study.publish_answers:
                table = csv.DictReader(io.StringIO(files["table.csv"].decode(), newline=""))
                wrong = [r["shown"] for r in table if r["counts"] == r["hand_wrong"] == "True"]
        if report is not None:
            for prior in report["earlier_results"]:
                if prior not in earlier:
                    earlier.append(prior)
        blocks = document(study, _milestones([*steps, entry]), totals, earlier, report, sorters, wrong)
        readme = markdown(blocks).encode()
        # At release the original quoted messages have already passed check_answers.
        if not wrong:
            scan("README.md", readme)
        files["README.md"] = readme
        if report is not None:
            files["report.md"] = readme
        # A remote can adopt a freeze before we see its reply. Keep its exact source for recovery.
        source = self._source(readme)
        source.parent.mkdir(exist_ok=True)
        _write(source, latex(blocks).encode())

    def _files(self) -> dict[str, str]:
        names = ("README.md", "report.tex", "report.pdf", *RESULT_FILES)
        return {name: hashlib.sha256((self.public / name).read_bytes()).hexdigest()
                for name in names if (self.public / name).is_file()}

    def _mark(self, count: int) -> None:
        _write(self.printed, json.dumps(dict(files=self._files(), labels=count)).encode())

    def publish(self) -> None:
        readme = (self.trail / "README.md").read_bytes()
        step = rows(self.trail / "steps.jsonl")[-1]
        self.public.mkdir(exist_ok=True)
        (self.public / "report.pdf").unlink(missing_ok=True)
        for name in ("README.md", *RESULT_FILES):
            path = self.trail / name
            if path.exists():
                _write(self.public / name, path.read_bytes())
            else:
                (self.public / name).unlink(missing_ok=True)
        _write(self.public / "report.tex", self._source(readme).read_bytes())
        self.warning = compile_pdf(self.public, step["time"]) or self.warning
        self._mark(step["totals"]["labels"])

    def progress(self, count: int) -> None:
        steps = rows(self.trail / "steps.jsonl")
        totals = replace(Totals(**steps[-1]["totals"]), labels=count)
        blocks = document(self.study, _milestones(steps), totals, _previous(steps))
        _write(self.public / "README.md", markdown(blocks).encode())
        self._mark(count)

    def repair_needed(self, count: int | None) -> tuple[bool, bool]:
        if not self.printed.exists():
            return False, False
        saved = json.loads(self.printed.read_bytes())
        return saved["files"] != self._files(), count is not None and saved["labels"] != count
