from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize("saved", [0, 17, 288])
def test_record_creation_resumes_from_existing_prefix(tmp_path: Path, saved: int) -> None:
    t = Trial(tmp_path)
    t.plan["stages"][0]["repeats"] = 12
    t.start()
    closed = t.work / "closed"
    state = closed / "state.json"
    frozen = state.read_bytes()
    t.run("--stop-after", "0", expect="STOPPED")
    records = closed / "records.jsonl"
    original = records.read_bytes().splitlines(keepends=True)
    prefix = b"".join(original[:saved])
    records.write_bytes(prefix + (original[17][:15] if saved == 17 else b""))
    if saved == 288:
        # The old writer could finish all records before saving the run.
        state.write_bytes(frozen)
    t.run("--stop-after", "1", expect="STOPPED")
    games = t.log("records")
    assert records.read_bytes().startswith(prefix)
    assert len(games) == len({g["record_id"] for g in games}) == 288
    assert len({(g["layout"], g["group"], g["repeat"]) for g in games}) == 288
    assert [g["order"] for g in games] == list(range(288))
    assert {row["record_id"] for row in t.log("calls")} == {games[0]["record_id"]}
