"""חתימת הקוד שמייצר את התוצאות. כך אפשר להוכיח שמה שהוגש הוא מה שרץ."""
import hashlib

from .db import ROOT

FILES = ("wallet/*.py", "eval/run_eval.py", "eval/tasks.json", "data/*", "rag_products/*")


def code_version() -> str:
    h = hashlib.sha256()
    for pattern in FILES:
        for f in sorted(ROOT.glob(pattern)):
            if f.is_file() and not f.name.startswith("."):
                h.update(f.relative_to(ROOT).as_posix().encode() + f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]
