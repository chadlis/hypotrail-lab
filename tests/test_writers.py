import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from hypotrail.writers import Block, Box, Gap, Heading, Paragraph, Table, compile_pdf, latex, markdown

STAMP = "2024-01-01T00:00:00+00:00"
MESSAGE = r"\input{other} $1.50 100% | 😀 [link](https://bad.invalid) # & ^^5c"
BLOCKS: list[Block] = [
    Heading("Question", 1), Box(["Result", MESSAGE]), Paragraph(MESSAGE + "\n# header <script>"),
    Table(["Measure", "Group"], [["Errors", "5"], ["Shared", MESSAGE]], {(0, 1)}),
    Gap(-0.2, 0.6, 0.1, 0.2), Heading("Checker", 4), Box(["State", "\nLeading line"]),
    Paragraph("Unicode spacing\u2003and codes " + "😀" * 24),
]


def test_both_writers_escape_untrusted_text() -> None:
    md, tex = markdown(BLOCKS), latex(BLOCKS)
    assert "**5**" in md and r"\textbf{5}" in tex
    assert "[link](" not in md and "https://" not in md and "<script>" not in md
    assert "\n# header" not in md and r"\|" in md
    assert "https://" not in latex([Paragraph("https://a.com")])
    assert "[link](https://" not in tex and r"\input" not in tex and "^^5c" not in tex and "[U+1F600]" in tex
    assert all(c in tex for c in (r"\$", r"\%", r"\{", r"\&"))
    caption = "from 10.0 to 20.0 points, interval from -20.0 to 60.0"
    assert caption in md and caption in tex


def test_numbers_stay_legible_in_markdown() -> None:
    assert markdown([Paragraph("0.125"), Paragraph("-0.125")]) == "0.125\n\n-0.125\n"


def install(path: Path, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(path))
    binary = path / "pdflatex"
    binary.write_text("#!/bin/sh\n" + script)
    binary.chmod(0o700)


@pytest.mark.parametrize(("script", "reason"), [
    ("", "missing"), ("echo private; exit 7", "failed"), ("exec /bin/sleep 120", "60"),
])
def test_bad_compiler_removes_stale_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         script: str, reason: str) -> None:
    if script:
        install(tmp_path, script, monkeypatch)
    else:
        monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "report.tex").write_text("new")
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"old")
    run = subprocess.run
    with patch("subprocess.run", side_effect=lambda *a, **kw: run(*a, **(kw | {"timeout": 0.3}))) as call:
        warning = compile_pdf(tmp_path, STAMP)
        if script:
            assert call.call_args.kwargs["timeout"] == 60
    assert "PDF" in warning and reason in warning and "private" not in warning and "\n" not in warning
    assert not pdf.exists()


def test_compiler_sandbox_and_epoch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(tmp_path, """case " $* " in *" -no-shell-escape "*) ;; *) exit 2 ;; esac
[ "$SOURCE_DATE_EPOCH" = 1704067200 ] || exit 3
echo ok > report.pdf
""", monkeypatch)
    (tmp_path / "report.tex").write_text("new")
    assert not compile_pdf(tmp_path, STAMP)
    assert (tmp_path / "report.pdf").read_bytes() == b"ok\n"


@pytest.mark.skipif(not shutil.which("pdflatex"), reason="requires TeX Live")
def test_reproducible_pdf(tmp_path: Path) -> None:
    (tmp_path / "report.tex").write_text(latex(BLOCKS))
    assert not compile_pdf(tmp_path, STAMP)
    pdf = tmp_path / "report.pdf"
    first = pdf.read_bytes()
    assert first.startswith(b"%PDF")
    assert not compile_pdf(tmp_path, STAMP)
    assert pdf.read_bytes() == first
    assert sorted(os.listdir(tmp_path)) == ["report.pdf", "report.tex"]
