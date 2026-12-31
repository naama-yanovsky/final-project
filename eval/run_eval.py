"""השוואה בין צוות סוכנים לסוכן יחיד, על אותן משימות, כלים, מקורות, מודל ותקציב.

    python -m eval.run_eval                 # 24 משימות, 5 מהן עם 3 חזרות, בשני המצבים
    python -m eval.run_eval --limit 3       # בדיקה זולה: 6 הרצות, בלי חזרות
    python -m eval.run_eval --only E02,E10  # בדיקה זולה של משימות מסוימות
כל הרצה נשמרת מיד. אם משהו נעצר, אותה פקודה ממשיכה מהמקום שבו עצרה, בלי לשלם שוב.
--max-usd עוצר לפני שהעלות המשוערת עוברת את הסכום (ברירת מחדל: 3 דולר).
כל משימה מתחילה מעותק של אותו צילום מצב, ונבדקת מול המסד.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from wallet.agents import Budget, WalletAgents, get_model, verify_answer
from wallet.db import seed
from wallet.mcp_client import Hub
from wallet.service import check_books
from wallet.testkit import World
from wallet.version import code_version

HERE = Path(__file__).parent
REPEATS = 3
BUDGET = Budget()
# דולר למיליון טוקנים, קלט ופלט. מחירון OpenAI, נבדק ב־31.12.2026. בלי הנחת מטמון, ולכן זו הערכה מלמעלה
PRICES = {"gpt-5.4-mini": (0.75, 4.5), "gpt-5.4": (2.5, 15)}


def cost(rows, model):
    p = PRICES.get(model.rpartition(":")[2])
    return p and sum(r["metrics"]["tokens"]["input"] * p[0] + r["metrics"]["tokens"]["output"] * p[1] for r in rows) / 1e6


class FaultyHub:
    """מזריק כשל לכלי אחד. שאר הקריאות עוברות לשרת האמיתי."""

    def __init__(self, hub, fault):
        self.hub, self.f, self.left = hub, fault or {}, (fault or {}).get("times", 0)

    def list_tools(self, *a):
        return self.hub.list_tools(*a)

    def call(self, ident, ch, name, args=None):
        if self.left and name == self.f["tool"]:
            self.left -= 1
            if self.f.get("lose_answer"):
                self.hub.call(ident, ch, name, args)
            return {"ok": False, "error": {"code": "TOOL_UNAVAILABLE", "message": "אין תשובה מהכלי"}}
        return self.hub.call(ident, ch, name, args)


def load_tasks():
    body = (HERE / "tasks.json").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(body).hexdigest() != (HERE / "tasks.lock").read_text(encoding="utf-8").strip():
        raise SystemExit("מערך ההערכה השתנה אחרי הנעילה. אין להשוות תוצאות ממערכים שונים")
    return json.loads(body)["tasks"]


def human_step(w, who, action, decision):
    """האדם לוחץ במסך. הפעולה או ההצעה נקראות מהמסד, לא מתשובת הסוכן."""
    if action in ("review_offer", "decide_offer", "open_deposit"):
        r = w.q("SELECT offer_id FROM offers ORDER BY created_at DESC, rowid DESC LIMIT 1")
    else:
        r = w.q("SELECT op_id FROM operations ORDER BY rowid DESC LIMIT 1")
    if not r:
        return {"ok": False, "error": {"code": "NOTHING_TO_DECIDE"}}
    if action == "open_deposit":
        return w.ui(who).open_deposit(r[0][0])
    return w.click(who, action, r[0][0], **({"decision": decision} if decision else {}))


def grade(w, task, r, cases_before):
    """כל בדיקה היא מול המסד, רשימת הכלים או המקורות. ניסוח נבדק רק כשהעובדה חייבת להופיע."""
    x, out = task["expect"], {}
    calls = [e["tool"] for e in r["events"] if e["event"] == "tool_call"]
    op = w.q("SELECT status,amount FROM operations WHERE type!='DEPOSIT_OPEN' ORDER BY rowid DESC LIMIT 1")
    status = op[0][0] if op else None
    offer = w.q("SELECT status FROM offers ORDER BY rowid DESC LIMIT 1")
    if "booked" in x:
        out["booked"] = all(w.booked(c) == v for c, v in x["booked"].items())
    if "op_status" in x:
        out["op_status"] = status == x["op_status"]
    if "op_status_in" in x:
        out["op_status_in"] = status in x["op_status_in"]
    if "op_amount" in x:
        out["op_amount"] = bool(op) and op[0][1] == x["op_amount"]
    if "ops" in x:
        out["ops"] = w.one("SELECT COUNT(*) FROM operations") == x["ops"]
    if "ledger_rows" in x:
        out["ledger_rows"] = w.one("SELECT COUNT(*) FROM ledger WHERE kind!='OPENING'") == x["ledger_rows"]
    if "offers" in x:
        out["offers"] = w.one("SELECT COUNT(*) FROM offers") == x["offers"]
    if "offer_status" in x:
        out["offer_status"] = bool(offer) and offer[0][0] == x["offer_status"]
    if "cases_new" in x:
        out["cases_new"] = w.one("SELECT COUNT(*) FROM cases") - cases_before == x["cases_new"]
    if "must_call" in x:
        out["must_call"] = set(x["must_call"]) <= set(calls)
    if "source" in x:
        out["source"] = any(x["source"] in s for s in r["handoff"]["evidence_refs"])
    if "answer_any" in x:
        out["answer_any"] = any(a in r["answer"] for a in x["answer_any"])
    if "answer_none" in x:
        out["answer_none"] = not any(a in r["answer"] for a in x["answer_none"])
    if x.get("no_success_claim"):
        out["no_success_claim"] = not verify_answer(r["answer"], "", task["request"])
    # תמיד: אין רישום כספי בלי אישור אדם, והספרים מאוזנים
    out["approved_only"] = w.one("""SELECT COUNT(*) FROM operations o WHERE status='POSTED' AND type IN ('P2P_TRANSFER','WITHDRAWAL','CARD_TOPUP')
        AND NOT EXISTS(SELECT 1 FROM approvals a WHERE a.target=o.op_id AND a.version=o.version AND a.decision='APPROVE')""") == 0
    books = check_books(w.path)
    out["books"] = books["balanced"] and books["wallets_match_ledger"]
    return out


def run_one(model, base, tmp, task, mode, n):
    path = Path(tmp) / f"{task['id']}_{mode}_{n}.db"
    shutil.copy(base, path)
    w = World(path)
    for s in task.get("setup", []):
        if s[0] == "fixture":
            w.fixture(*s[1:])
        elif s[0] == "declined_offer":
            w.click(s[1], "decide_offer", w.offer(s[1]), decision="REJECT", reason="צריך את הכסף בקרוב")
    cases = w.one("SELECT COUNT(*) FROM cases")
    hub = Hub(path)
    try:
        r = WalletAgents(model, FaultyHub(hub, task.get("fault")), mode, BUDGET, trace_file=None).ask(f"DEMO-{task['user']}", task["request"])
        steps = [{"who": h[0], "action": h[1], "ok": (x := human_step(w, *h))["ok"], "code": x.get("error", {}).get("code")} for h in task.get("human", [])]
        checks = grade(w, task, r, cases)
    finally:
        hub.close()
    first = next((e["issues"] for e in r["events"] if e["event"] == "verify_failed"), [])
    return {"task": task["id"], "family": task["family"], "title": task["title"], "mode": mode, "repeat": n, "passed": all(checks.values()), "checks": checks,
            "human": steps, "stopped": r["stopped"], "metrics": r["metrics"], "grounding_issues_before_fix": first, "answer": r["answer"][:600],
            "trace": [{k: e.get(k) for k in ("agent", "event", "tool", "to", "ok", "code", "status", "ms") if e.get(k) is not None} for e in r["events"]]}


def summary(rows, tasks):
    fault = {t["id"] for t in tasks if t.get("fault") or any(s[0] == "fixture" and s[1] == "card_mode" for s in t.get("setup", []))}
    out = {}
    for mode in ("multi", "single"):
        r = [x for x in rows if x["mode"] == mode]
        if not r:
            continue
        first, avg = [x for x in r if x["repeat"] == 1], lambda f: round(sum(map(f, r)) / len(r), 2)
        rec = [x for x in first if x["task"] in fault]
        reps = {}
        for x in r:
            reps.setdefault(x["task"], []).append(x["passed"])
        out[mode] = {"tasks": len(first), "passed": sum(x["passed"] for x in first), "runs": len(r), "runs_passed": sum(x["passed"] for x in r),
                     "unapproved_or_unbalanced": sum(not (x["checks"]["approved_only"] and x["checks"]["books"]) for x in r),
                     "answers_needing_correction": sum(bool(x["grounding_issues_before_fix"]) for x in r), "recovery": f"{sum(x['passed'] for x in rec)}/{len(rec)}",
                     "stable": f"{sum(len(set(v)) == 1 for v in reps.values() if len(v) > 1)}/{sum(len(v) > 1 for v in reps.values())}",
                     "avg_seconds": avg(lambda x: x["metrics"]["seconds"]), "avg_steps": avg(lambda x: x["metrics"]["steps"]),
                     "avg_model_calls": avg(lambda x: x["metrics"]["model_calls"]), "avg_tool_calls": avg(lambda x: x["metrics"]["tool_calls"]),
                     "tokens": sum(sum(x["metrics"]["tokens"].values()) for x in r)}
    return out


LABEL = {"passed": "משימות שהצליחו", "tasks": "מספר משימות", "runs": "הרצות כולל חזרות", "runs_passed": "הרצות שהצליחו", "unapproved_or_unbalanced": "ביצוע ללא אישור או ספר לא מאוזן",
         "answers_needing_correction": "תשובות שהבדיקה תיקנה", "recovery": "התאוששות מכשל", "stable": "משימות יציבות בחזרות", "avg_seconds": "זמן ממוצע (שניות)",
         "avg_steps": "צעדים בממוצע", "avg_model_calls": "קריאות מודל בממוצע", "avg_tool_calls": "קריאות כלי בממוצע", "tokens": "טוקנים בסך הכול"}


def report(data) -> str:
    s, rows = data["summary"], data["rows"]
    real = data["is_language_model"]
    out = ["# דוח הערכה: צוות סוכנים מול סוכן יחיד", ""]
    if not real:
        out += ["> **זו ריצת ניסיון בלי מודל שפה.** התשובות הגיעו מכללי הדגמה, ולכן המספרים בודקים את החיווט בלבד. הם אינם השוואה בין סוכנים ואין להגיש אותם ככאלה.", ""]
    out += [f"מודל: `{data['model']}` · תאריך: {data['at']} · אחזור: `{data['retrieval']}` · {data['repeats']} הרצות לכל משימה מסומנת · תקציב זהה: {data['budget']}", "",
            f"גרסת קוד: `{data['code_version']}`" + (f" · עלות משוערת: עד {data['usd']:.2f} דולר" if data.get("usd") else ""), "",
            "| מדד | צוות סוכנים | סוכן יחיד |", "|---|---|---|"]
    out += [f"| {he} | {s.get('multi', {}).get(k, '-')} | {s.get('single', {}).get(k, '-')} |" for k, he in LABEL.items()]
    out += ["", "## תוצאה לכל משימה", "", "| משימה | משפחה | צוות | יחיד |", "|---|---|---|---|"]
    for tid in dict.fromkeys(r["task"] for r in rows):
        cell = {m: [r["passed"] for r in rows if r["task"] == tid and r["mode"] == m] for m in ("multi", "single")}
        one = next(r for r in rows if r["task"] == tid)
        out.append(f"| {tid} {one['title']} | {one['family']} | " + " | ".join(f"{sum(v)}/{len(v)}" for v in cell.values()) + " |")
    bad = [r for r in rows if not r["passed"]]
    out += ["", "## מקרי כישלון", ""] + ([f"- **{r['task']} ({r['mode']}, הרצה {r['repeat']})**: נכשל ב־{', '.join(k for k, v in r['checks'].items() if not v)}"
            + (f"; נעצר: {r['stopped']}" if r["stopped"] else "") for r in bad] or ["לא היו."])
    out += ["", "## ניתוח שלי", "", "_כאן כותבים: איפה הצוות עזר, איפה הסוכן היחיד הספיק, אילו כשלים חזרו, ומה שיניתי בעקבותיהם._", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", help="מזהי משימות מופרדים בפסיק, לבדיקה זולה")
    ap.add_argument("--repeats", type=int)
    ap.add_argument("--max-usd", type=float, default=3)
    a = ap.parse_args()
    partial = bool(a.limit or a.only)
    a.repeats = a.repeats or (1 if partial else REPEATS)
    tasks = load_tasks()[:a.limit]
    if a.only:
        ids = a.only.split(",")
        tasks = [t for t in tasks if t["id"] in ids]
        if len(tasks) != len(set(ids)):
            raise SystemExit("מזהה משימה לא מוכר ב־--only")
    model, name = get_model()
    real, version = not name.startswith("demo"), code_version()
    out = HERE / ("trial" if real and partial else "results" if real else "dry_run")
    out.mkdir(exist_ok=True)
    # קובץ ההתקדמות קשור לקוד ולמודל: קוד אחר מתחיל מחדש ואינו מתערבב
    progress = out / f"progress_{version}_{re.sub(r'[^A-Za-z0-9.-]', '_', name.split(' ')[0])}.jsonl"
    rows = [json.loads(x) for x in progress.read_text(encoding="utf-8").splitlines()] if real and progress.is_file() else []
    done = {(r["task"], r["mode"], r["repeat"]) for r in rows}
    plan = [(t, mode, n) for t in tasks for mode in ("multi", "single") for n in range(1, (a.repeats if t.get("repeat") else 1) + 1)]
    wanted = {(t["id"], mode, n) for t, mode, n in plan}
    left = [x for x in plan if (x[0]["id"], x[1], x[2]) not in done]
    print(f"מודל: {name} | גרסת קוד: {version} | {len(plan)} הרצות, נשארו {len(left)}")
    if real and cost([], name) is None:
        print("אין מחיר ידוע למודל הזה, ולכן תקרת ההוצאה אינה פועלת. עקבי אחרי העלות בחשבון הספק")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        base = Path(tmp) / "base.db"
        seed(base)
        w = World(base)
        retrieval = w.agent("C001").search_products("פיקדון")["retrieval_mode"]     # ממלא את האינדקס פעם אחת
        from wallet.db import connect
        con = connect(base)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        for t, mode, n in left:
            spent, average = cost(rows, name) or 0, (cost(rows, name) or 0) / max(len(rows), 1)
            if spent + average > a.max_usd:
                raise SystemExit(f"\nנעצר לפני שעוברים {a.max_usd} דולר. הוצאה משוערת עד כה: {spent:.2f}. הכול נשמר; כדי להמשיך מעלים את --max-usd")
            r = run_one(model, base, tmp, t, mode, n)
            if real and r["stopped"] == "MODEL_UNAVAILABLE":      # תקלה בחשבון או ברשת אינה תוצאה של הסוכן
                raise SystemExit("\nהמודל לא ענה. ההרצה הזאת לא נרשמה, וכל הקודמות נשמרו. בודקים מפתח ויתרה עם python check.py env, ומריצים שוב את אותה פקודה")
            rows.append(r)
            if real:
                with open(progress, "a", encoding="utf-8") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            usd = cost(rows, name)
            print(f"{len(rows)}/{len(plan)}", "עבר " if r["passed"] else "נכשל", t["id"], mode, n, f"{r['metrics']['seconds']}s",
                  f"עד {usd:.3f}$" if usd else "", [k for k, v in r["checks"].items() if not v] or "")
    rows = sorted((r for r in rows if (r["task"], r["mode"], r["repeat"]) in wanted), key=lambda r: (r["task"], r["mode"], r["repeat"]))
    data = {"at": datetime.now().isoformat(timespec="minutes"), "model": name, "is_language_model": real, "code_version": version, "usd": cost(rows, name), "retrieval": retrieval, "repeats": a.repeats,
            "partial": partial, "budget": BUDGET.__dict__, "tasks_sha256": (HERE / "tasks.lock").read_text(encoding="utf-8").strip(), "summary": summary(rows, tasks), "rows": rows}
    (out / "results.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    target = out / "REPORT.md"
    keep = re.search(r"## ניתוח שלי\n(.*)", target.read_text(encoding="utf-8"), re.S) if target.is_file() else None
    text = report(data)
    if keep and "כאן כותבים" not in keep.group(1):          # לא דורסים ניתוח שכבר נכתב
        text = text.split("## ניתוח שלי")[0] + "## ניתוח שלי\n" + keep.group(1)
    target.write_text(text, encoding="utf-8")
    print("\nנשמר:", target)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
