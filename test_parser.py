import json, sys
sys.path.insert(0, ".")
from rule_parser import parse_rule_text

CASES = [
    # (text, expected when/then/stop)
    ("If the amount is 50000 Taka or more, decline it as mule activity, and keep checking the rest.",
     {"all": [{"fact": "event.amount", "op": "gte", "value": 50000}]}, "DECLINE", "MULE_ACTIVITY", False, False),
    ("Hold it for the analysts as card testing when the number of card payments from the same card in the 10 minutes before this event is 3 or more, and keep checking the rest.",
     {"all": [{"fact": "f.card_count_10m", "op": "gte", "value": 3}]}, "HOLD", "CARD_TESTING", False, False),
    ("If it is not the case that the amount is 100 Taka or less, decline it as a social engineering scam, and don't check any further rules.",
     {"not": {"fact": "event.amount", "op": "lte", "value": 100}}, "DECLINE", "SOCIAL_ENGINEERING_SCAM", True, False),
    ("Approve it with no fraud reason when the customer's segment is one of: \"STUDENT\", \"SALARIED\", and keep checking the rest.",
     {"all": [{"fact": "event.customer.segment", "op": "in", "value": ["STUDENT", "SALARIED"]}]}, "APPROVE", "NONE", False, False),
    ("If the memo contains any of these, ignoring case: \"bonus\", \"invest\", decline it as a social engineering scam, and keep checking the rest.",
     {"all": [{"fact": "event.memo", "op": "contains_any", "value": ["bonus", "invest"]}]}, "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the merchant's country is none of these: \"BD\", hold it for the analysts as card testing, and keep checking the rest.",
     {"all": [{"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}]}, "HOLD", "CARD_TESTING", False, False),
    ("If the customer's age band is \"60+\", and the amount is more than 20000 Taka, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"all": [{"fact": "event.customer.age_band", "op": "eq", "value": "60+"}, {"fact": "event.amount", "op": "gt", "value": 20000}]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("Decline it as dormant reactivation when the customer was last active 365 days ago or more, and the amount is at least 10000 Taka, and don't check any further rules.",
     {"all": [{"fact": "event.customer.last_active_days", "op": "gte", "value": 365}, {"fact": "event.amount", "op": "gte", "value": 10000}]}, "DECLINE", "DORMANT_REACTIVATION", True, False),
    ("If all of these: the amount is 10000 Taka or more, the payee is a new payee, the geo is not the customer's home geo, hold it for the analysts as account takeover, and keep checking the rest.",
     {"all": [{"fact": "event.amount", "op": "gte", "value": 10000}, {"fact": "counterparty.is_new", "op": "eq", "value": True}, {"fact": "txn.geo_is_home", "op": "eq", "value": False}]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If any one of these: the amount is 50000 Taka or more, the number of outgoing payments in the 10 minutes before this event is 5 or more, decline it as mule activity, and keep checking the rest.",
     {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 5}]}, "DECLINE", "MULE_ACTIVITY", False, False),
    ("If the number of minutes since the customer's latest SIM swap is 60 or less, hold it for the analysts as account takeover, and keep checking the rest.",
     {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the largest transfer amount in the 60 minutes before this event is more than 100000 Taka, decline it as mule activity, and keep checking the rest.",
     {"all": [{"fact": "f.tr_max_60m", "op": "gt", "value": 100000}]}, "DECLINE", "MULE_ACTIVITY", False, False),
    ("If the sum of the amounts of outgoing payments in the 30 minutes before this event is 200000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
     {"all": [{"fact": "f.out_sum_30m", "op": "gte", "value": 200000}]}, "HOLD", "MULE_ACTIVITY", False, False),
    ("If the payee has been confirmed as a fraudster, decline it as mule activity and freeze the account, and don't check any further rules.",
     {"all": [{"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}]}, "DECLINE", "MULE_ACTIVITY", True, True),
    ("If the rail is \"RTGS\", hold it for the analysts as mule activity, and keep checking the rest.",
     {"all": [{"fact": "event.rail", "op": "eq", "value": "RTGS"}]}, "HOLD", "MULE_ACTIVITY", False, False),
    ("If the customer is an elderly customer, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"all": [{"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the first seen date is missing or null, hold it for the analysts as account takeover, and keep checking the rest.",
     {"all": [{"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None}]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the number of different devices used to log in in the 60 minutes before this event is 3 or more, hold it for the analysts as account takeover, and keep checking the rest.",
     {"all": [{"fact": "f.devices_60m", "op": "gte", "value": 3}]}, "HOLD", "ACCOUNT_TAKEOVER", False, False),
    ("If the memo of the latest earlier transfer is \"invest bonus\", decline it as a social engineering scam, and keep checking the rest.",
     {"all": [{"fact": "f.last_memo", "op": "eq", "value": "invest bonus"}]}, "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False),
    ("If the amount is the number 1, hold it for the analysts as card testing, and keep checking the rest.",
     {"all": [{"fact": "event.amount", "op": "eq", "value": 1}]}, "HOLD", "CARD_TESTING", False, False),
]

passed = failed = 0
for text, exp_when, exp_dec, exp_reason, exp_stop, exp_freeze in CASES:
    try:
        got = parse_rule_text(text)
    except Exception as e:
        print(f"FAIL parse error: {e}\n  text={text}"); failed += 1; continue
    # normalize: all with one child == that child
    _exp = exp_when["all"][0] if isinstance(exp_when, dict) and list(exp_when.keys())==["all"] and len(exp_when["all"])==1 else exp_when
    _got = got["when"]["all"][0] if isinstance(got["when"], dict) and list(got["when"].keys())==["all"] and len(got["when"]["all"])==1 else got["when"]
    ok = (_got == _exp and got["then"]["decision"] == exp_dec and got["then"]["reason"] == exp_reason and got["stop"] == exp_stop and got["then"]["freeze"] == exp_freeze)
    if ok:
        passed += 1; print(f"PASS {text[:70]}...")
    else:
        failed += 1
        print(f"FAIL {text}\n  got when={json.dumps(got['when'])} exp={json.dumps(exp_when)}\n  got then={got['then']} stop={got['stop']} exp dec={exp_dec} reason={exp_reason} stop={exp_stop} freeze={exp_freeze}")
print(f"\nPARSER passed={passed} failed={failed}")
