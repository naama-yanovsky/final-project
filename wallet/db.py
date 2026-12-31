"""מסד SQLite: סכימה, טעינה חד-פעמית, עסקאות קצרות."""
from __future__ import annotations

import csv
import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
KNOWLEDGE = ROOT / "rag_products"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customers(customer_id TEXT PRIMARY KEY, name TEXT, rep_id TEXT, reviewer_id TEXT,
  account_status TEXT, marketing_consent INTEGER, contacts_count INTEGER, contacts_status TEXT,
  open_case_id TEXT, case_blocks_offer INTEGER, new_device INTEGER NOT NULL DEFAULT 0, device_source TEXT);
CREATE TABLE IF NOT EXISTS identities(identity_id TEXT PRIMARY KEY, name TEXT, roles TEXT, customer_id TEXT, rep_id TEXT);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, identity_id TEXT, channel TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS wallets(customer_id TEXT PRIMARY KEY, booked INTEGER NOT NULL CHECK(booked>=0));
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, txn_id TEXT, account TEXT, amount INTEGER, op_id TEXT, kind TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS history(kind TEXT, id TEXT, customer_id TEXT, other_id TEXT, amount INTEGER, at TEXT, detail TEXT,
  PRIMARY KEY(kind,id));
CREATE TABLE IF NOT EXISTS operations(op_id TEXT PRIMARY KEY, type TEXT, status TEXT, version INTEGER, quote_version INTEGER DEFAULT 1,
  customer_id TEXT, other_id TEXT, amount INTEGER, idem_key TEXT, payload_hash TEXT, correlation_id TEXT,
  created_at TEXT, expires_at TEXT, posted_at TEXT, reference TEXT, detail TEXT DEFAULT '{}', UNIQUE(customer_id,idem_key));
CREATE TABLE IF NOT EXISTS holds(op_id TEXT PRIMARY KEY, customer_id TEXT, amount INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, target TEXT, version INTEGER, role TEXT, identity_id TEXT,
  decision TEXT, terms TEXT, at TEXT, valid_until TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS decision_tokens(token_hash TEXT PRIMARY KEY, identity_id TEXT, action TEXT, target TEXT,
  version INTEGER, terms TEXT, expires_at TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS risk_cases(case_id TEXT PRIMARY KEY, op_id TEXT, version INTEGER, reviewer_id TEXT, status TEXT,
  ruleset TEXT, rule_id TEXT, reasons TEXT, facts TEXT, fingerprint TEXT, note TEXT, created_at TEXT, decided_at TEXT, valid_until TEXT);
CREATE TABLE IF NOT EXISTS fee_accruals(op_id TEXT PRIMARY KEY, customer_id TEXT, month TEXT, taxable INTEGER, rate TEXT,
  policy_version TEXT, fee INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS cards(card_id TEXT PRIMARY KEY, customer_id TEXT, status TEXT, credit_limit INTEGER, used INTEGER, held INTEGER);
CREATE TABLE IF NOT EXISTS card_charges(reference TEXT PRIMARY KEY, op_id TEXT, amount INTEGER, outcome TEXT, attempts INTEGER);
CREATE TABLE IF NOT EXISTS products(product_id TEXT PRIMARY KEY, name TEXT, version TEXT, term_days INTEGER, rate_bps INTEGER,
  min_principal INTEGER, max_principal INTEGER, valid_from TEXT, valid_to TEXT, active INTEGER);
CREATE TABLE IF NOT EXISTS offers(offer_id TEXT PRIMARY KEY, customer_id TEXT, product_id TEXT, version INTEGER, status TEXT, origin TEXT,
  terms TEXT, created_at TEXT, expires_at TEXT, reason TEXT, correlation_id TEXT, idem_key TEXT, UNIQUE(customer_id,idem_key));
CREATE TABLE IF NOT EXISTS customer_products(id TEXT PRIMARY KEY, customer_id TEXT, product_id TEXT, product_version TEXT,
  principal INTEGER, rate_bps INTEGER, interest INTEGER, opened_at TEXT, matures_at TEXT, status TEXT, offer_id TEXT UNIQUE,
  offer_version INTEGER, rep_approval_id INTEGER, customer_approval_id INTEGER, open_op TEXT, redeem_op TEXT);
CREATE TABLE IF NOT EXISTS preferences(id INTEGER PRIMARY KEY, customer_id TEXT, status TEXT, min_liquid INTEGER, allow_lock INTEGER,
  max_lock_days INTEGER, obligation INTEGER, obligation_due TEXT, source TEXT, statement TEXT, recorded_at TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, conversation_id TEXT, customer_id TEXT, role TEXT, text TEXT, correlation_id TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS interactions(id INTEGER PRIMARY KEY, customer_id TEXT, kind TEXT, text TEXT, source TEXT, verified INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS cases(case_id TEXT PRIMARY KEY, customer_id TEXT, owner_id TEXT, reason TEXT, priority TEXT, status TEXT,
  summary TEXT, related TEXT, next_action TEXT, due_at TEXT, note TEXT, created_at TEXT, closed_at TEXT, idem_key TEXT, UNIQUE(customer_id,idem_key));
CREATE TABLE IF NOT EXISTS follow_ups(id INTEGER PRIMARY KEY, case_id TEXT, customer_id TEXT, owner_id TEXT, task TEXT, due_at TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS chunks(chunk_id TEXT PRIMARY KEY, doc_id TEXT, product_id TEXT, version TEXT, status TEXT, valid_from TEXT,
  valid_to TEXT, title TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS vectors(chunk_id TEXT, model TEXT, vector BLOB, PRIMARY KEY(chunk_id,model));
CREATE TABLE IF NOT EXISTS tool_calls(id INTEGER PRIMARY KEY, at TEXT, identity_id TEXT, channel TEXT, tool TEXT, target TEXT,
  ok INTEGER, code TEXT, ms INTEGER, correlation_id TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at TEXT, identity_id TEXT, action TEXT, target TEXT, detail TEXT);
"""


def connect(path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=20, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def transaction(con):
    """BEGIN IMMEDIATE: נועל לכתיבה מראש, ולכן הבדיקה והכתיבה רואות אותו מצב."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def rows(name):
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(v):
    return None if v in ("", None) else int(v)


def flag(v):
    return None if v in ("", None) else int(v == "true")


def seed_fingerprint() -> str:
    h = hashlib.sha256()
    for f in sorted([*DATA.glob("*.csv"), DATA / "demo_identities.json", DATA / "lab_policy.json"]):
        h.update(f.name.encode() + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def seed(path) -> str:
    """טעינה חד-פעמית. אותה גרסה: אין שינוי. גרסה אחרת על אותו מסד: עצירה."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    policy = json.loads((DATA / "lab_policy.json").read_text(encoding="utf-8"))
    sid, fp = policy["import"]["seed_snapshot_id"], seed_fingerprint()
    try:
        with transaction(con):
            old = con.execute("SELECT value FROM meta WHERE key='seed'").fetchone()
            if old:
                if old["value"] != f"{sid}|{fp}":
                    raise RuntimeError("קובצי הנתונים השונו מאז הטעינה. יש לאפס את המסד או לברר את הגרסה")
                return "NO_CHANGE"
            start = policy["runtime_start"]
            con.executemany("INSERT INTO meta VALUES(?,?)", [("seed", f"{sid}|{fp}"), ("clock", start), ("card_mode", "SUCCESS")])
            for r in rows("customers.csv"):
                con.execute("INSERT INTO customers VALUES(?,?,?,?,?,?,?,?,?,?,0,'TRUSTED_LOCAL_SYNTHETIC_SESSION')", (
                    r["customer_id"], r["customer_name"], r["assigned_representative_id"], r["risk_reviewer_id"], r["account_status"],
                    flag(r["marketing_consent"]), num(r["phone_contacts_count"]), r["phone_contacts_status"],
                    r["open_service_case_id"] or None, flag(r["service_case_blocks_proactive_offer"])))
                if r["open_service_case_id"]:
                    con.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                        r["open_service_case_id"], r["customer_id"], r["assigned_representative_id"], "SERVICE_CHARGE_QUERY", "NORMAL",
                        "OPEN", r["open_service_case_summary_he"], None, "בירור מול הלקוח", None, None, start, None, "SEED"))
            for i in json.loads((DATA / "demo_identities.json").read_text(encoding="utf-8"))["identities"]:
                con.execute("INSERT INTO identities VALUES(?,?,?,?,?)", (i["identity_id"], i["display_name"], ",".join(i["roles"]),
                                                                         i["customer_id"], i["representative_id"]))
                if i.get("device_context", {}).get("new_device"):
                    con.execute("UPDATE customers SET new_device=1 WHERE customer_id=?", (i["customer_id"],))
            for r in rows("wallet_snapshot.csv"):
                amount = int(r["booked_balance_agorot"])
                con.execute("INSERT INTO wallets VALUES(?,?)", (r["customer_id"], amount))
                for account, value in ((r["customer_id"], amount), ("SYS-SEED-OPENING", -amount)):
                    con.execute("INSERT INTO ledger(txn_id,account,amount,op_id,kind,at) VALUES(?,?,?,?,?,?)",
                                (r["snapshot_id"], account, value, r["snapshot_id"], "OPENING", start))
            # היסטוריה לקריאה בלבד: אין כאן שום כתיבה ל-ledger או ליתרות
            con.executemany("INSERT INTO history VALUES('PAYMENT',?,?,?,?,?,?)", [
                (r["transaction_id"], r["sender_customer_id"], r["receiver_customer_id"], int(r["amount_agorot"]), r["posted_at"],
                 "LEGACY_HISTORY") for r in rows("payment_history.csv")])
            con.executemany("INSERT INTO history VALUES('SERVICE',?,?,NULL,?,?,?)", [
                (r["service_usage_id"], r["customer_id"], int(r["charged_amount_agorot"]), r["used_at"], r["product_id"])
                for r in rows("service_usage_history.csv")])
            con.executemany("INSERT INTO cards VALUES(?,?,?,?,?,?)", [
                (r["card_id"], r["customer_id"], r["status"], int(r["credit_limit_agorot"]), int(r["used_credit_agorot"]),
                 int(r["held_credit_agorot"])) for r in rows("synthetic_cards.csv")])
            con.executemany("INSERT INTO products VALUES(?,?,?,?,?,?,?,?,?,?)", [
                (r["deposit_product_id"], r["product_name"], r["product_version"], int(r["term_days"]), int(r["annual_rate_bps"]),
                 int(r["min_principal_agorot"]), int(r["max_principal_agorot"]), r["valid_from"], r["valid_to"], flag(r["active"]))
                for r in rows("deposit_products.csv")])
            con.executemany("""INSERT INTO preferences(customer_id,status,min_liquid,allow_lock,max_lock_days,obligation,obligation_due,
                source,statement,recorded_at) VALUES(?,'CONFIRMED',?,?,?,?,?,?,?,?)""", [
                (r["customer_id"], num(r["minimum_liquid_balance_agorot"]), flag(r["allow_locked_deposit"]), num(r["max_lock_days"]),
                 num(r["known_upcoming_obligation_agorot"]), r["known_obligation_due_at"] or None, r["source"], r["statement_he"],
                 r["recorded_at"]) for r in rows("liquidity_preferences.csv")])
            from .rag import chunk_documents
            con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?)", chunk_documents(KNOWLEDGE))
        return "SEEDED"
    finally:
        con.close()


def create_session(path, identity_id: str, channel: str) -> str:
    """נקרא רק מהקוד המקומי שמפעיל את השרת. המודל אינו רואה את האסימון ואינו בוחר זהות."""
    assert channel in ("AGENT", "HUMAN_UI")
    token = secrets.token_urlsafe(24)
    con = connect(path)
    try:
        if not con.execute("SELECT 1 FROM identities WHERE identity_id=?", (identity_id,)).fetchone():
            raise ValueError("זהות לא מוכרת")
        con.execute("INSERT INTO sessions VALUES(?,?,?,datetime('now'))", (hashlib.sha256(token.encode()).hexdigest(), identity_id, channel))
    finally:
        con.close()
    return token
