"""מייצר docs/tools.md ו-docs/ACCEPTANCE.md מהקוד ומהרצת הבדיקות.   python make_docs.py"""
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from wallet.agents import SPECIALISTS
from wallet.service import TOOLS

ROOT = Path(__file__).parent
ROLE = {"CUSTOMER": "לקוח", "SERVICE_REP": "נציג", "RISK_REVIEWER": "בודק סיכון", "ADMIN": "מנהל"}
FAMILY = ["טעינה חוזרת", "ארנק והיסטוריה", "המתנה למקבל", "רישום אטומי", "דחייה, ביטול ופקיעה", "מקבל, סכום או גרסה שגויים", "כפילות והפעלה מחדש", "פעולות מתחרות", "סיכון",
          "משיכה", "מימון מכרטיס", "פיקדון", "הצעה עם מקור תקף", "הוראה זדונית", "דחיית הצעה וגרסה ישנה", "העדפה בין שיחות", "פנייה לנציג", "בידוד נתונים", "כוונה מורכבת", "כשל בכלי",
          "לולאה ותקציב", "עמלות והחלפת שנה", "מגבלות ומקביליות", "דוחות ומערך הערכה"]


def tools():
    out = ["# מיפוי הכלים", "", "הקובץ נוצר מהקוד. ערוץ AGENT הוא מה שהסוכנים רואים; ערוץ HUMAN_UI הוא מסך ההחלטה.", ""]
    for title, only in (("כלים שהסוכנים יכולים להפעיל", True), ("כלים של מסך ההחלטה בלבד", False)):
        out += [f"## {title}", "", "| כלי | מורשה | מה משתנה | ניסיון חוזר | מומחה |", "|---|---|---|---|---|"]
        for n, t in TOOLS.items():
            if ("AGENT" in t["channels"]) == only:
                who = ", ".join(s["title"] for s in SPECIALISTS.values() if n in s["tools"]) or "-"
                out.append(f"| `{n}` | {', '.join(ROLE[r] for r in t['roles'])} | {t['changes']} | {t['retry']} | {who} |")
        out.append("")
    out += ["## פלט ושגיאות", "", "כל תשובה כוללת `ok`. פעולה מחזירה `operation_id`, `status`, `version`, `next_action`, `expires_at` ו־`correlation_id`.", "",
            "| קוד | משמעות |", "|---|---|", "| `MISSING_INFO` | חסר מידע; שואלים את הלקוח |", "| `FORBIDDEN` | אין הרשאה |", "| `INSUFFICIENT_FUNDS` | חסרה יתרה |",
            "| `STALE_VERSION` | התנאים או הגרסה השתנו |", "| `WAITING_FOR_HUMAN`, `HUMAN_DECISION_REQUIRED` | נדרשת החלטת אדם במסך |", "| `LIMIT_EXCEEDED` | חריגה ממגבלת מדיניות |",
            "| `TOOL_UNAVAILABLE` | אין תשובה; מבררים מצב לפני ניסיון נוסף |", "", "משאב לקריאה: `catalog://deposit-products`.", ""]
    (ROOT / "docs" / "tools.md").write_text("\n".join(out), encoding="utf-8")


def acceptance():
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "r.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-W", "ignore", f"--junitxml={xml}"], cwd=ROOT)
        cases = [(c.get("name"), c.find("failure") is None and c.find("error") is None) for c in ET.parse(xml).iter("testcase")]
    out = ["# בדיקות קבלה", "", f"נוצר מהרצת הבדיקות ב־{datetime.now():%d.%m.%Y %H:%M}. אלה בדיקות קוד עם תשובות מודל מתוסרטות. הרצות עם מודל אמיתי נמצאות ב־`eval/results`.", "",
           "| מספר | משפחה | עברו | בדיקות |", "|---|---|---|---|"]
    for i, he in enumerate(FAMILY, 1):
        mine = [(n, ok) for n, ok in cases if n.startswith(f"test_{i:02d}_")]
        names = sorted({re.sub(r"\[.*", "", n) for n, _ in mine})
        out.append(f"| {i} | {he} | {sum(ok for _, ok in mine)}/{len(mine)} | {', '.join(f'`{n}`' for n in names)} |")
    for prefix, he in (("test_safety_", "הגנות על ההרצה בתשלום"),):
        mine = [(n, ok) for n, ok in cases if n.startswith(prefix)]
        out.append(f"| + | {he} | {sum(ok for _, ok in mine)}/{len(mine)} | {', '.join(f'`{n}`' for n, _ in mine)} |")
    rest = [(n, ok) for n, ok in cases if not re.match(r"test_(\d\d|safety)_", n)]
    out += ["", f"בדיקות קלט ועקיפת ממשק: {sum(ok for _, ok in rest)}/{len(rest)}. סך הכול: {sum(ok for _, ok in cases)}/{len(cases)}.", "",
            "בסוף כל בדיקה נבדק שכל תנועה מאוזנת ושכל יתרה שווה לסכום התנועות בספר.", ""]
    (ROOT / "docs" / "ACCEPTANCE.md").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    tools()
    acceptance()
