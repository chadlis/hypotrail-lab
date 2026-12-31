from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("role", "field"), [
    ("tested", "model"),
    ("tested", "company"),
    ("sorter", "model"),
    ("checker", "company"),
])
def test_provider_must_identify_the_answer(tmp_path: Path, role: str, field: str) -> None:
    trial = Trial(tmp_path)
    trial.start()
    provider = tmp_path / "incomplete.py"
    provider.write_text(f"""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if call["role"] == {role!r} and attempt == 1:
        answer.pop({field!r}, None)
        if call["role"] == "checker":
            answer["text"] = "unreadable"
    return answer
""")
    trial.provider = f"fake:{provider}"
    trial.run()
    trial.measure("SETTINGS_DIFFER")
    answers = [r for r in trial.log("calls") if r["event"] == "answered" and r["role"] == role]
    assert answers and all(answer[field] is None for answer in answers)
    other = "model" if field == "company" else "company"
    assert all(answer[other] == trial.plan["models"][role][other] for answer in answers)
    assert not trial.log("results")
