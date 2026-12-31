"""בדיקות חינם לפני שמוציאים כסף ולפני שמגישים.

    python check.py env       # המפתח, המודל והייצוגים זמינים. לא שולח שאלה למודל ולא מדפיס את המפתח
    python check.py submit    # מה עוד חסר להגשה
"""
import json
import os
import re
import subprocess
import sys

from dotenv import load_dotenv

from wallet.db import ROOT
from wallet.version import code_version

OK = []


def line(good, text, fix=""):
    OK.append(bool(good))
    print("תקין" if good else "חסר ", "|", text, "" if good else f"<- {fix}")


def env():
    load_dotenv(ROOT / ".env")
    line((ROOT / ".env").is_file(), "קובץ .env קיים", "מעתיקים את .env.example לשם .env")
    name, key = os.environ.get("MODEL_NAME", "").strip(), os.environ.get("OPENAI_API_KEY", "").strip()
    line(name, f"שם המודל: {name or '-'}", "ממלאים MODEL_NAME")
    if os.environ.get("MODEL_PROVIDER", "openai") != "openai":
        print("הבדיקה המקוונת תומכת ב־OpenAI בלבד. לספק אחר מתחילים בשיחה אחת ביישום")
        return
    line(key, "המפתח מולא (לא מוצג)", "ממלאים OPENAI_API_KEY בקובץ .env בלבד")
    if not (name and key):
        return
    from openai import AuthenticationError, NotFoundError, OpenAI, OpenAIError
    client = OpenAI(timeout=20, max_retries=1)
    for model in (name, "text-embedding-3-small"):
        try:
            client.models.retrieve(model)             # קריאת מידע בלבד, בלי טוקנים
            line(True, f"{model} זמין בחשבון")
        except AuthenticationError:
            line(False, f"{model}", "המפתח לא התקבל. יוצרים מפתח חדש ומדביקים שוב")
        except NotFoundError:
            line(False, f"{model}", "המודל לא זמין בחשבון הזה. בודקים את השם")
        except OpenAIError as e:
            line(False, f"{model}", f"אין תשובה מהשירות ({type(e).__name__})")
    print("הבדיקה אינה מראה יתרה. את היתרה רואים בעמוד Billing של OpenAI")


def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def submit():
    f = ROOT / "eval" / "results" / "results.json"
    if f.is_file():
        d = json.loads(f.read_text(encoding="utf-8"))
        line(d["is_language_model"] and not d["partial"], f"הרצה מלאה עם מודל אמיתי: {d['model']}, {len(d['rows'])} הרצות", "מריצים python -m eval.run_eval")
        line(d["code_version"] == code_version(), "התוצאות נוצרו מהקוד הנוכחי", "הקוד השתנה אחרי ההרצה. מחזירים אותו, או מריצים שוב")
        text = (f.parent / "REPORT.md").read_text(encoding="utf-8")
        line("כאן כותבים" not in text, "הניתוח שלך כתוב ב־REPORT.md", "ממלאים את „ניתוח שלי” בסוף הדוח")
    else:
        line(False, "תוצאות הערכה", "מריצים python -m eval.run_eval")
    line(re.search(r"\]\(https?://(?!127)", (ROOT / "README.md").read_text(encoding="utf-8").partition("## הדגמה")[2][:400]), "קישור לסרטון ב־README", "מוסיפים תחת הכותרת „הדגמה”")
    tracked = git("ls-files", "-co", "--exclude-standard")
    if tracked.returncode:
        line(False, "מאגר גיט", "מריצים git init")
        return
    names = tracked.stdout.splitlines()
    bad = [n for n in names if n.split("/")[-1] == ".env" or n.endswith(".db") or n.startswith(".venv/")]
    line(not bad, "אין .env, מסד או סביבה בקבצים שיעלו", ", ".join(bad[:3]))
    leaks = [n for n in names if (ROOT / n).is_file() and re.search(rb"sk-[A-Za-z0-9_-]{20,}", (ROOT / n).read_bytes())]
    line(not leaks, "אין מפתח API בקבצים שיעלו", ", ".join(leaks[:3]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in ("env", "submit"):
        raise SystemExit(__doc__)
    {"env": env, "submit": submit}[what]()
    print("\nהכול מוכן." if all(OK) else f"\nנשארו {OK.count(False)} דברים.")
