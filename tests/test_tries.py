from pathlib import Path

from tests.support import Trial


def study(tmp_path: Path) -> Trial:
    t = Trial(tmp_path)
    for role, tries in {"tested": 2, "namer": 1, "checker": 4, "sorter": 3}.items():
        t.plan["models"][role].update(tries=tries, price_in=0, price_out=1)
    t.save()
    return t


def test_attempts_in_estimate_and_reservations(tmp_path: Path) -> None:
    t = study(tmp_path)
    # Known cases have 7 namings, 7 checks and 10 sorts, allowing 65 attempts.
    # A game has 4 tested attempts of 500 tokens and 13 helper attempts of 100.
    data = t.cli("check")["data"]
    assert data["calls"] == 65 + 48 * 17
    assert data["highest_cost"] == (6500 + 48 * 3300) / 1_000_000
    t.freeze()
    t.run("--stop-after", "1", expect="STOPPED")
    ledger = t.log("ledger")
    assert max(row["reserved"] for row in ledger) == 0.0098
    assert ledger[-1]["reserved"] == 0.0078


def test_exhausted_game_and_unreadable_helper(tmp_path: Path) -> None:
    t = study(tmp_path)
    t.start()
    provider = tmp_path / "failure.py"
    provider.write_text("def reply(call, attempt): return {'status': 'error'}\n")
    t.provider = f"fake:{provider}"
    t.run("--stop-after", "1", expect="STOPPED")
    assert [r["attempt"] for r in t.log("calls") if r["event"] == "error"] == [1, 2]
    assert t.log("ledger")[-1]["reserved"] == 0.0065

    provider.write_text("""
from tests.fake import reply as normal
def reply(call, attempt):
    answer = normal(call, attempt)
    if call['role'] == 'checker' and not call['record_id'].startswith('known-'):
        answer['text'] = '?'
    return answer
""")
    t.run()
    t.measure()
    assert sum(r["lost_reason"] == "no_answer" for r in t.log("results")) == 1
    assert [r["attempt"] for r in t.log("calls") if r.get("text") == "?"] == [1, 2, 3, 4] * 47
    # Four output tokens per answer, 20 known answers and eight per readable game.
    ledger = t.log("ledger")
    assert ledger[-1]["spent"] == 4 * (20 + 47 * 8) / 1_000_000
    assert ledger[-1]["reserved"] == 0
