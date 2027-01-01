"""Render a single report structure. All strings are plain data."""

import os
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from .formatting import span


@dataclass(frozen=True)
class Heading:
    text: str
    level: int = 2


@dataclass(frozen=True)
class Paragraph:
    text: str


@dataclass(frozen=True)
class Box:
    lines: list[str]


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[str]]
    bold: set[tuple[int, int]] = field(default_factory=set)


@dataclass(frozen=True)
class Gap:
    low: float
    high: float
    start: float
    end: float

    def summary(self) -> str:
        return f"{span(self.start, self.end)} points, interval {span(self.low, self.high)}"

    def caption(self) -> str:
        return f"Gap — {self.summary()}. The reference line is at 0."


Block = Heading | Paragraph | Box | Table | Gap


def _md(text: str) -> str:
    text = text.translate(str.maketrans({
        **{c: "\\" + c for c in "[]*|`~$#"}, "\\": "&#92;", "&": "&amp;",
        "<": "&lt;", ">": "&gt;", "@": "&#64;",
    }))
    text = re.sub(r":(?=//)", "&#58;", text)
    text = re.sub(r"(?i)(www)\.", r"\1&#46;", text)
    text = re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", text)
    text = re.sub(r"^(\d+)([.)])(?=\s|$)", r"\1\\\2", text)
    text = re.sub(r"^([-+=])(?=[-+=\s]|$)", r"\\\1", text)
    text = re.sub(r"^ +", lambda m: "&nbsp;" * len(m[0]), text.expandtabs(4), flags=re.M)
    return "<br>".join(text.splitlines())


def _md_block(block: Block) -> str:
    if isinstance(block, Heading):
        return "#" * block.level + " " + _md(block.text)
    if isinstance(block, Paragraph):
        return _md(block.text)
    if isinstance(block, Box):
        return "<br>\n".join("> " + _md(line) for line in block.lines)
    if isinstance(block, Gap):
        return block.caption()
    rows = [list(map(_md, block.headers)), ["---"] * len(block.headers)]
    for i, row in enumerate(block.rows):
        rows.append([f"**{_md(s)}**" if (i, j) in block.bold else _md(s) for j, s in enumerate(row)])
    return "\n".join("| " + " | ".join(row) + " |" for row in rows)


def markdown(blocks: list[Block]) -> str:
    return "\n\n".join(map(_md_block, blocks)) + "\n"


_PREAMBLE = r"""\documentclass[11pt,a4paper]{article}
\usepackage[margin=23mm]{geometry}
\usepackage[T1]{fontenc}
\usepackage{lmodern,xcolor,framed,longtable,array,needspace}
\pdftrailerid{}
\definecolor{ink}{HTML}{18334A}
\definecolor{sea}{HTML}{006862}
\definecolor{shadecolor}{HTML}{E8F4F2}
\setlength{\parindent}{0pt}
\setlength{\parskip}{5pt}
\setlength{\LTpre}{4pt}
\setlength{\LTpost}{4pt}
\renewcommand{\arraystretch}{1.27}
\renewcommand{\familydefault}{\sfdefault}
\begin{document}
\raggedright\color{ink}
"""

_TEX = {**{c: "\\" + c for c in "#$%&_{}"}, "\\": r"\textbackslash{}", "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}", "|": r"\textbar{}"}


def _tex(text: str) -> str:
    def escape(c: str) -> str:
        if " " <= c <= "~" or "À" <= c <= "ÿ" or c in "“”‘’—–…":
            return _TEX.get(c, c)
        return rf"\allowbreak{{}}[U+{ord(c):04X}]\allowbreak{{}}"

    def word(m: re.Match[str]) -> str:
        value = m[0]
        parts = [value] if len(value) <= 16 else re.findall(".{1,10}", value)
        rendered = r"\allowbreak{}".join("".join(map(escape, part)) for part in parts)
        return rendered.replace("://", r":\allowbreak{}//").replace("--", "-{}-")

    lines = []
    for line in text.expandtabs(4).splitlines():
        content = line.lstrip(" ")
        indent = min(12, len(line) - len(content))
        lines.append((rf"\hspace*{{{indent}ex}}" if indent else "") + re.sub(r"[^ ]+", word, content))
    return (r"\strut{}" if lines and not lines[0] else "") + r"\newline{}\strut{}".join(lines)


def _parts(cell: str) -> Iterator[str]:
    # Longtable can only break a page between rows.
    start = size = 0
    for i, char in enumerate(cell):
        size += 20 if char.isspace() and char != " " else 1 if char.isascii() else 10
        if size >= 300:
            yield cell[start:i+1]
            start, size = i + 1, 0
    yield cell[start:]


def _table(block: Table) -> str:
    widths = [0.44, 0.56] if len(block.headers) == 2 else [0.36, 0.32, 0.32]
    columns = "".join(rf">{{\raggedright\arraybackslash}}p{{\dimexpr {w}\linewidth-2\tabcolsep}}" for w in widths)
    header = " & ".join(r"\color{sea}\textbf{" + _tex(s) + "}" for s in block.headers)
    lines = [r"\begingroup\small", rf"\begin{{longtable}}{{{columns}}}", header + r" \\ \hline\endhead"]
    for i, row in enumerate(block.rows):
        for part in zip_longest(*map(_parts, row), fillvalue=""):
            cells = [r"\textbf{" + _tex(s) + "}" if (i, j) in block.bold else _tex(s) for j, s in enumerate(part)]
            lines.append(r"\strut{}" + " & ".join(cells) + r" \\")
    return "\n".join([*lines, r"\hline\end{longtable}\endgroup"])


def _gap(gap: Gap) -> str:
    low, high = min(0, gap.low, gap.start), max(0, gap.high, gap.end)
    scale = 94 / (high - low or 1)
    zero = 3 - low * scale if high != low else 50
    left, start = zero + gap.low * scale, zero + gap.start * scale
    interval, width = (gap.high - gap.low) * scale, (gap.end - gap.start) * scale
    return rf"""\begin{{minipage}}{{\linewidth}}
\setlength{{\unitlength}}{{.01\linewidth}}
\begin{{picture}}(100,8)
\color{{ink!30}}\put(3,4){{\line(1,0){{94}}}}
\color{{ink}}\put({zero:.2f},1.7){{\line(0,1){{5}}}}
\put({zero:.2f},0.5){{\makebox(0,0){{\scriptsize 0}}}}
\color{{sea}}\linethickness{{1.5pt}}\put({left:.2f},4){{\line(1,0){{{interval:.2f}}}}}
\put({left:.2f},3){{\line(0,1){{2}}}}\put({left+interval:.2f},3){{\line(0,1){{2}}}}
\linethickness{{4pt}}\put({start:.2f},4){{\line(1,0){{{width:.2f}}}}}
\put({start:.2f},4){{\circle*{{1.6}}}}\put({start+width:.2f},4){{\circle*{{1.6}}}}
\end{{picture}}
\par\small {gap.caption()}
\end{{minipage}}"""


def _tex_block(block: Block) -> str:
    if isinstance(block, Heading):
        size = {1: r"\LARGE\rmfamily", 2: r"\Large", 3: r"\large"}.get(block.level, r"\normalsize")
        return rf"\Needspace{{6\baselineskip}}\section*{{\color{{sea}}{size} {_tex(block.text)}}}"
    if isinstance(block, Paragraph):
        return r"\strut{}" + _tex(block.text)
    if isinstance(block, Box):
        lines = [r"\begin{shaded*}", r"{\large\color{sea}\bfseries " + _tex(block.lines[0]) + "}"]
        return "\n".join([*lines, *(r"\par " + _tex(s) for s in block.lines[1:]), r"\end{shaded*}"])
    if isinstance(block, Gap):
        return _gap(block)
    return _table(block)


def latex(blocks: list[Block]) -> str:
    return _PREAMBLE + "\n\n".join(map(_tex_block, blocks)) + "\n\\end{document}\n"


def compile_pdf(public: Path, stamp: str) -> str:
    """A failed build must never leave a PDF from an earlier step."""
    pdf = public / "report.pdf"
    pdf.unlink(missing_ok=True)
    epoch = int(datetime.fromisoformat(stamp).timestamp())
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch), FORCE_SOURCE_DATE="1", TZ="UTC")
    command = ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "report.tex"]
    try:
        with TemporaryDirectory(dir=public.parent) as temp:
            path = Path(temp)
            (path / "report.tex").write_bytes((public / "report.tex").read_bytes())
            result = subprocess.run(command, cwd=path, env=env, timeout=60, capture_output=True,
                                    stdin=subprocess.DEVNULL)
            output = path / "report.pdf"
            if result.returncode or not output.is_file() or not output.stat().st_size:
                return "PDF was not made. pdflatex failed to produce a document."
            output.replace(pdf)
    except FileNotFoundError:
        return "PDF was not made. pdflatex is missing."
    except subprocess.TimeoutExpired:
        return "PDF was not made. pdflatex timed out after 60 seconds."
    except OSError:
        return "PDF was not made. Could not run pdflatex or save its output."
    return ""
