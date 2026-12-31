"""ממשק Gradio.   python app.py [--reset]

--reset מתחיל ממצב פתיחה נקי (המסד הקודם נשמר בצד בשם אחר). בלי הדגל ממשיכים מהמצב השמור.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime

import gradio as gr

from wallet import policy as P
from wallet.agents import STATUS_HE, WalletAgents, get_model
from wallet.db import ROOT, connect, seed
from wallet.mcp_client import Hub

DB = ROOT / "runtime" / "wallet.db"
ACTION_HE = {"confirm_transfer": "אישור שליחה", "decide_incoming_transfer": "העברה נכנסת", "confirm_withdrawal": "אישור משיכה", "confirm_funding": "אישור טעינה מכרטיס",
             "cancel_operation": "ביטול פעולה", "review_offer": "בדיקת הצעה (נציג)", "decide_offer": "הצעת פיקדון", "redeem_deposit": "פדיון פיקדון",
             "review_risk_case": "תיק סיכון", "decide_preference": "עדכון העדפת נזילות"}
ID_ARG = {"redeem_deposit": "customer_product_id", "review_offer": "offer_id", "decide_offer": "offer_id", "review_risk_case": "case_id", "decide_preference": "preference_id"}
CHOICE = {"decide_incoming_transfer", "review_offer", "decide_offer", "review_risk_case", "decide_preference"}
TERM_HE = {"amount": "סכום", "from": "מאת", "to": "אל", "currency": "מטבע", "product_name": "מוצר", "principal": "קרן", "interest": "ריבית מדומה", "term_days": "ימי נעילה",
           "available_after": "יישאר זמין", "must_stay_liquid": "צריך להישאר זמין", "matures_at": "מועד פדיון", "matures_at_if_opened_now": "פדיון אם נפתח עכשיו",
           "rule": "כלל", "operation_id": "פעולה", "customer_id": "לקוח", "statement": "מה נאמר", "max_lock_days": "ימי נעילה מרביים", "obligation_due": "מועד הוצאה"}
TIMES = {"matures_at", "matures_at_if_opened_now", "obligation_due"}
KIND_HE = {"P2P_TRANSFER": "העברה", "OPENING": "יתרת פתיחה", "WITHDRAWAL": "משיכה", "CARD_TOPUP": "טעינה מכרטיס", "DEPOSIT_OPEN": "פתיחת פיקדון", "DEPOSIT_REDEEM": "פדיון פיקדון"}
CSS = """
.gradio-container{direction:rtl;width:100%!important;max-width:1150px!important;margin:auto}
.gradio-container .prose,.gradio-container .prose *,.gradio-container input,.gradio-container textarea,.balance *{direction:rtl;text-align:right}
.gradio-container .prose code{direction:ltr;unicode-bidi:isolate}
.gradio-container .prose ul,.gradio-container .prose ol{padding:0 1.4em 0 0;margin:.4em 0}
.gradio-container input[role=listbox]{padding-right:34px!important}
.balance{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.balance div{border:1px solid var(--border-color-primary);border-radius:10px;padding:14px}
.balance b{display:block;font-size:1.6rem}
.note{padding:10px 14px;border-radius:8px;background:var(--background-fill-secondary)}
"""


def when(ts):
    """שעה לתצוגה לפי שעון ישראל. במסד נשמר UTC."""
    return P.parse(ts).astimezone(P.IL).strftime("%d.%m.%Y %H:%M") if ts else "לבירור"


class App:
    def __init__(self, reset=False):
        if reset and DB.exists():
            # מצב נקי בלי למחוק: הקובץ הקודם נשמר לצד החדש
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                f = DB.with_name(DB.name + suffix)
                if f.exists():
                    f.rename(DB.with_name(f"wallet_{stamp}.db{suffix}"))
        self.seeded = seed(DB)
        self.hub = Hub(DB)
        self.model, self.model_name = get_model()
        con = connect(DB)
        self.people = [(f"{r['name']} · {r['identity_id'].removeprefix('DEMO-')}" + (" · בודק סיכון" if "RISK" in r["roles"] else ""), r["identity_id"])
                       for r in con.execute("SELECT * FROM identities")]
        con.close()

    def ui(self, who, tool, **args):
        return self.hub.call(who, "HUMAN_UI", tool, args)

    # -------------------------------------------------------- תצוגות
    def wallet(self, who):
        if not who.startswith("DEMO-C"):
            return "<div class='note'>המסך הזה מיועד ללקוח. בוחרים לקוח למעלה.</div>", [], []
        w, t = self.ui(who, "get_wallet"), self.ui(who, "get_transactions", limit=15)
        if not (w["ok"] and t["ok"]):
            return "<div class='note'>לא ניתן לקרוא את הארנק כרגע.</div>", [], []
        cards = [("זמין לשימוש", w["available"]), ("יתרה רשומה", w["booked"]), ("שמור לפעולות", w["held"]), ("קרן בפיקדונות", f"{w['deposits_principal_agorot'] / 100:,.2f} ₪"),
                 ("עמלות שנצברו החודש", w["fees_accrued_this_month"])]
        html = "<div class='balance'>" + "".join(f"<div>{a}<b>{b}</b></div>" for a, b in cards) + f"</div><p>שעון התרחיש: {when(w['as_of'])}</p>"
        moves = [[when(m["at"]), KIND_HE.get(m["kind"], m["kind"]), m["amount"], m["operation_id"]] for m in t["ledger"]] + [[when(h["at"]), "היסטוריה (כבר ביתרה)", h["amount"], f"מ־{h['from']} אל {h['to']}"] for h in t["history_payments"]]
        deps = [[d["id"], d["product_id"], d["principal"], d["interest"], when(d["matures_at"]), {"OPEN": "פתוח", "REDEEMED": "נפדה"}[d["status"]]] for d in w["deposits"]]
        return html, moves, deps

    def pending(self, who):
        """רשימת ההחלטות של הזהות הנוכחית בלבד, כפי שהשרת מחזיר אותה."""
        if who == "DEMO-ADMIN":
            return []
        p, out = self.ui(who, "list_pending"), []
        if not p["ok"]:
            return []
        cid = who.removeprefix("DEMO-")
        for o in p["operations"]:
            mine = o["from_customer"] == cid
            act = {"AWAITING_SENDER": "confirm_transfer", "AWAITING_OWNER": "confirm_withdrawal" if o["type"] == "WITHDRAWAL" else "confirm_funding"}.get(o["status"])
            if o["status"] == "PENDING_RECIPIENT" and not mine:
                act = "decide_incoming_transfer"
            if act:
                out.append((f"{ACTION_HE[act]}: {o['amount']} ({o['operation_id']})", f"{act}|{o['operation_id']}"))
            if mine and o["status"] != "FUNDING_UNKNOWN":
                out.append((f"{ACTION_HE['cancel_operation']}: {o['amount']} ({o['operation_id']})", f"cancel_operation|{o['operation_id']}"))
        for f in p["offers"]:
            act = {"PENDING_REP": "review_offer" if who.startswith("DEMO-R") else None, "PENDING_CUSTOMER": "decide_offer"}.get(f["status"])
            if act:
                out.append((f"{ACTION_HE[act]}: {f['terms']['product_name']}, {f['terms']['principal']} ({f['offer_id']})", f"{act}|{f['offer_id']}"))
        out += [(f"{ACTION_HE['review_risk_case']}: {', '.join(c['reasons'])} ({c['case_id']})", f"review_risk_case|{c['case_id']}") for c in p["risk_cases"]]
        out += [(f"{ACTION_HE['decide_preference']}: {x['statement'][:50]}", f"decide_preference|{x['id']}") for x in p["preferences"]]
        out += [(f"{ACTION_HE['redeem_deposit']}: {d}", f"redeem_deposit|{d}") for d in p["matured_deposits"]]
        return out

    def waiting_text(self, who):
        if who == "DEMO-ADMIN":
            return "מנהל אינו מאשר בשם לקוחות."
        p = self.ui(who, "list_pending")
        ops = p.get("operations", [])
        return "\n".join(f"- {o['operation_id']} · {o['amount']} · {STATUS_HE.get(o['status'], o['status'])} · בתוקף עד {when(o['expires_at'])}" for o in ops) or "אין פעולות ממתינות."

    def show_terms(self, who, item):
        if not item:
            return "בוחרים החלטה מהרשימה.", None, gr.update(interactive=False), gr.update(interactive=False)
        action, target = item.split("|")
        d = self.ui(who, "open_decision", action=action, target_id=target)
        if not d["ok"]:
            return f"**לא ניתן להציג:** {d['error']['message']}", None, gr.update(interactive=False), gr.update(interactive=False)
        t, lines = d["terms"], [f"### {ACTION_HE[action]}", f"מזהה: `{target}` · גרסה {d['version']}"]
        lines += [f"- {he}: **{when(t[k]) if k in TIMES else t[k]}**" for k, he in TERM_HE.items() if t.get(k) not in (None, "", [])]
        if q := t.get("fee_quote"):
            lines += [f"- מתקבל בארנק: **{t['amount']}** (הקרן המלאה)", f"- עמלת קבלה שתיצבר בנפרד: **{q['fee_agorot'] / 100:.2f} ₪** (שיעור {float(q['rate']):.1%}, {q['policy_version']})"]
        if action == "confirm_transfer":
            lines += ["- עמלת שולח: **0 ₪**", "", "אחרי האישור הסכום יישמר, והמקבל יתבקש לאשר."]
        if t.get("sources"):
            lines.append("- מקורות: " + ", ".join(f"{s['doc_id']} ({s['version']})" for s in t["sources"]))
        if t.get("facts"):
            lines += ["", "**עובדות שהשרת קרא:**", *[f"- {k}: {v}" for k, v in t["facts"].items()]]
        if t.get("early_withdrawal") is False:
            lines.append("- אין משיכה מוקדמת")
        return "\n".join(lines), {"action": action, "target": target, "version": d["version"], "token": d["decision_token"]}, gr.update(interactive=True), gr.update(interactive=action in CHOICE)

    def decide(self, who, st, note, decision):
        """הלחיצה נקשרת לתנאים שהוצגו, לגרסה ולזהות. טקסט מהשיחה אינו מגיע לכאן."""
        if not st:
            return "קודם מציגים את התנאים.", None
        a = st["action"]
        args = {ID_ARG.get(a, "operation_id"): int(st["target"]) if a == "decide_preference" else st["target"], "version": st["version"], "decision_token": st["token"]}
        if a in CHOICE:
            args["decision"] = decision
        if a in ("review_offer", "decide_offer"):
            args["reason"] = note or ""
        if a == "review_risk_case":
            args["note"] = note or ""
        r = self.ui(who, a, **args)
        if not r["ok"]:
            return f"**לא בוצע:** {r['error']['message']}", (st if r["error"]["code"] == "MISSING_INFO" else None)
        msg = r.get("message") or STATUS_HE.get(r.get("status"), r.get("status", ""))
        if a == "decide_offer" and r["status"] == "ACCEPTED":
            o = self.ui(who, "open_deposit", offer_id=st["target"])
            msg = f"הפיקדון נפתח ({o['customer_product_id']}). מועד פדיון: {when(o['matures_at'])}" if o["ok"] else f"ההצעה התקבלה, אבל הפיקדון לא נפתח: {o['error']['message']}"
        return f"**נרשם:** {msg}" + (f"\n\nמזהה: `{r.get('operation_id') or st['target']}` · אסמכתה: `{r['reference']}`" if r.get("reference") else ""), None

    # -------------------------------------------------------- שיחה
    def load_chat(self, who):
        if not who.startswith("DEMO-C"):
            return [], None
        c = self.ui(who, "get_conversation")
        return [{"role": m["role"], "content": m["text"]} for m in c.get("messages", [])], c.get("conversation_id") or f"CONV-{uuid.uuid4().hex[:8]}"

    def chat(self, who, mode, conv, text, view):
        if not text.strip():
            yield view, "", ""
            return
        if not who.startswith("DEMO-C"):
            yield [*view, {"role": "assistant", "content": "השיחה מיועדת ללקוחות. בוחרים לקוח למעלה."}], text, ""
            return
        hist = self.ui(who, "get_conversation", conversation_id=conv).get("messages", [])
        view = [*view, {"role": "user", "content": text}]
        yield [*view, {"role": "assistant", "content": "בבדיקה מול הכלים…"}], "", ""
        r = WalletAgents(self.model, self.hub, mode).ask(who, text, hist)
        cor = r["handoff"]["correlation_id"]
        for role, body in (("user", text), ("assistant", r["answer"])):
            self.ui(who, "append_message", conversation_id=conv, role=role, text=body, correlation_id=cor)
        steps = [f"{e['agent']} ← {e['to']}" if e["event"] == "handoff" else f"{e['agent']}: {e['tool']} · {'תקין' if e['ok'] else e['code']}" for e in r["events"] if e["event"] in ("handoff", "tool_call")]
        m = r["metrics"]
        yield [*view, {"role": "assistant", "content": r["answer"]}], "", f"`{cor}` · {m['model_calls']} קריאות מודל · {m['tool_calls']} קריאות כלי · {m['seconds']} שניות\n\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))

    # -------------------------------------------------------- נציג ומנהל
    def queue(self, who):
        if not who.startswith("DEMO-R"):
            return [], [], gr.update(choices=[])
        q = self.ui(who, "get_workqueue")
        return ([[c["case_id"], c["customer_id"], c["reason"], c["status"], c["summary"], c["next_action"], when(c["due_at"])] for c in q["cases"]],
                [[c["customer_id"], c["name"], c["account_status"], "כן" if c["marketing_consent"] else "לא"] for c in q["customers"]],
                gr.update(choices=[c["case_id"] for c in q["cases"] if c["status"] != "CLOSED"]))

    def update_case(self, who, case, status, note, nxt):
        r = self.ui(who, "update_case", case_id=case or "", status=status, note=note, next_action=nxt)
        return ("הפנייה עודכנה." if r["ok"] else r["error"]["message"]), *self.queue(who)

    def report(self, who, kind):
        r = self.hub.call(who, "AGENT", "get_report", {"report_type": kind}) if who == "DEMO-ADMIN" else {"ok": False, "error": {"message": "הדוחות זמינים למנהל ההדגמה בלבד"}}
        if not r["ok"]:
            return r["error"]["message"], gr.update(value=None)
        rows = r["rows"]
        extra = " · ".join(f"{k}: {v}" for k, v in r.items() if k not in ("ok", "report", "rows"))
        return extra or "הנתונים נקראו מהמסד.", gr.update(value={"headers": list(rows[0]) if rows else ["אין נתונים"], "data": [list(x.values()) for x in rows]})

    def admin(self, who, tool, **args):
        if who != "DEMO-ADMIN":
            return "הפעולה זמינה למנהל ההדגמה בלבד."
        r = self.ui(who, tool, **args)
        return json.dumps({k: v for k, v in r.items() if k != "ok"}, ensure_ascii=False) if r["ok"] else r["error"]["message"]


def build(app: App) -> gr.Blocks:
    with gr.Blocks(title="ארנק חכם") as demo:
        gr.Markdown("# ארנק חכם\nכל הכספים, הלקוחות והריביות מדומים.")
        if app.model_name.startswith("demo"):
            gr.Markdown("**מצב הדגמה ללא מודל שפה.** כדי להפעיל סוכנים אמיתיים ממלאים את `.env`.", elem_classes="note")
        with gr.Row():
            who = gr.Dropdown(app.people, value="DEMO-C001", label="מי משתמש עכשיו (זהות בדיקה)", interactive=True, scale=3)
            mode = gr.Radio([("צוות סוכנים", "multi"), ("סוכן יחיד", "single")], value="multi", label="מצב", scale=2)
            refresh = gr.Button("רענון", scale=1)
        gr.Markdown(f"מודל: `{app.model_name}`")
        conv, chosen = gr.State(), gr.State()
        with gr.Tab("שיחה"):
            with gr.Row():
                with gr.Column(scale=3):
                    chatbot = gr.Chatbot(rtl=True, height=430, label="שיחה", buttons=["copy"])
                    text = gr.Textbox(label="מה תרצו לעשות?", placeholder="להעביר 200 ₪ ל־C002")
                    with gr.Row():
                        send, new = gr.Button("שליחה", variant="primary"), gr.Button("שיחה חדשה")
                    gr.Examples(["כמה כסף זמין לי?", "להעביר 200 ₪ ל־C002", "יש לי כסף פנוי. תכין הצעה ל־DP030 על 1000 ₪", "אני רוצה נציג"], text, label="דוגמאות")
                with gr.Column(scale=2):
                    gr.Markdown("### מה הסוכנים עשו")
                    steps = gr.Markdown("כאן יופיעו הסוכנים והכלים שהופעלו.")
        with gr.Tab("הארנק"):
            balance = gr.HTML()
            deposits = gr.Dataframe(headers=["מזהה", "מוצר", "קרן", "ריבית", "מועד פדיון", "מצב"], label="פיקדונות", interactive=False)
            moves = gr.Dataframe(headers=["מועד", "סוג", "סכום", "פרטים"], label="תנועות והיסטוריה", interactive=False)
        with gr.Tab("החלטות"):
            waiting = gr.Markdown()
            item = gr.Dropdown([], label="ממתין להחלטה שלך", interactive=True)
            show = gr.Button("הצגת התנאים")
            terms = gr.Markdown("בוחרים החלטה ומציגים את התנאים המדויקים.", elem_classes="note")
            note = gr.Textbox(label="נימוק או סיבה (חובה לבודק סיכון)")
            with gr.Row():
                yes, no = gr.Button("אישור", variant="primary", interactive=False), gr.Button("דחייה", variant="stop", interactive=False)
            result = gr.Markdown()
        with gr.Tab("נציג שירות"):
            cases = gr.Dataframe(headers=["פנייה", "לקוח", "סיבה", "מצב", "סיכום", "משימה הבאה", "עד"], label="פניות באחריותי", interactive=False, wrap=True)
            customers = gr.Dataframe(headers=["לקוח", "שם", "חשבון", "הסכמה לשיווק"], label="הלקוחות שלי", interactive=False)
            with gr.Row():
                case, status = gr.Dropdown([], label="פנייה לעדכון"), gr.Dropdown([("בטיפול", "IN_PROGRESS"), ("סגורה", "CLOSED"), ("פתוחה", "OPEN")], value="IN_PROGRESS", label="מצב")
                case_note, nxt = gr.Textbox(label="מה בוצע והוחלט"), gr.Textbox(label="משימה הבאה")
            save, case_msg = gr.Button("שמירת העדכון"), gr.Markdown()
        with gr.Tab("מנהל"):
            kind = gr.Radio([("העברות", "transfers"), ("הצעות ופיקדונות", "offers"), ("איכות שירות וסוכנים", "quality"), ("עמלות חודשיות", "monthly_fees")], value="transfers", label="דוח")
            load, rep_note, rep_table = gr.Button("הצגת הדוח", variant="primary"), gr.Markdown(), gr.Dataframe(interactive=False)
            gr.Markdown("### תנאי הדגמה")
            with gr.Row():
                hours, adv = gr.Number(24, label="קידום השעון בשעות", precision=0), gr.Button("קידום השעון")
                card, card_b = gr.Dropdown([("הצלחה", "SUCCESS"), ("כשל", "FAIL"), ("לא ידוע", "UNKNOWN")], value="SUCCESS", label="תוצאת כרטיס"), gr.Button("קביעה")
            with gr.Row():
                fx = gr.Dropdown([("מכשיר חדש (0/1)", "new_device"), ("מצב חשבון", "account_status"), ("בירור חיוב אסמכתה:SUCCESS", "resolve_charge"), ("פדיון אוטומטי (0/1)", "auto_redeem")], value="new_device", label="תנאי")
                fx_c, fx_v, fx_b = gr.Textbox(label="לקוח", placeholder="C004"), gr.Textbox(label="ערך", placeholder="1"), gr.Button("הפעלה")
            adm = gr.Markdown()

        def all_views(w):
            html, m, d = app.wallet(w)
            a, b, c = app.queue(w)
            return html, m, d, app.waiting_text(w), gr.update(choices=app.pending(w), value=None), a, b, c
        views = [balance, moves, deposits, waiting, item, cases, customers, case]

        def switch(w):
            """החלפת זהות מנקה את מסך ההחלטה ואת השיחה של המשתמש הקודם."""
            h, c = app.load_chat(w)
            return h, c, "", None, "בוחרים החלטה ומציגים את התנאים המדויקים.", "", gr.update(interactive=False), gr.update(interactive=False)
        cleared = [chatbot, conv, steps, chosen, terms, result, yes, no]
        for ev in (demo.load, who.change):
            ev(switch, who, cleared).then(all_views, who, views)
        refresh.click(all_views, who, views)
        for ev in (send.click, text.submit):
            ev(app.chat, [who, mode, conv, text, chatbot], [chatbot, text, steps]).then(all_views, who, views)
        new.click(lambda: ([], f"CONV-{uuid.uuid4().hex[:8]}", ""), None, [chatbot, conv, steps])
        show.click(app.show_terms, [who, item], [terms, chosen, yes, no])
        for b, d in ((yes, "APPROVE"), (no, "REJECT")):
            b.click(lambda w, s, n, d=d: app.decide(w, s, n, d), [who, chosen, note], [result, chosen]).then(all_views, who, views)
        save.click(app.update_case, [who, case, status, case_note, nxt], [case_msg, cases, customers, case])
        load.click(app.report, [who, kind], [rep_note, rep_table])
        adv.click(lambda w, h: app.admin(w, "advance_clock", hours=int(h)), [who, hours], adm)
        card_b.click(lambda w, v: app.admin(w, "set_fixture", name="card_mode", value=v), [who, card], adm)
        fx_b.click(lambda w, n, c, v: app.admin(w, "set_fixture", name=n, value=v, customer_id=c or None), [who, fx, fx_c, fx_v], adm)
    return demo


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--port", type=int, default=7860)
    a = ap.parse_args()
    application = App(a.reset)
    print("מסד:", application.seeded, "| מודל:", application.model_name)
    build(application).launch(server_name="127.0.0.1", server_port=a.port, css=CSS, theme=gr.themes.Soft(primary_hue="blue"), footer_links=[])
