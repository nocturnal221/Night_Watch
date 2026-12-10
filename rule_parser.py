"""Deterministic English -> compiled rule parser for Night Watch.
Separated into its own module for testing; app.py imports it.
"""
import re

REASONS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}

TYPE_WORDS = [
    ("mfs cash-out", "MFS_CASHOUT"),
    ("card payment", "CARD_TXN"),
    ("salary credit", "SALARY_CREDIT"),
    ("incoming remittance", "REMITTANCE_IN"),
    ("analyst verdict", "ANALYST_VERDICT"),
    ("beneficiary add", "BENEFICIARY_ADD"),
    ("device change", "DEVICE_CHANGE"),
    ("password reset", "PASSWORD_RESET"),
    ("bill payment", "BILL_PAY"),
    ("sim swap", "SIM_SWAP"),
    ("transfer", "TRANSFER"),
    ("login", "LOGIN"),
]

SEGMENTS = {
    "salaried": "SALARIED", "student": "STUDENT", "elderly": "ELDERLY",
    "business": "BUSINESS", "expat family": "EXPAT_FAMILY", "general": "GENERAL",
}

def _extract_quoted(text):
    quoted = []
    def repl(m):
        quoted.append(m.group(1))
        return f" __q{len(quoted)-1}__ "
    s = re.sub(r'"([^"]*)"', repl, text)
    return s, quoted

def _value_from_token(tok, quoted):
    tok = tok.strip()
    m = re.fullmatch(r"__q(\d+)__", tok)
    if m:
        return quoted[int(m.group(1))]
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok == "null":
        return None
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    return tok

def _parse_value_at(s, idx):
    """Parse a value starting at idx in lowercased-with-placeholders string.
    Returns (value, end_idx) or (None, idx)."""
    rest = s[idx:].lstrip()
    off = len(s[idx:]) - len(rest)
    idx = idx + off
    m = re.match(r"the number (-?\d+)", s[idx:])
    if m:
        return int(m.group(1)), idx + m.end()
    m = re.match(r"the string (__q\d+__)", s[idx:])
    if m:
        return _value_from_token(m.group(1), _QUOTED[0]), idx + m.end()
    m = re.match(r"(__q\d+__)", s[idx:])
    if m:
        return _value_from_token(m.group(1), _QUOTED[0]), idx + m.end()
    m = re.match(r"(-?\d+)", s[idx:])
    if m:
        return int(m.group(1)), idx + m.end()
    m = re.match(r"(true|false|null)\b", s[idx:])
    if m:
        return _value_from_token(m.group(1), _QUOTED[0]), idx + m.end()
    return None, idx

_QUOTED = [[]]

def extract_op_value(chunk, quoted):
    """Return (op, value) or None. chunk is lowercased with __qN__ placeholders."""
    _QUOTED[0] = quoted
    c = chunk
    if "is missing or null" in c or "__missingnull__" in c or "is missing" in c:
        return ("is_missing", None)
    # contains_any
    m = re.search(r"contains any of these.*?(__list\d+__)", c)
    if m:
        return ("contains_any", _LISTS[0].get(m.group(1), []))
    m = re.search(r"contains any of these, ignoring case:\s*((?:__q\d+__\s*,?\s*)+)", c)
    if m:
        vals = [_value_from_token(t, quoted) for t in re.findall(r"__q\d+__", m.group(1))]
        return ("contains_any", vals)
    # in / not_in with list token
    for pat, op in [(r"is one of\s+(__list\d+__)", "in"), (r"is none of\s+(__list\d+__)", "not_in"),
                    (r"is one of an empty list[^,]*", "in"), (r"is none of an empty list[^,]*", "not_in")]:
        m = re.search(pat, c)
        if m:
            if "empty list" in pat:
                return (op, [])
            return (op, _LISTS[0].get(m.group(1), []))
    # in / not_in with inline placeholders after colon
    m = re.search(r"is (?:one|none) of[^:]*:\s*((?:__q\d+__\s*,?\s*)+)", c)
    if m:
        op = "in" if "one of" in m.group(0) else "not_in"
        vals = [_value_from_token(t, quoted) for t in re.findall(r"__q\d+__", m.group(1))]
        return (op, vals)
    # neq
    m = re.search(r"is not equal to\s+", c)
    if m:
        v, _ = _parse_value_at(c, m.end())
        return ("neq", v)
    m = re.search(r"is something other than\s+", c)
    if m:
        v, _ = _parse_value_at(c, m.end())
        return ("neq", v)
    # minutes/days ago patterns (including __ormore__/__orless__ protected tokens)
    m = re.search(r"(-?\d+)\s+minutes ago\s+__orless__", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+minutes ago\s+__ormore__", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+__orless__", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+__ormore__", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"(-?\d+)[^\d]{0,20}__orless__", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"(-?\d+)[^\d]{0,20}__ormore__", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+minutes ago or less", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+minutes ago or more", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"more than (-?\d+)\s+minutes ago", c)
    if m:
        return ("gt", int(m.group(1)))
    m = re.search(r"less than (-?\d+)\s+minutes ago", c)
    if m:
        return ("lt", int(m.group(1)))
    m = re.search(r"at least (-?\d+)\s+minutes ago", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+days ago or less", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+days ago or more", c)
    if m:
        return ("gte", int(m.group(1)))
    # number or more / or less / at least / more than / less than
    m = re.search(r"(-?\d+)\s+or more\b", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"(-?\d+)\s+or less\b", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"at least (-?\d+)\b", c)
    if m:
        return ("gte", int(m.group(1)))
    m = re.search(r"no more than (-?\d+)\b", c)
    if m:
        return ("lte", int(m.group(1)))
    m = re.search(r"more than (-?\d+)\b", c)
    if m:
        return ("gt", int(m.group(1)))
    m = re.search(r"less than (-?\d+)\b", c)
    if m:
        return ("lt", int(m.group(1)))
    # is equal to / equals / is <value>
    m = re.search(r"is equal to\s+", c)
    if m:
        v, _ = _parse_value_at(c, m.end())
        return ("eq", v)
    m = re.search(r"\bequals\s+", c)
    if m:
        v, _ = _parse_value_at(c, m.end())
        return ("eq", v)
    # "is <value>" - but avoid "is a transfer" etc; only if value is number/placeholder/bool/null
    m = re.search(r"\bis\s+(the number (-?\d+)|the string (__q\d+__)|__q\d+__|-?\d+|true|false|null)\b", c)
    if m:
        # parse at the value start
        v, _ = _parse_value_at(c, m.start() + len("is "))
        # _parse_value_at expects "the number" etc; handle plain
        tok = m.group(1)
        if tok.startswith("the number"):
            v = int(m.group(2))
        elif tok.startswith("the string"):
            v = _value_from_token(m.group(3), quoted)
        else:
            v = _value_from_token(tok, quoted)
        return ("eq", v)
    return None

_LISTS = [{}]

def _preprocess_lists(s, quoted):
    """Replace 'is one of: __q0__, __q1__' style lists with __listN__ tokens."""
    lists = {}
    def repl(m):
        vals = [_value_from_token(t, quoted) for t in re.findall(r"__q\d+__", m.group(2))]
        name = f"__list{len(lists)}__"
        lists[name] = vals
        return f" {m.group(1).replace(',', '')} {name} "
    # patterns with colon + placeholders (allow "these" between phrase and colon)
    s = re.sub(r"(is one of|is none of|contains any of these, ignoring case)(?:\s+these)?\s*:\s*((?:__q\d+__\s*,?\s*)+)", repl, s)
    s = re.sub(r"(is one of|is none of)\s+an empty list[^,]*", lambda m: f" {m.group(1)} __list{len(lists)}__ " if not lists.setdefault(f"__list{len(lists)}__", []) else "", s)
    # fix empty-list handling: the above lambda is messy; handle separately below
    _LISTS[0] = lists
    return s

def _fix_empty_lists(s):
    # "is one of an empty list of values, which is never true" -> in []
    lists = _LISTS[0]
    def repl(m):
        name = f"__list{len(lists)}__"
        lists[name] = []
        return f" {m.group(1)} {name} "
    s = re.sub(r"(is one of|is none of)\s+an empty list[^,]*", repl, s)
    _LISTS[0] = lists
    return s

def _window_minutes(chunk):
    m = re.search(r"in the (\d+) minutes before", chunk)
    if m:
        return int(m.group(1))
    m = re.search(r"in the (\d+) minutes", chunk)
    if m:
        return int(m.group(1))
    return None

def _includes_current(chunk):
    return "including this" in chunk or "including the current" in chunk or "also counts" in chunk

def identify_fact(chunk, quoted):
    """Return fact keyword string, or None. chunk lowercased with placeholders."""
    c = chunk
    # --- features first (most specific) ---
    # mins_since_*
    if ("sim swap" in c or "sim was swapped" in c or "sim swapped" in c) and ("minutes" in c or "ago" in c or "since" in c):
        # count feature also uses sim? no, count is failed logins etc. sim swap count not a feature.
        return "f.mins_since_sim_swap"
    if "beneficiary" in c and ("minutes" in c) and ("added" in c or "since" in c or "ago" in c):
        return "counterparty.mins_since_beneficiary_add"
    if "device change" in c and "minutes" in c:
        return "f.mins_since_device_change"
    if "password reset" in c and "minutes" in c:
        return "f.mins_since_reset"
    if ("failed" in c and "log" in c) and ("minutes since" in c or "minutes ago" in c or "since the" in c and "failed" in c):
        # distinguish from count: count has "times"
        if "times" not in c and "number of" not in c:
            return "f.mins_since_fail"
    if ("successful" in c or "succeeded" in c) and "log" in c and "minutes" in c:
        return "f.mins_since_login"
    if "log" in c and "minutes since" in c and "successful" not in c and "failed" not in c:
        return "f.mins_since_login"
    if "outgoing payment" in c and "minutes since" in c:
        return "f.mins_since_out"
    if "last outgoing" in c and "minutes" in c:
        return "f.mins_since_out"
    # last_* / new_device
    if "new device" in c and ("latest" in c or "device change" in c):
        # if chunk is about current event's new_device_id, it says "new device is __q__" - handled below
        if "is __q" in c or "is the" in c:
            pass
        else:
            return "f.new_device"
    if "memo" in c and "latest" in c:
        if "mfs cash-out" in c or "cash-out" in c:
            return "f.last_out_memo"
        return "f.last_memo"
    if "method" in c and "latest" in c and "password reset" in c:
        return "f.last_reset_method"
    # counts / sums / max - need window
    win = _window_minutes(c)
    if "failed" in c and "log" in c and ("times" in c or "number of" in c):
        if win == 25:
            return "f.failed_25m"
        if win:
            return f"f.failed_logins_{win}m"
        return "f.failed_logins_45m"
    if "outgoing payment" in c:
        if "sum" in c or "total" in c:
            if win == 30 and _includes_current(c):
                return "f.out_sum_30m_inc"
            if win:
                return f"f.out_sum_{win}m"
            return "f.out_sum_30m"
        # count
        if win == 60:
            return "f.out_cnt_60m"
        if win:
            return f"f.out_count_{win}m"
        return "f.out_count_10m"
    if "bill payment" in c and "outgoing" not in c:
        if win == 20 or win is None:
            return "f.bills_20m"
    if "card payment" in c or "card payments" in c:
        if "largest" in c or "maximum" in c or "max" in c:
            if win == 120:
                return "f.card_max_120m"
            if win == 30:
                return "f.card_max_30m"
            return "f.card_max_30m"
        if "at most 100" in c or "amount is at most 100" in c or "100" in c and "small" in c:
            return "f.small_card_10m"
        if win == 5:
            return "f.card_cnt_5m"
        if win == 10:
            return "f.card_count_10m"
        if win == 15:
            return "f.card_txn_15m"
        if win == 30:
            return "f.card_30m"
        return "f.card_30m"
    if "mfs cash-out" in c or "mfs cash out" in c:
        if "different" in c and "agent" in c:
            return "f.agents_90m"
        if "largest" in c or "maximum" in c:
            return "f.cash_max_45m"
        if win == 60:
            return "f.cash_count_60m"
        if win == 10:
            return "f.cashouts_10m"
        return "f.cashouts_10m"
    if ("different" in c) and ("sender" in c or "payer" in c or "accounts" in c) and ("payee" in c or "counterparty" in c):
        if win == 30:
            return "f.cp_senders_30m"
        if win == 15:
            return "f.senders_15m"
        if win == 60:
            if _includes_current(c):
                return "f.senders_to_cp_60m"
            return "f.payers_60m"
        return "f.payers_60m"
    if "sum" in c and ("transfer" in c and "login" in c):
        return "f.cust_amt_60m"
    if "new payee" in c and "sum" in c:
        return "f.out_new_sum_90m"
    if "device" in c and "10000" in c:
        return "f.dev_big_60m"
    if "failed" in c and "device" in c:
        return "f.dev_fail_30m"
    if "different" in c and ("customer" in c or "people" in c) and "device" in c:
        return "f.dev_people_60m"
    if "different" in c and "device" in c and "login" in c:
        return "f.devices_60m"
    if "largest" in c and "transfer" in c:
        return "f.tr_max_60m"
    # --- built-ins / counterparty ---
    if "never paid before" in c or "never paid" in c:
        return "counterparty.is_new"
    if "confirmed" in c and "fraud" in c:
        return "counterparty.confirmed_fraud"
    if "first seen" in c and "missing" in c:
        return "event.counterparty.first_seen"
    if "first paid" in c and "days ago" in c:
        return "counterparty.first_seen_days"
    if "first_seen" in c:
        return "counterparty.first_seen_days"
    if "first seen" in c:
        return "event.counterparty.first_seen"
    if "balance" in c:
        return "account.balance"
    if "percent" in c and "monthly" in c:
        return "txn.amount_pct_of_monthly_avg"
    if "hour" in c and ("clock" in c or "dhaka" in c or "time" in c):
        return "txn.hour"
    if "geo" in c and "home" in c:
        return "txn.geo_is_home"
    if "payee" in c and "new" in c:
        return "counterparty.is_new"
    # --- event fields ---
    # memo contains / etc - check before amount (memo may contain amount word? no)
    if "memo" in c:
        return "event.memo"
    if "merchant" in c:
        if "country" in c:
            return "event.merchant.country"
        if "category" in c or "sells" in c:
            return "event.merchant.category"
        return "event.merchant.id"
    if "biller" in c or ("bill" in c and "category" in c):
        return "event.biller_category"
    if "entry mode" in c or "entry_mode" in c:
        return "event.entry_mode"
    if "rail" in c or "sent by" in c:
        return "event.rail"
    if "segment" in c or any(k in c for k in SEGMENTS):
        return "event.customer.segment"
    if "age" in c or "aged" in c:
        return "event.customer.age_band"
    if "account age" in c or "days since the account was opened" in c or "account was opened" in c:
        return "event.customer.account_age_days"
    if "last active" in c:
        return "event.customer.last_active_days"
    if "average monthly" in c:
        return "event.customer.avg_monthly_out"
    if "home geo" in c or "usual city" in c or "home" in c and "geo" in c:
        return "event.customer.home_geo"
    if "payee" in c:
        if "bank" in c:
            return "event.counterparty.bank"
        if "name" in c:
            return "event.counterparty.name"
        if "account" in c:
            return "event.counterparty.account_id"
    if "beneficiary" in c:
        if "bank" in c:
            return "event.beneficiary.bank"
        if "name" in c:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "agent" in c:
        return "event.agent_id"
    if "card" in c and ("used" in c or "card_id" in c):
        return "event.card_id"
    if "salary" in c and "source" in c:
        return "event.source"
    if "remittance" in c and ("country" in c or "from" in c):
        return "event.source_country"
    if "password" in c and "method" in c:
        return "event.method"
    if "old device" in c:
        return "event.old_device_id"
    if "new device" in c:
        return "event.new_device_id"
    if "device" in c:
        return "event.device_id"
    if "geo" in c:
        return "event.geo"
    if "success" in c or "login succeeded" in c or "login worked" in c or "login failed" in c:
        return "event.success"
    if "amount" in c:
        return "event.amount"
    if "customer" in c and "id" in c:
        return "event.customer.id"
    # event.type as fallback: look for a type word
    for w, code in TYPE_WORDS:
        if w in c:
            return "event.type"
    return None

def classify_leaf(chunk, quoted):
    fact = identify_fact(chunk, quoted)
    if fact is None:
        raise ValueError(f"unknown fact in leaf: {chunk!r}")
    # special facts with implicit values
    if fact == "counterparty.is_new":
        ov = extract_op_value(chunk, quoted)
        if ov is None:
            return {"fact": fact, "op": "eq", "value": True}
        return {"fact": fact, "op": ov[0], "value": ov[1]}
    if fact == "counterparty.confirmed_fraud":
        ov = extract_op_value(chunk, quoted)
        if ov is None:
            return {"fact": fact, "op": "eq", "value": True}
        return {"fact": fact, "op": ov[0], "value": ov[1]}
    if fact == "event.type":
        # find type word in chunk
        for w, code in TYPE_WORDS:
            if w in chunk:
                ov = extract_op_value(chunk, quoted)
                if ov and ov[0] in ("eq", "neq", "in", "not_in"):
                    return {"fact": fact, "op": ov[0], "value": ov[1]}
                return {"fact": fact, "op": "eq", "value": code}
        raise ValueError("type leaf without type word")
    if fact == "event.customer.segment":
        # value may be a segment word, or quoted, or in list
        ov = extract_op_value(chunk, quoted)
        if ov:
            return {"fact": fact, "op": ov[0], "value": ov[1]}
        for w, code in SEGMENTS.items():
            if w in chunk:
                return {"fact": fact, "op": "eq", "value": code}
        raise ValueError("segment leaf without value")
    if fact == "event.customer.age_band":
        ov = extract_op_value(chunk, quoted)
        if ov:
            return {"fact": fact, "op": ov[0], "value": ov[1]}
        if "60 or more" in chunk or "aged 60" in chunk:
            return {"fact": fact, "op": "eq", "value": "60+"}
        m = re.search(r"(\d+-\d+)", chunk)
        if m:
            return {"fact": fact, "op": "eq", "value": m.group(1)}
        raise ValueError("age leaf without value")
    if fact == "event.rail":
        ov = extract_op_value(chunk, quoted)
        if ov:
            return {"fact": fact, "op": ov[0], "value": ov[1]}
        for rail in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
            if rail.lower() in chunk:
                return {"fact": fact, "op": "eq", "value": rail}
        raise ValueError("rail leaf without value")
    if fact == "txn.geo_is_home":
        if "is not" in chunk or "not the customer's home" in chunk or "not home" in chunk:
            return {"fact": fact, "op": "eq", "value": False}
        ov = extract_op_value(chunk, quoted)
        if ov is None:
            return {"fact": fact, "op": "eq", "value": True}
        return {"fact": fact, "op": ov[0], "value": ov[1]}
    if fact == "event.success":
        if "failed" in chunk or "not" in chunk and "succeed" in chunk:
            return {"fact": fact, "op": "eq", "value": False}
        ov = extract_op_value(chunk, quoted)
        if ov:
            return {"fact": fact, "op": ov[0], "value": ov[1]}
        return {"fact": fact, "op": "eq", "value": True}
    # generic
    ov = extract_op_value(chunk, quoted)
    if ov is None:
        raise ValueError(f"no operator/value in leaf: {chunk!r}")
    return {"fact": fact, "op": ov[0], "value": ov[1]}

def _split_top(s, sep):
    """Split by sep string, respecting parentheses (none left) - simple split."""
    return [p.strip() for p in s.split(sep) if p.strip()]

def _split_list(s):
    # split by comma, but not commas inside list tokens (already replaced)
    parts = [p.strip() for p in s.split(",") if p.strip()]
    # re-join parts that are continuations: a part starting with "and " belongs to previous? handled by caller
    out = []
    for p in parts:
        p = re.sub(r"^(and|or)\s+", "", p)
        if p:
            out.append(p)
    return out

def parse_condition(s, quoted):
    s = s.strip()
    if not s:
        raise ValueError("empty condition")
    low = s.lower()
    # not
    if low.startswith("it is not the case that"):
        rest = s[len("it is not the case that"):].strip()
        return {"not": parse_condition(rest, quoted)}
    # all / any list
    m = re.match(r"(all of these|any one of these|all of the following|any of these)\s*:\s*(.+)$", low, flags=re.S)
    if m:
        kind = "all" if m.group(1).startswith("all") else "any"
        rest = s[m.end(1):].lstrip()
        # remove leading colon
        rest = re.sub(r"^:\s*", "", rest)
        items = _split_list(rest)
        if not items:
            return {kind: []}
        return {kind: [parse_condition(it, quoted) for it in items]}
    m = re.match(r"(\d+|three|two|four|five)\s+things(?:\s+come together)?\s*:\s*(.+)$", low, flags=re.S)
    if m:
        rest = s[m.end(0):] if False else None
        # find colon in original
        idx = s.find(":")
        rest = s[idx+1:].strip()
        items = _split_list(rest)
        return {"all": [parse_condition(it, quoted) for it in items]}
    if low.startswith("three things") or low.startswith("two things"):
        idx = s.find(":")
        rest = s[idx+1:].strip() if idx >= 0 else ""
        items = _split_list(rest)
        return {"all": [parse_condition(it, quoted) for it in items]}
    # both ... and ...
    if low.startswith("both "):
        rest = s[5:].strip()
        parts = _split_top(rest, " and ")
        if len(parts) >= 2:
            return {"all": [parse_condition(p, quoted) for p in parts]}
        # fall through to leaf
    if low.startswith("either "):
        rest = s[7:].strip()
        parts = _split_top(rest, " or ")
        if len(parts) >= 2:
            return {"any": [parse_condition(p, quoted) for p in parts]}
    # top-level and / or (uniform)
    # check for " and " before " or " etc - if both present at top level, that is ambiguous;
    # try and first if the string starts with a leaf that is followed by and, and no either/both.
    # Use simple heuristic: if " and " in low and " or " not in low: all
    if " and " in low and " or " not in low:
        parts = _split_top(s, " and ")
        if len(parts) >= 2:
            return {"all": [parse_condition(p, quoted) for p in parts]}
    if " or " in low and " and " not in low:
        parts = _split_top(s, " or ")
        if len(parts) >= 2:
            return {"any": [parse_condition(p, quoted) for p in parts]}
    if " and " in low or " or " in low:
        # mixed: try to handle "A and B or C" by grouping last or? spec says never bare, so
        # if we reach here, likely "A, and either B or C" style - split by " and " first, each part parsed recursively
        parts = _split_top(s, " and ")
        if len(parts) >= 2:
            return {"all": [parse_condition(p, quoted) for p in parts]}
        parts = _split_top(s, " or ")
        return {"any": [parse_condition(p, quoted) for p in parts]}
    # comma list -> all (in a list context)
    if "," in s:
        parts = _split_list(s)
        if len(parts) >= 2:
            return {"all": [parse_condition(p, quoted) for p in parts]}
    # leaf
    return classify_leaf(low, quoted)

def _remove_outcome(text):
    s = text
    # remove decision+reason clauses
    s = re.sub(r"\b(decline|hold|approve)\s+it\b[^.,;]*", " ", s, flags=re.I)
    s = re.sub(r"\band freeze the account\b", " ", s, flags=re.I)
    s = re.sub(r"\bfreeze the account\b", " ", s, flags=re.I)
    s = re.sub(r"\band (don't|do not) check any further rules\b", " ", s, flags=re.I)
    s = re.sub(r"\b(don't|do not) check any further rules\b", " ", s, flags=re.I)
    s = re.sub(r"\band keep checking the rest\b", " ", s, flags=re.I)
    s = re.sub(r"\bkeep checking the rest\b", " ", s, flags=re.I)
    s = re.sub(r"\bonce that matches,?\s*", " ", s, flags=re.I)
    return s

def parse_rule_text(text):
    """Return compiled rule dict {when, then:{decision,reason,freeze}, stop} or raise ValueError."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty rule text")
    low_all = text.lower()
    # outcome
    dm = re.search(r"\b(decline|hold|approve)\s+it\b", low_all)
    if not dm:
        dm2 = re.search(r"\b(decline|hold|approve)\b", low_all)
        if not dm2:
            raise ValueError("no decision word")
        decision = {"decline": "DECLINE", "hold": "HOLD", "approve": "APPROVE"}[dm2.group(1)]
    else:
        decision = {"decline": "DECLINE", "hold": "HOLD", "approve": "APPROVE"}[dm.group(1)]
    reason = "NONE"
    for phrase, code in REASONS.items():
        if phrase in low_all:
            reason = code
            break
    freeze = "freeze the account" in low_all
    if "don't check any further rules" in low_all or "do not check any further rules" in low_all:
        stop = True
    elif "keep checking the rest" in low_all:
        stop = False
    else:
        stop = False
    # condition span
    cond_str = None
    m = re.match(r"\s*if\s+(.+?)\s*,?\s+then\s+(.+)$", text, flags=re.I | re.S)
    if m:
        cond_str = m.group(1)
    elif re.match(r"\s*(decline|hold|approve)\b", text, flags=re.I):
        mw = re.search(r"\bwhen\b\s+(.+)$", text, flags=re.I | re.S)
        mi = re.search(r"\bif\b\s+(.+)$", text, flags=re.I | re.S)
        if mw:
            cond_str = mw.group(1)
        elif mi:
            cond_str = mi.group(1)
    if cond_str is None:
        cond_str = _remove_outcome(text)
        cond_str = re.sub(r"^\s*(when|if)\s+", "", cond_str, flags=re.I)
    cond_str = cond_str.strip().rstrip(".").strip()
    # strip "three things come together:" prefix handled in parser, but also remove trailing outcome remnants
    cond_str = re.sub(r"\bonce that matches.*$", "", cond_str, flags=re.I).strip()
    # strip trailing stop / continue phrases (outcome-first rules end with them after a comma)
    cond_str = re.sub(r",?\s*and\s+(keep checking the rest|don't check any further rules|do not check any further rules)\.?$", "", cond_str, flags=re.I).strip()
    cond_str = re.sub(r",?\s*(keep checking the rest|don't check any further rules|do not check any further rules)\.?$", "", cond_str, flags=re.I).strip()
    cond_str = re.sub(r",?\s*and\s+freeze the account\.?$", "", cond_str, flags=re.I).strip()
    if not cond_str:
        raise ValueError("empty condition")
    # preprocess quoted, lists, internal or-phrases
    s_q, quoted = _extract_quoted(cond_str)
    # parenthetical outgoing lists FIRST (before type-or-type joining breaks them)
    s_q = re.sub(r"\(transfers?,\s*mfs cash-outs?,\s*card payments? or bill payments?\)", " outgoing payments ", s_q, flags=re.I)
    s_q = re.sub(r"\(a transfer,\s*mfs cash-out,\s*card payment or bill payment\)", " outgoing payment ", s_q, flags=re.I)
    s_q = re.sub(r"\(transfers?,\s*mfs cash-outs?,\s*card payments?,\s*bill payments?\)", " outgoing payments ", s_q, flags=re.I)
    s_q = re.sub(r"\([^)]*outgoing[^)]*\)", " outgoing payments ", s_q, flags=re.I)
    # join type-or-type phrases to avoid splitting on internal "or"
    s_q = re.sub(r"\b(transfers?|logins?|mfs cash-outs?|card payments?|bill payments?)\s+or\s+(transfers?|logins?|mfs cash-outs?|card payments?|bill payments?)\b",
                 lambda m: m.group(1) + "-or-" + m.group(2), s_q, flags=re.I)
    s_q = s_q.lower()
    s_q = s_q.replace("missing or null", "__missingnull__")
    s_q = s_q.replace("log in", "login").replace("log-in", "login")
    # Protect "or more" / "or less" so " or " splitting never cuts them
    s_q = s_q.replace(" or more", " __ormore__")
    s_q = s_q.replace(" or less", " __orless__")
    s_q = s_q.replace("on top of both of those", " and ")
    s_q = s_q.replace("both of those", "")
    # lists
    _LISTS[0] = {}
    s_q = _preprocess_lists(s_q, quoted)
    s_q = _fix_empty_lists(s_q)
    # empty all/any
    if "all of an empty list" in s_q:
        # "all of an empty list of conditions are met, which is always true"
        return {"when": {"all": []}, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
    if "any of an empty list" in s_q or "any one of an empty list" in s_q:
        return {"when": {"any": []}, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
    when = parse_condition(s_q, quoted)
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}

def compile_ruleset(ruleset):
    """ruleset dict from JSON. Return (compiled_rules_list, default) or raise ValueError."""
    if not isinstance(ruleset, dict):
        raise ValueError("ruleset not dict")
    default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
    rules = ruleset.get("rules") or []
    compiled = []
    for r in rules:
        if not isinstance(r, dict):
            raise ValueError("rule not dict")
        if not r.get("enabled", True):
            continue
        parsed = parse_rule_text(r.get("text", ""))
        compiled.append({
            "id": r.get("id"),
            "priority": r.get("priority", 0),
            "when": parsed["when"],
            "then": parsed["then"],
            "stop": parsed["stop"],
        })
    compiled.sort(key=lambda x: (x["priority"], x["id"] or ""))
    return compiled, default
