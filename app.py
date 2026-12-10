"""
Night Watch - BYTECITY AI Hackathon, RUET CSE Fest 2K27, Mission 01
One HTTP service: GET /health, POST /decide
Single-process, in-memory per-session state. Deterministic hand-written
rule parser (no LLM API) - see rule_parser section.
Rule evaluation semantics (documented assumption):
 - rules sorted by (priority asc, id asc), enabled only
 - iterate in order, collect every matching rule until a stop rule matches
 - final decision/reason = LAST matching rule (later rules override earlier
   when stop=False); if none match, use ruleset default
 - freeze if final decision is DECLINE and ANY matched DECLINE rule has freeze=True
 - reason_codes = [final reason] (or [default reason] when none match)
"""
import asyncio
import json
import re
import time
from datetime import datetime, date, timezone, timedelta
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()

# ---------------------------------------------------------------- utils
def parse_ts(s):
    """Parse YYYY-MM-DDTHH:MM:SS+06:00 -> aware datetime, or None."""
    if not isinstance(s, str):
        return None
    try:
        # fromisoformat handles +06:00
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            return None
        return dt
    except Exception:
        return None

def parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return date.fromisoformat(s)
    except Exception:
        return None

def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    if cur is None:
        return None, False
    return cur, True

# ---------------------------------------------------------------- features
# History = list of processed event dicts (in seq order, before current event)
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}

def _window_ok(ts, cur_ts, minutes):
    return (cur_ts - timedelta(minutes=minutes)) <= ts <= cur_ts

def _key_missing(cur, key_path):
    v, ok = get_path(cur, key_path)
    return not ok

def _distinct(vals):
    seen = set()
    for v in vals:
        seen.add((type(v).__name__, canon(v) if isinstance(v, (dict, list)) else v))
    return len(seen)

def compute_feature(keyword, cur, history, session, cur_ts):
    """Return value, or None for missing. 0 for empty count/sum/distinct."""
    # helpers to get current key values
    def cur_val(path):
        v, ok = get_path(cur, path)
        return v if ok else None
    def cur_has(path):
        _, ok = get_path(cur, path)
        return ok

    # --- generic count/sum/max helpers ---
    def count_types(types, key_path, minutes, extra=None, include_current=False):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        c = 0
        events = list(history)
        if include_current:
            events = events + [cur]
        for e in events:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None or not _window_ok(ets, cur_ts, minutes):
                continue
            if extra and not extra(e):
                continue
            c += 1
        return c

    def sum_types(types, key_path, minutes, extra=None, include_current=False):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        total = 0
        events = list(history)
        if include_current:
            events = events + [cur]
        for e in events:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None or not _window_ok(ets, cur_ts, minutes):
                continue
            if extra and not extra(e):
                continue
            amt = e.get("amount")
            if is_int(amt):
                total += amt
        return total

    def max_types(types, key_path, minutes, extra=None, include_current=False):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        best = None
        events = list(history)
        if include_current:
            events = events + [cur]
        for e in events:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None or not _window_ok(ets, cur_ts, minutes):
                continue
            if extra and not extra(e):
                continue
            amt = e.get("amount")
            if is_int(amt):
                if best is None or amt > best:
                    best = amt
        return best  # None = missing

    def distinct_types(types, key_path, distinct_path, minutes, include_current=False):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        vals = []
        events = list(history)
        if include_current:
            events = events + [cur]
        for e in events:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None or not _window_ok(ets, cur_ts, minutes):
                continue
            dv, ok2 = get_path(e, distinct_path)
            if ok2:
                vals.append(dv)
        return _distinct(vals)

    def mins_since(types, key_path, extra=None):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        latest = None
        for e in history:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            if extra and not extra(e):
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None:
                continue
            if latest is None or ets > latest:
                latest = ets
        if latest is None:
            return None
        return int((cur_ts - latest).total_seconds() // 60)

    def last_field(types, key_path, field_path):
        if not cur_has(key_path):
            return None
        kv = cur_val(key_path)
        latest = None
        latest_ts = None
        for e in history:
            if e.get("type") not in types:
                continue
            ev, ok = get_path(e, key_path)
            if not ok or ev != kv:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is None:
                continue
            if latest_ts is None or ets > latest_ts:
                latest_ts = ets
                latest = e
        if latest is None:
            return None
        v, ok = get_path(latest, field_path)
        if not ok:
            return None
        return v

    # --- dispatch ---
    # failed_logins_{N}m and failed_25m
    m = re.fullmatch(r"f\.failed_logins_(\d+)m", keyword)
    if m:
        return count_types({"LOGIN"}, "customer.id", int(m.group(1)),
                           extra=lambda e: e.get("success") is False)
    if keyword == "f.failed_25m":
        return count_types({"LOGIN"}, "customer.id", 25,
                           extra=lambda e: e.get("success") is False)
    m = re.fullmatch(r"f\.out_count_(\d+)m", keyword)
    if m:
        return count_types(OUT_TYPES, "account_id", int(m.group(1)))
    if keyword == "f.out_cnt_60m":
        return count_types(OUT_TYPES, "account_id", 60)
    m = re.fullmatch(r"f\.out_sum_(\d+)m", keyword)
    if m:
        return sum_types(OUT_TYPES, "account_id", int(m.group(1)))
    if keyword == "f.out_sum_30m_inc":
        return sum_types(OUT_TYPES, "account_id", 30, include_current=True)

    if keyword == "f.agents_90m":
        return distinct_types({"MFS_CASHOUT"}, "account_id", "agent_id", 90, include_current=True)
    if keyword == "f.bills_20m":
        return count_types({"BILL_PAY"}, "account_id", 20)
    if keyword == "f.card_30m":
        return count_types({"CARD_TXN"}, "card_id", 30)
    if keyword == "f.card_cnt_5m":
        return count_types({"CARD_TXN"}, "card_id", 5)
    if keyword == "f.card_count_10m":
        return count_types({"CARD_TXN"}, "card_id", 10)
    if keyword == "f.card_max_120m":
        return max_types({"CARD_TXN"}, "card_id", 120, include_current=True)
    if keyword == "f.card_max_30m":
        return max_types({"CARD_TXN"}, "card_id", 30)
    if keyword == "f.card_txn_15m":
        return count_types({"CARD_TXN"}, "card_id", 15)
    if keyword == "f.cash_count_60m":
        return count_types({"MFS_CASHOUT"}, "customer.id", 60)
    if keyword == "f.cash_max_45m":
        return max_types({"MFS_CASHOUT"}, "account_id", 45)
    if keyword == "f.cashouts_10m":
        return count_types({"MFS_CASHOUT"}, "account_id", 10)
    if keyword == "f.cp_senders_30m":
        return distinct_types({"TRANSFER"}, "counterparty.account_id", "account_id", 30, include_current=True)
    if keyword == "f.cust_amt_60m":
        return sum_types({"TRANSFER", "LOGIN"}, "customer.id", 60)
    if keyword == "f.dev_big_60m":
        return count_types({"TRANSFER", "MFS_CASHOUT"}, "device_id", 60,
                           extra=lambda e: is_int(e.get("amount")) and e.get("amount") >= 10000)
    if keyword == "f.dev_fail_30m":
        return count_types({"LOGIN"}, "device_id", 30,
                           extra=lambda e: e.get("success") is False)
    if keyword == "f.dev_people_60m":
        return distinct_types({"LOGIN", "TRANSFER"}, "device_id", "customer.id", 60)
    if keyword == "f.devices_60m":
        return distinct_types({"LOGIN"}, "customer.id", "device_id", 60)
    if keyword == "f.last_memo":
        return last_field({"TRANSFER"}, "account_id", "memo")
    if keyword == "f.last_out_memo":
        return last_field({"TRANSFER", "MFS_CASHOUT"}, "account_id", "memo")
    if keyword == "f.last_reset_method":
        return last_field({"PASSWORD_RESET"}, "customer.id", "method")
    if keyword == "f.mins_since_device_change":
        return mins_since({"DEVICE_CHANGE"}, "customer.id")
    if keyword == "f.mins_since_fail":
        return mins_since({"LOGIN"}, "customer.id", extra=lambda e: e.get("success") is False)
    if keyword == "f.mins_since_login":
        return mins_since({"LOGIN"}, "customer.id", extra=lambda e: e.get("success") is True)
    if keyword == "f.mins_since_out":
        return mins_since(OUT_TYPES, "account_id")
    if keyword == "f.mins_since_reset":
        return mins_since({"PASSWORD_RESET"}, "customer.id")
    if keyword == "f.mins_since_sim_swap":
        return mins_since({"SIM_SWAP"}, "customer.id")
    if keyword == "f.new_device":
        return last_field({"DEVICE_CHANGE"}, "customer.id", "new_device_id")
    if keyword == "f.out_new_sum_90m":
        return sum_types({"TRANSFER"}, "account_id", 90,
                         extra=lambda e: (e.get("counterparty") or {}).get("first_seen") is None if isinstance(e.get("counterparty"), dict) else False)
    if keyword == "f.payers_60m":
        return distinct_types({"TRANSFER"}, "counterparty.account_id", "account_id", 60)
    if keyword == "f.senders_15m":
        return distinct_types({"TRANSFER"}, "counterparty.account_id", "account_id", 15, include_current=True)
    if keyword == "f.senders_to_cp_60m":
        return distinct_types({"TRANSFER"}, "counterparty.account_id", "account_id", 60, include_current=True)
    if keyword == "f.small_card_10m":
        return count_types({"CARD_TXN"}, "card_id", 10,
                           extra=lambda e: is_int(e.get("amount")) and e.get("amount") <= 100)
    if keyword == "f.tr_max_60m":
        return max_types({"TRANSFER"}, "account_id", 60)
    return None  # unknown feature = missing

def compute_fact(keyword, cur, history, session, cur_ts):
    """Built-in + event facts. Return (value, present_bool). Missing -> (None, False)."""
    # event.* facts
    if keyword.startswith("event."):
        path = keyword[len("event."):]
        # event.type is the type field itself
        if path == "type":
            return cur.get("type"), True
        v, ok = get_path(cur, path)
        return (v if ok else None), ok
    # built-ins - money-out only, except counterparty.* transfer only
    if keyword == "account.balance":
        if cur.get("type") not in MONEY_OUT_TYPES:
            return None, False
        acct = cur.get("account_id")
        if acct not in session["accounts"]:
            return None, False
        return session["accounts"][acct]["available"], True
    if keyword == "txn.hour":
        if cur.get("type") not in MONEY_OUT_TYPES:
            return None, False
        return cur_ts.hour, True
    if keyword == "txn.geo_is_home":
        if cur.get("type") not in MONEY_OUT_TYPES:
            return None, False
        geo, ok1 = get_path(cur, "geo")
        home, ok2 = get_path(cur, "customer.home_geo")
        if not ok1 or not ok2:
            return None, False
        return geo == home, True
    if keyword == "txn.amount_pct_of_monthly_avg":
        if cur.get("type") not in MONEY_OUT_TYPES:
            return None, False
        amt = cur.get("amount")
        avg, ok = get_path(cur, "customer.avg_monthly_out")
        if not is_int(amt) or not ok or not is_int(avg):
            return None, False
        return (amt * 100) // max(1, avg), True
    if keyword == "counterparty.is_new":
        if cur.get("type") != "TRANSFER":
            return None, False
        cp = cur.get("counterparty") or {}
        if "first_seen" not in cp:
            return None, False
        return cp.get("first_seen") is None, True
    if keyword == "counterparty.first_seen_days":
        if cur.get("type") != "TRANSFER":
            return None, False
        cp = cur.get("counterparty") or {}
        fs = cp.get("first_seen")
        if fs is None:
            return None, False
        d = parse_date(fs)
        if d is None:
            return None, False
        return (cur_ts.date() - d).days, True
    if keyword == "counterparty.confirmed_fraud":
        if cur.get("type") != "TRANSFER":
            return None, False
        cp = cur.get("counterparty") or {}
        acct = cp.get("account_id")
        if acct is None:
            return None, False
        return acct in session["confirmed_fraud"], True
    if keyword == "counterparty.mins_since_beneficiary_add":
        if cur.get("type") != "TRANSFER":
            return None, False
        cp = cur.get("counterparty") or {}
        target = cp.get("account_id")
        cust = (cur.get("customer") or {}).get("id")
        if target is None or cust is None:
            return None, False
        latest = None
        for e in history:
            if e.get("type") != "BENEFICIARY_ADD":
                continue
            if (e.get("customer") or {}).get("id") != cust:
                continue
            if (e.get("beneficiary") or {}).get("account_id") != target:
                continue
            ets = parse_ts(e.get("ts"))
            if ets is not None and (latest is None or ets > latest):
                latest = ets
        if latest is None:
            return None, False
        return int((cur_ts - latest).total_seconds() // 60), True
    if keyword.startswith("f."):
        v = compute_feature(keyword, cur, history, session, cur_ts)
        # compute_feature returns None both for missing and for a legit None;
        # distinguish: count/sum/distinct return int (0 allowed), max/last/mins return None when missing.
        # For f.* we treat returned None as missing, int/str as present.
        if v is None:
            return None, False
        return v, True
    return None, False

def collect_fact_names(cond, out):
    if not isinstance(cond, dict):
        return
    if "fact" in cond:
        out.add(cond["fact"])
    for k in ("all", "any"):
        if k in cond:
            for c in cond[k]:
                collect_fact_names(c, out)
    if "not" in cond:
        collect_fact_names(cond["not"], out)

def eval_condition(cond, fact_values):
    """fact_values: dict keyword -> (value, present). Returns bool. Missing/type-mismatch leaf = False (except is_missing, and not flips)."""
    if "all" in cond:
        return all(eval_condition(c, fact_values) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, fact_values) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], fact_values)
    # leaf
    fact = cond.get("fact")
    op = cond.get("op")
    value = cond.get("value")
    if op == "is_missing":
        v, present = fact_values.get(fact, (None, False))
        return not present
    v, present = fact_values.get(fact, (None, False))
    if not present:
        return False
    try:
        if op == "eq":
            return type(v) is type(value) and v == value
        if op == "neq":
            # false if missing/type mismatch already handled; type mismatch -> False per spec
            if type(v) is not type(value):
                return False
            return v != value
        if op in ("gt", "gte", "lt", "lte"):
            if not is_int(v) or not is_int(value):
                return False
            if op == "gt": return v > value
            if op == "gte": return v >= value
            if op == "lt": return v < value
            if op == "lte": return v <= value
        if op == "in":
            if not isinstance(value, list):
                return False
            return any(type(v) is type(el) and v == el for el in value)
        if op == "not_in":
            if not isinstance(value, list):
                return False
            return not any(type(v) is type(el) and v == el for el in value)
        if op == "contains_any":
            if not isinstance(v, str) or not isinstance(value, list):
                return False
            import unicodedata
            nv = unicodedata.normalize("NFC", v).lower()
            for el in value:
                if not isinstance(el, str):
                    continue
                ne = unicodedata.normalize("NFC", el).lower()
                if ne == "":
                    return True
                if ne in nv:
                    return True
            return False
    except Exception:
        return False
    return False


# ---------------------------------------------------------------- sessions / validation
from rule_parser import compile_ruleset, parse_rule_text

KNOWN_TYPES = {"ANALYST_VERDICT","BENEFICIARY_ADD","BILL_PAY","CARD_TXN","DEVICE_CHANGE","LOGIN","MFS_CASHOUT","PASSWORD_RESET","REMITTANCE_IN","RULES_UPDATE","SALARY_CREDIT","SESSION_END","SESSION_START","SIM_SWAP","TRANSFER"}
MONEY_IN_TYPES = {"SALARY_CREDIT","REMITTANCE_IN"}
SEGMENTS = {"STUDENT","SALARIED","BUSINESS","ELDERLY","EXPAT_FAMILY","GENERAL"}
AGE_BANDS = {"18-25","26-35","36-45","46-59","60+"}
RAILS = {"NPSB","BEFTN","RTGS","INTERNAL"}

sessions = {}
sessions_lock = asyncio.Lock()

def new_session(session_id, config):
    accounts = {}
    for a in config.get("accounts", []):
        accounts[a["account_id"]] = {"customer_id": a.get("customer_id"), "available": a.get("balance", 0)}
    return {
        "session_id": session_id,
        "config": config,
        "accounts": accounts,
        "frozen": set(),
        "holds": {},  # ref_seq -> {account_id, amount, status, is_internal, receiver}
        "holds_per_hour": {},
        "confirmed_fraud": set(),
        "history": [],
        "compiled": None,  # list or None (no rules after failed START)
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "stored": {},  # seq -> (status, body, canon_payload)
        "buffer": {},  # seq -> event dict
        "given_up": set(),
        "next_expected": 1,
        "gap_deadline": None,
        "gap_timeout_ms": config.get("gap_timeout_ms", 1500),
        "hold_capacity": config.get("hold_capacity_per_hour", 5),
        "cond": asyncio.Condition(),
        "ended": False,
    }

def err_body(code):
    return {"error": code}

def validate_customer(cust):
    if not isinstance(cust, dict):
        return "INVALID_FIELD"
    for f in ("id","segment","age_band","account_age_days","last_active_days","avg_monthly_out","home_geo"):
        if f not in cust or cust[f] is None:
            return "MISSING_FIELD"
    if not isinstance(cust["id"], str): return "INVALID_FIELD"
    if cust["segment"] not in SEGMENTS: return "INVALID_FIELD"
    if cust["age_band"] not in AGE_BANDS: return "INVALID_FIELD"
    if not is_int(cust["account_age_days"]) or cust["account_age_days"] < 0: return "INVALID_FIELD"
    if not is_int(cust["last_active_days"]) or cust["last_active_days"] < 0: return "INVALID_FIELD"
    if not is_int(cust["avg_monthly_out"]) or cust["avg_monthly_out"] < 0: return "INVALID_FIELD"
    if not isinstance(cust["home_geo"], str): return "INVALID_FIELD"
    return None

def validate_event(ev, session):
    """Return error code string or None. session may be None for START (config check separate)."""
    typ = ev.get("type")
    def missing(field):
        return field not in ev or ev[field] is None
    def need_str(field):
        if missing(field): return "MISSING_FIELD"
        if not isinstance(ev[field], str): return "INVALID_FIELD"
        return None
    def need_int(field):
        if missing(field): return "MISSING_FIELD"
        if not is_int(ev[field]): return "INVALID_FIELD"
        return None
    # customer
    if typ in ("LOGIN","SIM_SWAP","DEVICE_CHANGE","PASSWORD_RESET","BENEFICIARY_ADD","TRANSFER","MFS_CASHOUT","CARD_TXN","BILL_PAY","SALARY_CREDIT","REMITTANCE_IN"):
        if missing("customer"): return "MISSING_FIELD"
        e = validate_customer(ev["customer"])
        if e: return e
    if typ == "LOGIN":
        for f in ("device_id","geo"):
            e = need_str(f)
            if e: return e
        if missing("success"): return "MISSING_FIELD"
        if not isinstance(ev["success"], bool): return "INVALID_FIELD"
    elif typ == "DEVICE_CHANGE":
        for f in ("old_device_id","new_device_id"):
            e = need_str(f)
            if e: return e
    elif typ == "PASSWORD_RESET":
        for f in ("device_id","method"):
            e = need_str(f)
            if e: return e
    elif typ == "BENEFICIARY_ADD":
        if missing("beneficiary"): return "MISSING_FIELD"
        b = ev["beneficiary"]
        if not isinstance(b, dict): return "INVALID_FIELD"
        for f in ("account_id","bank","name"):
            if f not in b or b[f] is None: return "MISSING_FIELD"
            if not isinstance(b[f], str): return "INVALID_FIELD"
    elif typ in ("TRANSFER","MFS_CASHOUT","CARD_TXN","BILL_PAY","SALARY_CREDIT","REMITTANCE_IN"):
        e = need_str("account_id")
        if e: return e
        e = need_int("amount")
        if e: return e
        if ev["amount"] <= 0: return "INVALID_FIELD"
        if session is not None and ev["account_id"] not in session["accounts"]:
            return "UNKNOWN_ACCOUNT"
        if typ == "TRANSFER":
            for f in ("rail","device_id","geo"):
                e = need_str(f)
                if e: return e
            if ev["rail"] not in RAILS: return "INVALID_FIELD"
            if missing("counterparty"): return "MISSING_FIELD"
            cp = ev["counterparty"]
            if not isinstance(cp, dict): return "INVALID_FIELD"
            for f in ("account_id","bank","name"):
                if f not in cp or cp[f] is None: return "MISSING_FIELD"
                if not isinstance(cp[f], str): return "INVALID_FIELD"
            if "first_seen" not in cp: return "MISSING_FIELD"
            fs = cp["first_seen"]
            if fs is not None:
                if not isinstance(fs, str) or parse_date(fs) is None: return "INVALID_FIELD"
            if ev["rail"] == "INTERNAL" and session is not None and cp["account_id"] not in session["accounts"]:
                return "UNKNOWN_ACCOUNT"
            if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str): return "INVALID_FIELD"
        elif typ == "MFS_CASHOUT":
            for f in ("agent_id","geo"):
                e = need_str(f)
                if e: return e
            if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str): return "INVALID_FIELD"
        elif typ == "CARD_TXN":
            for f in ("card_id","entry_mode"):
                e = need_str(f)
                if e: return e
            if ev["entry_mode"] not in ("ONLINE","POS"): return "INVALID_FIELD"
            if missing("merchant"): return "MISSING_FIELD"
            mch = ev["merchant"]
            if not isinstance(mch, dict): return "INVALID_FIELD"
            for f in ("id","category","country"):
                if f not in mch or mch[f] is None: return "MISSING_FIELD"
                if not isinstance(mch[f], str): return "INVALID_FIELD"
        elif typ == "BILL_PAY":
            e = need_str("biller_category")
            if e: return e
        elif typ == "SALARY_CREDIT":
            e = need_str("source")
            if e: return e
        elif typ == "REMITTANCE_IN":
            e = need_str("source_country")
            if e: return e
    elif typ == "RULES_UPDATE":
        if missing("rules"): return "MISSING_FIELD"
        if not isinstance(ev["rules"], dict): return "INVALID_FIELD"
        r = ev["rules"]
        if "default" not in r or "rules" not in r: return "MISSING_FIELD"
        if not isinstance(r.get("rules"), list): return "INVALID_FIELD"
    elif typ == "ANALYST_VERDICT":
        e = need_int("ref_seq")
        if e: return e
        e = need_str("verdict")
        if e: return e
        if ev["verdict"] not in ("FRAUD","LEGIT"): return "INVALID_FIELD"
    elif typ == "SESSION_START":
        if missing("config"): return "MISSING_FIELD"
        cfg = ev["config"]
        if not isinstance(cfg, dict): return "INVALID_FIELD"
        for f in ("night_start","night_end","hold_capacity_per_hour","gap_timeout_ms","accounts","rules"):
            if f not in cfg or cfg[f] is None: return "MISSING_FIELD"
        if parse_ts(cfg["night_start"]) is None or parse_ts(cfg["night_end"]) is None: return "INVALID_FIELD"
        if not is_int(cfg["hold_capacity_per_hour"]) or not is_int(cfg["gap_timeout_ms"]): return "INVALID_FIELD"
        if not isinstance(cfg["accounts"], list): return "INVALID_FIELD"
        for a in cfg["accounts"]:
            if not isinstance(a, dict): return "INVALID_FIELD"
            for f in ("account_id","customer_id","balance"):
                if f not in a or a[f] is None: return "MISSING_FIELD"
            if not is_int(a["balance"]): return "INVALID_FIELD"
        if not isinstance(cfg["rules"], dict): return "INVALID_FIELD"
    elif typ in ("SESSION_END","SIM_SWAP"):
        pass
    return None

def format_facts(fact_values):
    return {k: (v if present else None) for k, (v, present) in fact_values.items()}

def process_event(session, ev):
    """Process one event in seq order. Returns (status, body_dict). Caller holds session cond lock and stores result."""
    seq = ev["seq"]; typ = ev["type"]; cur_ts = parse_ts(ev["ts"])
    ack = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    if typ == "SESSION_START":
        cfg = ev["config"]
        session["config"] = cfg
        session["gap_timeout_ms"] = cfg.get("gap_timeout_ms", 1500)
        session["hold_capacity"] = cfg.get("hold_capacity_per_hour", 5)
        # accounts already set at creation; re-set in case
        for a in cfg.get("accounts", []):
            session["accounts"][a["account_id"]] = {"customer_id": a.get("customer_id"), "available": a.get("balance", 0)}
        ruleset = cfg.get("rules") or {}
        session["default"] = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
        try:
            compiled, default = compile_ruleset(ruleset)
            session["compiled"] = compiled
            session["default"] = default
            session["history"].append(ev)
            return 200, ack
        except Exception:
            session["compiled"] = None
            session["history"].append(ev)
            return 422, {"error": "COMPILATION_FAILED"}
    if typ == "SESSION_END":
        session["ended"] = True
        session["history"].append(ev)
        return 200, ack
    if typ == "RULES_UPDATE":
        ruleset = ev["rules"]
        try:
            compiled, default = compile_ruleset(ruleset)
            session["compiled"] = compiled
            session["default"] = default
            session["history"].append(ev)
            return 200, ack
        except Exception:
            session["history"].append(ev)
            return 422, {"error": "COMPILATION_FAILED"}
    if typ == "ANALYST_VERDICT":
        ref = ev.get("ref_seq"); verdict = ev.get("verdict")
        # fraud marking: find ref event in history
        ref_ev = None
        for h in session["history"]:
            if h.get("seq") == ref:
                ref_ev = h; break
        if verdict == "FRAUD" and ref_ev is not None and ref_ev.get("type") == "TRANSFER":
            cp = ref_ev.get("counterparty") or {}
            if cp.get("account_id"):
                session["confirmed_fraud"].add(cp["account_id"])
        hold = session["holds"].get(ref)
        if hold is not None and hold["status"] == "open":
            if verdict == "FRAUD":
                # release reserved amount to sender
                session["accounts"][hold["account_id"]]["available"] += hold["amount"]
                hold["status"] = "fraud"
            else:  # LEGIT capture
                hold["status"] = "legit"
                if hold.get("is_internal") and hold.get("receiver"):
                    if hold["receiver"] in session["accounts"]:
                        session["accounts"][hold["receiver"]]["available"] += hold["amount"]
        session["history"].append(ev)
        return 200, ack
    if typ in MONEY_IN_TYPES:
        acct = ev["account_id"]
        session["accounts"][acct]["available"] += ev["amount"]
        body = {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                "balance_after": session["accounts"][acct]["available"], "facts": {},
                "explanation": "Money in credited; APPROVE with no fraud reason."}
        session["history"].append(ev)
        return 200, body
    if typ in MONEY_OUT_TYPES:
        acct = ev["account_id"]; amount = ev["amount"]
        bal_before = session["accounts"][acct]["available"]
        # step 2 frozen
        if acct in session["frozen"]:
            body = {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [], "actions": [],
                    "balance_after": bal_before, "facts": {},
                    "explanation": "DECLINE because the account is frozen."}
            session["history"].append(ev)
            return 200, body
        # step 3 funds
        if bal_before < amount:
            body = {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [], "actions": [],
                    "balance_after": bal_before, "facts": {},
                    "explanation": "DECLINE because the available balance is lower than the amount."}
            session["history"].append(ev)
            return 200, body
        # step 4 rule engine
        compiled = session["compiled"]
        default = session["default"]
        if compiled is None:
            decision = default.get("decision", "APPROVE"); reason = default.get("reason", "NONE")
            matched = []; fact_values = {}; freeze_any = False
        else:
            fact_names = set()
            for r in compiled:
                collect_fact_names(r["when"], fact_names)
            fact_values = {}
            for fn in sorted(fact_names):
                v, present = compute_fact(fn, ev, session["history"], session, cur_ts)
                fact_values[fn] = (v, present)
            decision = default.get("decision", "APPROVE"); reason = default.get("reason", "NONE")
            matched = []; freeze_any = False
            for r in compiled:
                if eval_condition(r["when"], fact_values):
                    matched.append(r["id"])
                    decision = r["then"]["decision"]; reason = r["then"]["reason"]
                    if r["then"]["decision"] == "DECLINE" and r["then"].get("freeze"):
                        freeze_any = True
                    if r.get("stop"):
                        break
            # freeze_any must be any matched DECLINE rule with freeze, not just last - recompute:
            freeze_any = False
            for r in compiled:
                if r["id"] in matched and r["then"]["decision"] == "DECLINE" and r["then"].get("freeze"):
                    freeze_any = True
        # facts in the response: ONLY f.* features and built-in facts.
        # Do NOT echo event.* fields (Problem Statement 8.2).
        _BUILTIN = {"account.balance","txn.hour","txn.geo_is_home","txn.amount_pct_of_monthly_avg","counterparty.is_new","counterparty.first_seen_days","counterparty.confirmed_fraud","counterparty.mins_since_beneficiary_add"}
        if compiled is not None:
            # preserve rule-order for explanation: first appearance in priority order
            _ordered = []
            for _r in compiled:
                _s = set(); collect_fact_names(_r["when"], _s)
                for _fn in _s:
                    if _fn not in _ordered:
                        _ordered.append(_fn)
            facts_out = {k: (fact_values[k][0] if fact_values[k][1] else None) for k in _ordered if k.startswith("f.") or k in _BUILTIN}
        else:
            facts_out = {}
            _ordered = []
        # step 5 hold capacity
        is_hold = (decision == "HOLD")
        if is_hold:
            hour_key = f"{cur_ts.date().isoformat()}T{cur_ts.hour:02d}"
            used = session["holds_per_hour"].get(hour_key, 0)
            if used >= session["hold_capacity"]:
                decision = "APPROVE"; reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            else:
                session["holds_per_hour"][hour_key] = used + 1
                reason_codes = [reason] if reason != "NONE" else ["NONE"]
        else:
            reason_codes = [reason] if reason != "NONE" else ["NONE"]
        # step 6 freeze
        actions = []
        if decision == "DECLINE" and freeze_any:
            actions = [{"type": "FREEZE", "account_id": acct}]
            session["frozen"].add(acct)
        # step 7 apply
        if decision == "APPROVE":
            session["accounts"][acct]["available"] -= amount
            if typ == "TRANSFER" and ev.get("rail") == "INTERNAL":
                recv = (ev.get("counterparty") or {}).get("account_id")
                if recv in session["accounts"]:
                    session["accounts"][recv]["available"] += amount
        elif decision == "HOLD":
            session["accounts"][acct]["available"] -= amount
            is_internal = (typ == "TRANSFER" and ev.get("rail") == "INTERNAL")
            recv = (ev.get("counterparty") or {}).get("account_id") if is_internal else None
            session["holds"][seq] = {"account_id": acct, "amount": amount, "status": "open",
                                     "is_internal": is_internal, "receiver": recv}
        # explanation (not scored, but match Night 0 style: rule-order facts, true/false lower)
        if matched:
            def _fmt(v):
                if v is True: return "true"
                if v is False: return "false"
                if v is None: return "null"
                return str(v)
            facts_str = ", ".join(f"{k}={_fmt(facts_out[k])}" for k in facts_out) if compiled is not None else ""
            expl = f"{decision} by {matched[-1]} ({reason_codes[0] if reason_codes else 'NONE'}); facts: {facts_str}." if facts_str else f"{decision} by {matched[-1]} ({reason_codes[0] if reason_codes else 'NONE'})."
        else:
            expl = f"{decision} by default ({reason_codes[0] if reason_codes else 'NONE'})."
        body = {"decision": decision, "reason_codes": reason_codes, "matched_rules": matched,
                "actions": actions, "balance_after": session["accounts"][acct]["available"],
                "facts": facts_out, "explanation": expl}
        session["history"].append(ev)
        return 200, body
    # all other non-money events
    session["history"].append(ev)
    return 200, ack


# ---------------------------------------------------------------- endpoints
@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw.decode("utf-8"))
    except Exception:
        return JSONResponse(status_code=400, content=err_body("MALFORMED_JSON"))
    if not isinstance(ev, dict):
        return JSONResponse(status_code=400, content=err_body("MALFORMED_JSON"))
    # envelope validation
    for f in ("session_id", "seq", "type", "ts", "received_at"):
        if f not in ev or ev[f] is None:
            return JSONResponse(status_code=400, content=err_body("MISSING_FIELD"))
    if not isinstance(ev["session_id"], str) or not isinstance(ev["type"], str) or not is_int(ev["seq"]):
        return JSONResponse(status_code=400, content=err_body("INVALID_FIELD"))
    if not isinstance(ev["ts"], str) or parse_ts(ev["ts"]) is None:
        return JSONResponse(status_code=400, content=err_body("INVALID_FIELD"))
    if not isinstance(ev["received_at"], str) or parse_ts(ev["received_at"]) is None:
        return JSONResponse(status_code=400, content=err_body("INVALID_FIELD"))
    typ = ev["type"]; seq = ev["seq"]; sid = ev["session_id"]
    if typ not in KNOWN_TYPES:
        return JSONResponse(status_code=400, content=err_body("UNKNOWN_TYPE"))
    # SESSION_START: create session if needed, validate config
    if typ == "SESSION_START":
        e = validate_event(ev, None)
        if e:
            return JSONResponse(status_code=400, content=err_body(e))
        async with sessions_lock:
            sess = sessions.get(sid)
            if sess is None:
                sess = new_session(sid, ev["config"])
                sessions[sid] = sess
            # duplicate check
            if seq in sess["stored"]:
                st, body, payload = sess["stored"][seq]
                if payload == canon(ev):
                    return JSONResponse(status_code=st, content=body)
                return JSONResponse(status_code=409, content=err_body("PAYLOAD_MISMATCH"))
            if seq in sess["given_up"]:
                return JSONResponse(status_code=409, content=err_body("STALE_SEQ"))
        # process START (seq should be 1, next_expected 1)
        return await _process_in_order(sess, ev)
    # non-START: session must exist
    sess = sessions.get(sid)
    if sess is None:
        return JSONResponse(status_code=400, content=err_body("UNKNOWN_SESSION"))
    # duplicate / stale quick check (under cond lock)
    async with sess["cond"]:
        if seq in sess["stored"]:
            st, body, payload = sess["stored"][seq]
            if payload == canon(ev):
                return JSONResponse(status_code=st, content=body)
            return JSONResponse(status_code=409, content=err_body("PAYLOAD_MISMATCH"))
        if seq in sess["given_up"]:
            return JSONResponse(status_code=409, content=err_body("STALE_SEQ"))
        if seq < sess["next_expected"]:
            return JSONResponse(status_code=409, content=err_body("STALE_SEQ"))
    # per-type validation before buffering (invalid does not take seq turn)
    e = validate_event(ev, sess)
    if e:
        return JSONResponse(status_code=400, content=err_body(e))
    return await _process_in_order(sess, ev)

async def _process_in_order(sess, ev):
    seq = ev["seq"]
    gap_ms = sess.get("gap_timeout_ms", 1500)
    async with sess["cond"]:
        # re-check duplicate after acquiring
        if seq in sess["stored"]:
            st, body, payload = sess["stored"][seq]
            if payload == canon(ev):
                return JSONResponse(status_code=st, content=body)
            return JSONResponse(status_code=409, content=err_body("PAYLOAD_MISMATCH"))
        if seq in sess["given_up"]:
            return JSONResponse(status_code=409, content=err_body("STALE_SEQ"))
        # buffer if out of order
        if seq > sess["next_expected"]:
            sess["buffer"][seq] = ev
            if sess["gap_deadline"] is None:
                sess["gap_deadline"] = time.monotonic() + gap_ms / 1000.0
        while True:
            if seq in sess["stored"]:
                st, body, payload = sess["stored"][seq]
                return JSONResponse(status_code=st, content=body)
            if seq in sess["given_up"]:
                return JSONResponse(status_code=409, content=err_body("STALE_SEQ"))
            if seq == sess["next_expected"]:
                # process this event, then drain buffer in order
                st, body = process_event(sess, ev)
                sess["stored"][seq] = (st, body, canon(ev))
                sess["next_expected"] = seq + 1
                sess["gap_deadline"] = None
                # drain buffered events in seq order
                while sess["next_expected"] in sess["buffer"]:
                    nxt = sess["next_expected"]
                    bev = sess["buffer"].pop(nxt)
                    # validate buffered event again? it was validated on arrival; if it was a START etc no
                    st2, body2 = process_event(sess, bev)
                    sess["stored"][nxt] = (st2, body2, canon(bev))
                    sess["next_expected"] = nxt + 1
                sess["gap_deadline"] = None
                sess["cond"].notify_all()
                return JSONResponse(status_code=st, content=body)
            # seq > next_expected: wait for missing, or give up after deadline
            if sess["gap_deadline"] is None:
                sess["gap_deadline"] = time.monotonic() + gap_ms / 1000.0
            remaining = sess["gap_deadline"] - time.monotonic()
            if remaining <= 0:
                # give up all missing seqs up to the smallest buffered seq
                if sess["buffer"]:
                    smallest = min(sess["buffer"].keys())
                    for s in range(sess["next_expected"], smallest):
                        sess["given_up"].add(s)
                    sess["next_expected"] = smallest
                    sess["gap_deadline"] = None
                    sess["cond"].notify_all()
                    continue
                else:
                    sess["gap_deadline"] = time.monotonic() + gap_ms / 1000.0
                    continue
            try:
                await asyncio.wait_for(sess["cond"].wait(), timeout=remaining)
            except asyncio.TimeoutError:
                continue

if __name__ == "__main__":
    import uvicorn, os
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), workers=1)
