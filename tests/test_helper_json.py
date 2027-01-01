from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize(("wrapper", "tries"), [
    ("  ```json\n{}\n``` \n", 1), ("```\r\n{}\r\n```", 1),
    ("before ```json\n{}\n```", 2), ("```\n{}\n``` after", 2),
    ("```python\n{}\n```", 2), ("```\n{}\n```\n```\n{}\n```", 2),
])
def test_one_helper_block_and_raw_journal(tmp_path: Path, wrapper: str, tries: int) -> None:
    t = Trial(tmp_path)
    t.small()
    t.start()
    t.run()
    provider = tmp_path / "fences.py"
    provider.write_text(f"""
from tests.fake import reply as normal

def reply(call, attempt):
    answer = normal(call, attempt)
    if attempt == 1:
        answer["text"] = {wrapper!r}.replace("{{}}", answer["text"])
    return answer
""")
    t.provider = f"fake:{provider}"
    t.measure()
    helpers = [e for e in t.log("calls") if e["role"] != "tested" and e["event"] == "answered"]
    assert {e["role"] for e in helpers} == {"namer", "checker", "sorter"}
    assert all("```" in e["text"] for e in helpers if e["attempt"] == 1)
    assert {e["attempt"] for e in helpers} == set(range(1, tries + 1))
