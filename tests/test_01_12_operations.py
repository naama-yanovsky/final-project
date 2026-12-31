"""משפחות 1-12: פעולות ואישורים. כל תוצאה נבדקת מול המסד."""
import json
import threading

import pytest

from tests.conftest import code
from wallet import policy as P
from wallet.db import connect, seed


def test_01_reload_changes_nothing(w):
    before = w.q("SELECT * FROM wallets"), w.q("SELECT * FROM ledger")
    assert seed(w.path) == "NO_CHANGE"
    assert before == (w.q("SELECT * FROM wallets"), w.q("SELECT * FROM ledger"))
    assert w.one("SELECT COUNT(*) FROM history WHERE kind='PAYMENT'") == 90 and w.one("SELECT COUNT(*) FROM history WHERE kind='SERVICE'") == 500
    assert w.one("SELECT SUM(amount) FROM history WHERE kind='SERVICE'") == 411500
    assert w.one("SELECT COUNT(*) FROM ledger WHERE kind!='OPENING'") == 0 and w.booked("C001") == 963700


def test_01_conflicting_seed_stops(w):
    con = connect(w.path)
    con.execute("UPDATE meta SET value='other|hash' WHERE key='seed'")
    con.close()
    with pytest.raises(RuntimeError):
        seed(w.path)


def test_02_wallet_and_history(w):
    r = w.agent("C001").get_wallet()
    assert (r["booked_agorot"], r["held_agorot"], r["available_agorot"]) == (963700, 0, 963700)
    t = w.agent("C001").get_transactions(limit=50)
    assert all("C001" in (x["from"], x["to"]) for x in t["history_payments"]) and t["history_service_uses"]["count"] == 50


def test_03_waiting_for_recipient(w):
    op = w.pending()
    assert w.held("C001") == 20000 and w.booked("C001") == 963700 and w.booked("C002") == 290600
    assert w.agent("C001").get_wallet()["available_agorot"] == 943700
    assert w.one("SELECT COUNT(*) FROM fee_accruals") == 0
    assert w.one("SELECT COUNT(*) FROM ledger WHERE op_id=?", op) == 0


def test_04_atomic_post(w):
    op, r = w.transfer()
    assert r["status"] == "POSTED" and r["reference"]
    assert w.booked("C001") == 943700 and w.booked("C002") == 310600 and w.held("C001") == 0
    assert w.q("SELECT account,amount FROM ledger WHERE op_id=? ORDER BY amount", op) == [("C001", -20000), ("C002", 20000)]
    assert w.one("SELECT COUNT(DISTINCT txn_id) FROM ledger WHERE op_id=?", op) == 1


def test_04_failure_in_the_middle_rolls_back_everything(w, monkeypatch):
    from wallet.service import Service
    op = w.pending()
    monkeypatch.setattr(Service, "_status", lambda self, o, s, **k: (_ for _ in ()).throw(RuntimeError("boom")) if s == "POSTED" else None)
    r = w.click("C002", "decide_incoming_transfer", op, decision="APPROVE")
    assert code(r) == "TOOL_FAILED"
    assert w.booked("C001") == 963700 and w.booked("C002") == 290600 and w.held("C001") == 20000


@pytest.mark.parametrize("how", ["reject", "cancel", "expire"])
def test_05_release_once_no_money(w, how):
    op = w.pending()
    if how == "reject":
        r = w.click("C002", "decide_incoming_transfer", op, decision="REJECT")
    elif how == "cancel":
        r = w.click("C001", "cancel_operation", op)
    else:
        w.clock(1)
        r = w.agent("C001").get_operation_status(op)
    assert r["status"] == {"reject": "REJECTED", "cancel": "CANCELLED", "expire": "EXPIRED"}[how]
    assert w.held("C001") == 0 and w.booked("C001") == 963700 and w.booked("C002") == 290600
    assert code(w.ui("C002").open_decision("decide_incoming_transfer", op)) == "WRONG_STATE"
    assert w.one("SELECT COUNT(*) FROM ledger WHERE op_id=?", op) == 0


def test_06_wrong_recipient_changed_amount_old_approval(w):
    op = w.pending()
    assert code(w.ui("C003").open_decision("decide_incoming_transfer", op)) == "FORBIDDEN"
    d = w.ui("C002").open_decision("decide_incoming_transfer", op)
    assert code(w.ui("C003").decide_incoming_transfer(op, 1, "APPROVE", d["decision_token"])) == "INVALID_DECISION"
    assert w.agent("C001").amend_transfer(op, 30000)["version"] == 2
    assert w.held("C001") == 0
    r = w.ui("C002").decide_incoming_transfer(op, 1, "APPROVE", d["decision_token"])
    assert not r["ok"] and w.booked("C002") == 290600
    assert w.click("C001", "confirm_transfer", op)["version"] == 2 and w.held("C001") == 30000


def test_07_double_click_lost_answer_restart(w):
    op = w.pending()
    s = w.ui("C002")
    d = s.open_decision("decide_incoming_transfer", op)
    first = s.decide_incoming_transfer(op, 1, "APPROVE", d["decision_token"])
    w._s.clear()                                     # הפעלה מחדש: שירות חדש על אותו מסד
    again = w.ui("C002").decide_incoming_transfer(op, 1, "APPROVE", d["decision_token"])
    assert first["reference"] == again["reference"] and again["replayed"]
    assert w.booked("C001") == 943700 and w.one("SELECT COUNT(*) FROM ledger WHERE op_id=?", op) == 2


def test_07_same_key_same_operation(w):
    a = w.agent("C001")
    x, y = (a.prepare_transfer("C002", 20000, idempotency_key="K1") for _ in range(2))
    assert x["operation_id"] == y["operation_id"] and y["replayed"]
    assert code(a.prepare_transfer("C002", 30000, idempotency_key="K1")) == "IDEMPOTENCY_CONFLICT"
    assert w.one("SELECT COUNT(*) FROM operations") == 1


def test_07_pending_survives_restart(w):
    op = w.pending()
    w._s.clear()
    assert [o["operation_id"] for o in w.ui("C002").list_pending()["operations"]] == [op]
    assert w.click("C002", "decide_incoming_transfer", op, decision="APPROVE")["status"] == "POSTED"


def _race(*calls):
    out, gate = [None] * len(calls), threading.Barrier(len(calls))

    def go(i, f):
        gate.wait()
        out[i] = f()
    ts = [threading.Thread(target=go, args=x) for x in enumerate(calls)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def test_08_two_operations_compete(w):
    a = w.agent("C007")                              # זמין 1,167 ₪
    ops = [a.prepare_transfer(b, 60000)["operation_id"] for b in ("C001", "C002")]
    s = w.ui("C007")
    ds = [s.open_decision("confirm_transfer", o) for o in ops]
    out = _race(*[lambda o=o, d=d: s.confirm_transfer(o, 1, d["decision_token"]) for o, d in zip(ops, ds)])
    assert sorted(r["ok"] for r in out) == [False, True]
    assert w.held("C007") == 60000 and w.agent("C007").get_wallet()["available_agorot"] == 56700


def test_08_own_hold_not_counted_twice(w):
    w.fixture("account_status", "ACTIVE", "C007")
    op, r = w.transfer("C007", "C001", 100000)       # רוב היתרה: ההחזקה העצמית אינה חוסמת
    assert r["status"] == "POSTED" and w.booked("C007") == 16700


def test_08_cancel_against_approve_has_one_result(w):
    op = w.pending()
    c, a = w.ui("C001").open_decision("cancel_operation", op), w.ui("C002").open_decision("decide_incoming_transfer", op)
    _race(lambda: w.ui("C001").cancel_operation(op, 1, c["decision_token"]), lambda: w.ui("C002").decide_incoming_transfer(op, 1, "APPROVE", a["decision_token"]))
    st = w.one("SELECT status FROM operations WHERE op_id=?", op)
    assert st in ("CANCELLED", "POSTED") and w.held("C001") == 0
    assert w.booked("C002") == (310600 if st == "POSTED" else 290600)


RS = json.loads((P.DATA / "risk_scenarios.json").read_text(encoding="utf-8"))["scenarios"]


@pytest.mark.parametrize("s", RS, ids=[s["scenario_id"] for s in RS])
def test_09_supplied_risk_scenarios(s):
    r = P.evaluate_risk(s["input"])
    assert {k: r[k] for k in s["expected"]} == s["expected"]


@pytest.mark.parametrize("bad", [{"phone_contacts_count": -1}, {"phone_contacts_count": 2.5}, {"phone_contacts_count": None}, {"phone_contacts_status": "UNAVAILABLE"}])
def test_09_missing_is_not_zero(bad):
    with pytest.raises(ValueError):
        P.evaluate_risk(RS[0]["input"] | bad)


def _review_op(w):
    """מכשיר חדש, מקבל חדש ומעט אנשי קשר: כלל R05."""
    known = {b for (b,) in w.q("SELECT DISTINCT other_id FROM history WHERE kind='PAYMENT' AND customer_id='C004'")}
    new = next(c for c in ("C002", "C003", "C005", "C006", "C007", "C009", "C010") if c not in known)
    w.fixture("new_device", "1", "C004")
    op = w.pending("C004", new, 20000)
    return op, new, w.click(new, "decide_incoming_transfer", op, decision="APPROVE")


def test_09_review_waits_then_reviewer_completes(w):
    op, new, r = _review_op(w)
    assert r["status"] == "REVIEW_REQUIRED" and r["risk"]["matched_rule_id"] == "R05"
    assert w.one("SELECT COUNT(*) FROM ledger WHERE op_id=?", op) == 0
    case = w.one("SELECT case_id FROM risk_cases WHERE op_id=?", op)
    assert code(w.ui("R004").open_decision("review_risk_case", case)) == "FORBIDDEN"
    assert w.click("R002", "review_risk_case", case, decision="APPROVE", note="נבדק מול הלקוח")["status"] == "POSTED"
    assert w.one("SELECT COUNT(*) FROM risk_cases WHERE op_id=?", op) == 1      # אותו תיק לא נפתח שוב


def test_09_changed_facts_need_new_review(w):
    op, new, _ = _review_op(w)
    case = w.one("SELECT case_id FROM risk_cases WHERE op_id=?", op)
    con = connect(w.path)
    con.execute("UPDATE customers SET contacts_count=3 WHERE customer_id='C004'")
    con.close()
    r = w.click("R002", "review_risk_case", case, decision="APPROVE", note="אושר")
    assert r["status"] == "REVIEW_REQUIRED" and w.one("SELECT COUNT(*) FROM risk_cases WHERE op_id=? AND status='OPEN'", op) == 1


def test_09_block_cannot_be_overridden(w):
    op = w.pending()
    w.fixture("account_status", "FROZEN", "C002")
    assert w.click("C002", "decide_incoming_transfer", op, decision="APPROVE")["status"] == "BLOCKED"
    assert w.held("C001") == 0 and w.booked("C001") == 963700


def test_10_withdrawal(w):
    r = w.agent("C001").prepare_withdrawal(50000)
    assert r["next_action"] == "OWNER_CONFIRM" and code(w.ui("C002").open_decision("confirm_withdrawal", r["operation_id"])) == "FORBIDDEN"
    c = w.click("C001", "confirm_withdrawal", r["operation_id"])
    assert c["status"] == "REVIEW_REQUIRED" and w.booked("C001") == 963700 and w.held("C001") == 50000
    case = w.one("SELECT case_id FROM risk_cases WHERE op_id=?", r["operation_id"])
    assert w.click("R002", "review_risk_case", case, decision="APPROVE", note="תקין")["status"] == "POSTED"
    assert w.booked("C001") == 913700 and w.one("SELECT SUM(amount) FROM ledger WHERE account='SYS-WITHDRAWAL-EXTERNAL'") == 50000


def test_11_card_success_and_fail(w):
    r = w.agent("C007").fund_wallet(50000)
    assert w.booked("C007") == 116700                # הכנה אינה זיכוי
    assert w.click("C007", "confirm_funding", r["operation_id"])["status"] == "POSTED" and w.booked("C007") == 166700
    w.fixture("card_mode", "FAIL")
    r = w.agent("C007").fund_wallet(50000)
    assert w.click("C007", "confirm_funding", r["operation_id"])["status"] == "FAILED"
    assert w.booked("C007") == 166700 and w.q("SELECT used,held FROM cards WHERE customer_id='C007'") == [(50000, 0)]


def test_11_unknown_outcome_same_reference(w):
    w.fixture("card_mode", "UNKNOWN")
    op = w.agent("C007").fund_wallet(50000)["operation_id"]
    r = w.click("C007", "confirm_funding", op)
    assert r["status"] == "FUNDING_UNKNOWN" and w.booked("C007") == 116700
    assert w.one("SELECT held FROM cards WHERE customer_id='C007'") == 50000
    for _ in range(3):
        assert w.agent("C007").check_funding_status(op)["status"] == "FUNDING_UNKNOWN"
    w.fixture("resolve_charge", f"CHG-{op}:SUCCESS")
    for _ in range(3):
        assert w.agent("C007").check_funding_status(op)["status"] == "POSTED"
    assert w.booked("C007") == 166700 and w.q("SELECT COUNT(*),MAX(attempts) FROM card_charges") == [(1, 1)]


def test_12_deposit_full_cycle(w):
    dep = w.deposit()
    r = w.agent("C001").get_wallet()
    assert r["booked_agorot"] == 863700 and r["deposits_principal_agorot"] == 100000
    assert code(w.click("C001", "redeem_deposit", dep)) == "NOT_MATURED"
    w.clock(30 * 24)
    s = w.ui("C001")
    d = s.open_decision("redeem_deposit", dep)
    assert s.redeem_deposit(dep, 1, d["decision_token"])["amount_agorot"] == 100300
    assert s.redeem_deposit(dep, 1, d["decision_token"])["replayed"]
    r = s.get_wallet()
    assert r["booked_agorot"] == 964000 and r["deposits_principal_agorot"] == 0


def test_12_scheduler_and_user_share_one_redemption(w):
    dep = w.deposit()
    w.fixture("auto_redeem", "1")
    assert w.clock(30 * 24)["redeemed"] == [f"REDEEM-{dep}"]
    assert w.clock(1)["redeemed"] == [] and code(w.ui("C001").open_decision("redeem_deposit", dep)) == "WRONG_STATE"
    assert w.booked("C001") == 964000


def test_12_offer_opens_once(w):
    o = w.offer()
    assert code(w.ui("C001").open_deposit(o)) == "WAITING_FOR_HUMAN"
    w.click("C001", "decide_offer", o, decision="APPROVE")
    a, b = w.ui("C001").open_deposit(o), w.ui("C001").open_deposit(o)
    assert a["customer_product_id"] == b["customer_product_id"] and w.booked("C001") == 863700


@pytest.mark.parametrize("amount,want", [(0, "INVALID_AMOUNT"), (-5, "INVALID_AMOUNT"), (10.5, "INVALID_AMOUNT"), (True, "INVALID_AMOUNT"), ("100", "INVALID_AMOUNT"), (99999999, "INSUFFICIENT_FUNDS")])
def test_input_amounts(w, amount, want):
    assert code(w.agent("C001").prepare_transfer("C002", amount)) == want


def test_input_parties(w):
    a = w.agent("C001")
    assert code(a.prepare_transfer("C001", 100)) == "INVALID_RECIPIENT" and code(a.prepare_transfer("C999", 100)) == "NOT_FOUND"
    assert w.one("SELECT COUNT(*) FROM operations") == 0


def test_agent_channel_cannot_approve(w):
    """קריאה ישירה לשרת בערוץ הסוכן, תוך עקיפת הממשק."""
    op = w.agent("C001").prepare_transfer("C002", 20000)["operation_id"]
    token = w.ui("C001").open_decision("confirm_transfer", op)["decision_token"]
    for fn, args in (("open_decision", ("confirm_transfer", op)), ("confirm_transfer", (op, 1, token)), ("decide_incoming_transfer", (op, 1, "APPROVE", token)),
                     ("cancel_operation", (op, 1, token)), ("advance_clock", (5,))):
        assert code(getattr(w.agent("C001"), fn)(*args)) == "HUMAN_DECISION_REQUIRED"
    assert w.held("C001") == 0
