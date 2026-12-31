"""חישובים וכללים. פונקציות טהורות: אין כאן מודל ואין כתיבה."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from .db import DATA

POLICY = json.loads((DATA / "lab_policy.json").read_text(encoding="utf-8"))
RULES = json.loads((DATA / "risk_rules.json").read_text(encoding="utf-8"))
LIMITS, TTL = POLICY["limits"], timedelta(minutes=POLICY["workflow"]["approval_ttl_minutes"])
IL = ZoneInfo(POLICY["business_timezone"])


def parse(ts: str) -> datetime:
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ils(agorot: int | None) -> str | None:
    if agorot is None:
        return None
    sign, a = ("-" if agorot < 0 else ""), abs(agorot)
    return f"{sign}{a // 100:,}.{a % 100:02d} ₪"


def half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fee_version(now: datetime) -> dict:
    for v in POLICY["fee_versions"]:
        if parse(v["effective_from"]) <= now and (v["effective_to"] is None or now < parse(v["effective_to"])):
            return v
    raise ValueError("אין גרסת עמלה תקפה")


def fee_quote(received_before: int, amount: int, now: datetime) -> dict:
    v = fee_version(now)
    t = v["annual_free_threshold_agorot"]
    taxable = max(0, received_before + amount - t) - max(0, received_before - t)
    fee = half_up(Decimal(taxable) * Decimal(v["recipient_fee_rate"]))
    return {"fee_agorot": fee, "taxable_agorot": taxable, "rate": v["recipient_fee_rate"], "policy_version": v["version"],
            "source_status": v["verification_status"]}


def deposit_interest(principal: int, rate_bps: int, days: int) -> int:
    return half_up(Decimal(principal) * rate_bps * days / (Decimal(10000) * 365))


def period_start(now: datetime, unit: str) -> str:
    d = now.astimezone(IL).replace(hour=0, minute=0, second=0, microsecond=0)
    if unit in ("month", "year"):
        d = d.replace(day=1)
    if unit == "year":
        d = d.replace(month=1)
    return iso(d)


def local_month(now: datetime) -> str:
    return now.astimezone(IL).strftime("%Y-%m")


# ---------------------------------------------------------------- risk
RISK_FIELDS = ("operation_type", "sender_account_status", "recipient_account_status", "amount_agorot", "new_recipient",
               "new_device", "critical_context_complete", "critical_context_fresh", "phone_contacts_count", "phone_contacts_status")


def validate_facts(f: dict) -> None:
    c, st = f["phone_contacts_count"], f["phone_contacts_status"]
    if type(f["amount_agorot"]) is not int or f["amount_agorot"] <= 0:
        raise ValueError("סכום לא תקין לבדיקת סיכון")
    if st == "OBSERVED" and (type(c) is not int or c < 0):
        raise ValueError("ספירת אנשי קשר לא תקינה")
    if st != "OBSERVED" and c is not None:
        raise ValueError("ספירה קיימת אף שהמקור אינו זמין")


def _condition(cond: dict, f: dict) -> bool:
    (key, want), = cond.items()
    if key == "default":
        return True
    for suffix, test in (("_equals", lambda v: v == want), ("_in", lambda v: v in want),
                         ("_gte", lambda v: v is not None and v >= want), ("_lte", lambda v: v is not None and v <= want)):
        if key.endswith(suffix):
            return test(f[key.removesuffix(suffix)])
    raise ValueError(f"תנאי לא מוכר: {key}")


def evaluate_risk(facts: dict) -> dict:
    """הכלל הראשון שמתאים לפי סדר קדימות. קורא את risk_rules.json כמו שהוא."""
    validate_facts(facts)
    for r in sorted(RULES["rules"], key=lambda r: r["priority"]):
        hit = (_condition(r["when"], facts) if "when" in r else
               any(_condition(c, facts) for c in r["when_any"]) if "when_any" in r else
               all(_condition(c, facts) for c in r["when_all"]))
        if hit:
            return {"decision": r["decision"], "ruleset_version": RULES["ruleset_version"], "matched_rule_id": r["rule_id"],
                    "reason_codes": r["reason_codes"], "model_score": None}
    raise ValueError("אין כלל ברירת מחדל")


def fingerprint(facts: dict) -> str:
    return hashlib.sha256(json.dumps({k: facts[k] for k in RISK_FIELDS}, sort_keys=True).encode()).hexdigest()[:20]
