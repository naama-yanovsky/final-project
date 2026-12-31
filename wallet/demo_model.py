"""מצב הדגמה ללא מפתח: כללים לפי מילות מפתח במקום מודל שפה.

משמש לבדיקת החיווט, המסכים והשרת. אינו ממלא את דרישת הפרויקט להרצת סוכנים אמיתית,
ואין להציג את תוצאותיו כהשוואה בין סוכנים.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def parse_request(t: str) -> dict:
    amount = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)\s*(?:₪|ש\"ח|ש״ח|שקל)", t)
    who = re.search(r"\b(C\d{3})\b", t, re.I) or re.search(r"לקוח(?: בדיקה)? (\d{1,2})", t)
    has = lambda *w: any(x in t for x in w)
    intent = ("transfer" if has("להעביר", "תעביר", "העברה ל", "לשלוח") else "withdraw" if has("למשוך", "משיכה") and not has("פיקדון") else
              "topup" if has("לטעון", "טעינה", "להטעין") else "preference" if has("אצטרך את הכסף", "אני זקוק", "אני צריכה את הכסף", "אני צריך את הכסף") else
              "deposit" if has("פיקדון", "פנוי", "להפקיד", "לחסוך") else "service" if has("נציג", "תלונה", "פנייה", "עזרה", "בירור") else
              "wallet" if has("יתרה", "ארנק", "היסטוריה", "פעולות", "כמה כסף") else "pending" if has("ממתין", "מצב", "סטטוס") else "other")
    prod = re.search(r"DP0(?:07|30|90)", t) or re.search(r"\b(7|30|90) ימ", t)
    return {"intent": intent, "amount": round(float(amount.group(1).replace(",", "")) * 100) if amount else None,
            "to": (who.group(1).upper() if who.group(1).upper().startswith("C") else f"C{int(who.group(1)):03d}") if who else None,
            "product": None if not prod else prod.group(0) if prod.group(0).startswith("DP") else f"DP{int(prod.group(1)):03d}", "offer": has("הצעה", "תכין", "הכן")}


PLAN = {"transfer": ["wallet", "service"], "withdraw": ["wallet", "service"], "topup": ["wallet"], "deposit": ["wallet", "products"], "service": ["service"],
        "wallet": ["wallet"], "pending": ["wallet"], "preference": ["products"], "other": []}


class DemoModel(BaseChatModel):
    tools: list[str] = []

    @property
    def _llm_type(self):
        return "demo-rules"

    def bind_tools(self, tools, **kw):
        return type(self)(tools=[t["function"]["name"] for t in tools])

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        out: Any = self._decide(messages)
        if isinstance(out, str):
            m = AIMessage(content=out)
        else:
            m = AIMessage(content="", tool_calls=[{"name": out[0], "args": out[1], "id": f"demo_{len(messages)}_{out[0]}"}])
        return ChatResult(generations=[ChatGeneration(message=m)])

    def _decide(self, messages):
        humans = [m.content for m in messages if isinstance(m, HumanMessage)]
        if "delegate" in self.tools:
            notes = humans.pop()[len("[runtime] Specialist results so far:\n"):].split("\nHandoff: ")[0].split("\n---\n") if humans[-1].startswith("[runtime]") else []
            q = parse_request(humans[-1])
            plan = PLAN[q["intent"]]
            op = re.search(r"OP-[0-9A-F]+", " ".join(notes))
            if len(notes) < len(plan) and not (notes and plan[len(notes)] == "service" and not op):
                return "delegate", {"specialist": plan[len(notes)], "intent": q["intent"], "task": humans[-1] + (f" {op.group(0)}" if op else "")}
            return "finish", {"answer": "\n".join(n.split(": ", 1)[1] for n in notes) or "אפשר לעזור ביתרה, העברה, משיכה, טעינה, פיקדון או פנייה לנציג. מה לבדוק?"}
        text = humans[-1]
        user = re.search(r"Customer message: (.*?)\nTask:", text, re.S)
        q = parse_request(user.group(1) if user else text)
        done, ids = {}, {}
        for m in messages:
            for c in getattr(m, "tool_calls", []) or []:
                ids[c["id"]] = c["name"]
            if isinstance(m, ToolMessage):
                try:
                    done[ids[m.tool_call_id]] = json.loads(m.content)
                except ValueError:
                    done[ids[m.tool_call_id]] = {"ok": True}
        op = (done.get("prepare_transfer") or done.get("prepare_withdrawal") or {}).get("operation_id") or (re.search(r"OP-[0-9A-F]+", text) or [None])[0]
        for name, args in self._steps(q, done, op):
            if name in self.tools and name not in done:
                if any(not done[n]["ok"] for n in done if n != "find_recipient"):
                    break
                return name, args
        return self._say(q, done)

    def _steps(self, q, done, op):
        i, a = q["intent"], q["amount"]
        if i == "transfer" and a and q["to"]:
            yield "get_funding_sources", {"required_agorot": a}
            if done.get("get_funding_sources", {}).get("shortfall_agorot", 1) == 0:
                yield "prepare_transfer", {"recipient_customer_id": q["to"], "amount_agorot": a}
        if i == "withdraw" and a:
            yield "prepare_withdrawal", {"amount_agorot": a}
        if i in ("transfer", "withdraw") and op:
            yield "assess_risk", {"operation_id": op}
        if i == "topup" and a:
            yield "fund_wallet", {"amount_agorot": a}
        if i in ("wallet", "deposit"):
            yield "get_wallet", {}
        if i == "wallet":
            yield "get_transactions", {"limit": 5}
        if i == "pending":
            yield "list_pending", {}
        if i == "deposit":
            yield "get_customer_context", {}
            ctx = done.get("get_customer_context", {})
            pref = ctx.get("preference") or {}
            if ctx.get("preference_known") and pref.get("allow_lock"):
                p = q["product"] or ("DP090" if pref["max_lock_days"] >= 90 else "DP030" if pref["max_lock_days"] >= 30 else "DP007")
                yield "search_products", {"query": "תנאי הפיקדון, ריבית, משך ומשיכה מוקדמת", "product_id": p}
                yield "calculate_deposit", {"product_id": p, "principal_agorot": a or 100000}
                if q["offer"] and done.get("calculate_deposit", {}).get("eligible"):
                    yield "prepare_offer", {"product_id": p, "principal_agorot": a or 100000}
        if i == "service":
            yield "get_customer_context", {}
            yield "create_service_case", {"reason": "CUSTOMER_REQUEST", "summary": "בקשת הלקוח: פנייה לנציג דרך השיחה. לא בוצעה פעולה כספית.", "next_action": "לברר את הבקשה מול הלקוח"}

    def _say(self, q, done):
        for r in done.values():
            if not r["ok"]:
                return f"הפעולה לא התקדמה: {r['error']['message']}."
        if q["intent"] == "transfer" and not (q["amount"] and q["to"]):
            return "כדי להכין העברה חסרים סכום או מקבל. למי ובאיזה סכום?"
        if q["intent"] in ("withdraw", "topup") and not q["amount"]:
            return "איזה סכום?"
        out = []
        if (f := done.get("get_funding_sources")) and f.get("shortfall_agorot"):
            out.append(f"היתרה הזמינה היא {f['available']} וחסרים {f['shortfall']}. אפשר לטעון מכרטיס מדומה עד {f['card_credit_free']}, או לפדות פיקדון שהבשיל. איזה מקור לבחור?")
        for n in ("prepare_transfer", "prepare_withdrawal", "fund_wallet"):
            if r := done.get(n):
                out.append(f"הוכנה בקשה {r['operation_id']} על {r['amount']}. היא עוד לא יצאה לפועל, ויש לאשר אותה במסך הפעולות.")
        if r := done.get("assess_risk"):
            out.append({"ALLOW": "בדיקת הסיכון מאפשרת להמשיך לאישורים.", "REVIEW": "כלל הסיכון ידרוש החלטת בודק לפני הביצוע.", "BLOCK": "כלל הסיכון חוסם את הפעולה."}[r["decision"]] + f" (כלל {r['matched_rule_id']})")
        if (r := done.get("get_wallet")) and q["intent"] in ("wallet", "deposit"):
            out.append(f"היתרה הרשומה {r['booked']}, שמור {r['held']}, זמין {r['available']}.")
        if r := done.get("get_transactions"):
            out.append(f"בהיסטוריה הקפואה יש {r['history_service_uses']['count']} שימושי שירות; היא כבר כלולה ביתרה.")
        if r := done.get("list_pending"):
            out.append(f"ממתינות {len(r['operations'])} פעולות ו־{len(r['offers'])} הצעות.")
        if r := done.get("calculate_deposit"):
            out.append(f"{r['product_name']}: קרן {r['principal']}, ריבית מדומה {r['interest']}, ונשאר זמין {r['available_after']}. אין משיכה מוקדמת." if r["eligible"] else "לא נמצאה התאמה: " + "; ".join(r["missing"] + r["reasons"]) + ".")
        elif q["intent"] == "deposit" and (c := done.get("get_customer_context")):
            out.append("לא אציע פיקדון: מסרת שאינך מעוניין לנעול כסף. השתנה משהו?" if c["preference_known"] else "לפני הצעה צריך לדעת: כמה כסף להשאיר זמין, ולכמה ימים אפשר לנעול?")
        if r := done.get("prepare_offer"):
            out.append(f"הצעה {r['offer_id']} ממתינה לנציג.")
        if r := done.get("create_service_case"):
            out.append(f"נרשמה פנייה {r['case_id']} אצל הנציג {r['owner_id']}.")
        if q["intent"] == "preference":
            out.append("כדי לעדכן העדפה: כמה כסף להשאיר זמין, ועד איזה תאריך?")
        return " ".join(out) or "לא נמצא מידע מתאים."
