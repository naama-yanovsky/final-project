"""עולם בדיקה: משותף לבדיקות הקוד ולהערכת הסוכנים. מדמה לחיצות של אדם במסך."""
from __future__ import annotations

from .db import connect, create_session, seed
from .service import Service


class World:
    """עולם בדיקה נקי. ui = מסך של אדם, agent = הערוץ שהסוכן רואה."""

    def __init__(self, path):
        self.path = path
        seed(path)
        self._s = {}

    def _get(self, who, channel):
        ident = who if who.startswith("DEMO") else f"DEMO-{who}"
        if (ident, channel) not in self._s:
            self._s[ident, channel] = Service(self.path, create_session(self.path, ident, channel))
        return self._s[ident, channel]

    def ui(self, who):
        return self._get(who, "HUMAN_UI")

    def agent(self, who):
        return self._get(who, "AGENT")

    def q(self, sql, *a):
        con = connect(self.path)
        try:
            return [tuple(r) for r in con.execute(sql, a)]
        finally:
            con.close()

    def one(self, sql, *a):
        return self.q(sql, *a)[0][0]

    def click(self, who, action, target, **kw):
        """מה שמסך ההחלטה עושה: פותח תנאים ואז שולח את האסימון שהתקבל."""
        s = self.ui(who)
        d = s.open_decision(action, target)
        if not d["ok"]:
            return d
        name = {"redeem_deposit": "customer_product_id", "review_offer": "offer_id", "decide_offer": "offer_id", "review_risk_case": "case_id",
                "decide_preference": "preference_id"}.get(action, "operation_id")
        return getattr(s, action)(**{name: target, "version": d["version"], "decision_token": d["decision_token"], **kw})

    def booked(self, c):
        return self.one("SELECT booked FROM wallets WHERE customer_id=?", c)

    def held(self, c):
        return self.one("SELECT COALESCE(SUM(amount),0) FROM holds WHERE customer_id=? AND status='ACTIVE'", c)

    def pending(self, a="C001", b="C002", amount=20000):
        r = self.agent(a).prepare_transfer(b, amount)
        assert r["ok"], r
        c = self.click(a, "confirm_transfer", r["operation_id"])
        assert c["status"] == "PENDING_RECIPIENT", c
        return r["operation_id"]

    def transfer(self, a="C001", b="C002", amount=20000):
        op = self.pending(a, b, amount)
        return op, self.click(b, "decide_incoming_transfer", op, decision="APPROVE")

    def clock(self, hours):
        return self.ui("ADMIN").advance_clock(hours)

    def fixture(self, name, value, cid=None):
        r = self.ui("ADMIN").set_fixture(name, value, cid)
        assert r["ok"], r

    def fake_posted(self, a, b, amount, at="2026-12-25T22:00:00Z"):
        """מונה פתיחה לבדיקה: פעולה שהושלמה, עם תנועה מאוזנת מול חשבון בדיקה."""
        con = connect(self.path)
        n = con.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        con.execute("INSERT INTO operations(op_id,type,status,version,customer_id,other_id,amount,created_at,posted_at) VALUES(?,'P2P_TRANSFER','POSTED',1,?,?,?,?,?)",
                    (f"FIX-{n}", a, b, amount, at, at))
        con.close()

    def offer(self, who="C001", product="DP030", amount=100000):
        r = self.agent(who).prepare_offer(product, amount)
        assert r["ok"], r
        rep = self.one("SELECT rep_id FROM customers WHERE customer_id=?", who)
        assert self.click(rep, "review_offer", r["offer_id"], decision="APPROVE")["status"] == "PENDING_CUSTOMER"
        return r["offer_id"]

    def deposit(self, who="C001", product="DP030", amount=100000):
        o = self.offer(who, product, amount)
        assert self.click(who, "decide_offer", o, decision="APPROVE")["status"] == "ACCEPTED"
        r = self.ui(who).open_deposit(o)
        assert r["ok"], r
        return r["customer_product_id"]
