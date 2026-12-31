"""הגנות שנוספו להרצה בתשלום: תקרת הוצאה, המשך אחרי עצירה, וחתימת קוד."""
import json
import sys

import pytest

import eval.run_eval as E
from wallet.demo_model import DemoModel
from wallet.version import code_version


class Paid(DemoModel):
    """כללי ההדגמה, עם דיווח טוקנים כמו מודל בתשלום. אין קריאת רשת."""
    def _generate(self, *a, **k):
        r = super()._generate(*a, **k)
        r.generations[0].message.usage_metadata = {"input_tokens": 10_000, "output_tokens": 100, "total_tokens": 10_100}
        return r


def run(monkeypatch, tmp_path, *args, model=None):
    for f in ("tasks.json", "tasks.lock"):
        (tmp_path / f).write_bytes((E.Path(E.__file__).parent / f).read_bytes())
    monkeypatch.setattr(E, "HERE", tmp_path)
    monkeypatch.setattr(E, "get_model", lambda: (model or Paid(), "openai:gpt-5.4-mini"))
    monkeypatch.setattr(sys, "argv", ["run_eval", *args])
    E.main()


def saved(tmp_path):
    return [json.loads(x) for f in tmp_path.glob("trial/progress_*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]


def test_safety_stops_at_price_cap_then_resumes(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="נעצר לפני"):
        run(monkeypatch, tmp_path, "--limit", "3", "--max-usd", "0.07")
    before = saved(tmp_path)
    assert 0 < len(before) < 6 and E.cost(before, "openai:gpt-5.4-mini") <= 0.07 + 1e-9
    run(monkeypatch, tmp_path, "--limit", "3", "--max-usd", "9")
    after = saved(tmp_path)
    assert len(after) == 6 and after[:len(before)] == before                      # מה שכבר שולם לא רץ שוב
    d = json.loads((tmp_path / "trial" / "results.json").read_text(encoding="utf-8"))
    assert d["code_version"] == code_version() and len(d["rows"]) == 6 and not (tmp_path / "results").exists()


def test_safety_model_failure_is_not_recorded(monkeypatch, tmp_path):
    class Down(Paid):
        def _generate(self, *a, **k):
            raise ConnectionError("אין יתרה")
    with pytest.raises(SystemExit, match="המודל לא ענה"):
        run(monkeypatch, tmp_path, "--limit", "1", model=Down())
    assert saved(tmp_path) == []


def test_invalid_call_tells_the_agent_what_to_fix(tmp_path):
    """שדה חסר: הסוכן מקבל את שם השדה, ובקריאה מתוקנת הפעולה מוכנה."""
    from wallet.agents import Budget, Run
    from wallet.db import seed
    from wallet.mcp_client import Hub
    path = tmp_path / "w.db"
    seed(path)
    hub = Hub(path)
    try:
        run = Run(None, hub, "DEMO-C007", "COR-T", Budget())
        bad = run.call("wallet", "fund_wallet", {}, ["fund_wallet"])
        assert bad["error"]["code"] == "INVALID_CALL" and "amount_agorot" in bad["error"]["message"]
        assert run.call("wallet", "fund_wallet", {"amount_agorot": 50000}, ["fund_wallet"])["status"] == "AWAITING_OWNER"
        assert "agorot" in run.schema("fund_wallet")["function"]["parameters"]["properties"]["amount_agorot"]["description"]
    finally:
        hub.close()


def test_risk_check_done_is_not_a_money_claim():
    from wallet.agents import verify_answer
    assert not verify_answer("בדיקת הסיכון הושלמה ומותר", "", "")
    assert verify_answer("בדיקת הסיכון הושלמה וההעברה בוצעה", "", "")
    assert verify_answer("ההעברה בוצעה", "", "")
