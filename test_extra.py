"""Extra integration tests - fresh sessions, hand-computed expectations."""
import asyncio, json, sys
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PASS = FAIL = 0
def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"PASS {name}")
    else:
        FAIL += 1; print(f"FAIL {name} {extra}")

def cust(cid="C-1"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100, "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}

def start(sid, rules, cap=5, balance=100000):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
            "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}, {"account_id": "A-2", "customer_id": "C-2", "balance": 50000}],
                       "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": rules}}}

def rule(rid, pri, text):
    return {"id": rid, "priority": pri, "enabled": True, "text": text}

async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=10, trust_env=False) as c:
        # --- parser unit tests via server: card testing rule ---
        # Session S-CARD: small card payments then a card txn
        rules = [rule("R-CT-01", 10, 'If the number of card payments from the same card in the 10 minutes before this event is 3 or more, hold it for the analysts as card testing, and keep checking the rest.')]
        # note: phrasing for card_count_10m - our parser expects "card payments" + window 10
        r = await c.post("/decide", json=start("S-CARD", rules))
        check("card start ACK", r.status_code == 200 and r.json().get("decision") == "ACK", r.text)
        # 3 small card txns, each 50, should approve (count before each <3)
        for i, seq in enumerate([2, 3, 4]):
            ev = {"session_id": "S-CARD", "seq": seq, "type": "CARD_TXN", "ts": f"2026-12-10T22:0{i+1}:00+06:00", "received_at": f"2026-12-10T22:0{i+1}:00+06:00",
                  "customer": cust(), "account_id": "A-1", "amount": 50, "card_id": "CARD-1", "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"}
            r = await c.post("/decide", json=ev)
            check(f"card txn {seq} approve", r.json().get("decision") == "APPROVE", r.text)
        ev = {"session_id": "S-CARD", "seq": 5, "type": "CARD_TXN", "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
              "customer": cust(), "account_id": "A-1", "amount": 50, "card_id": "CARD-1", "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS"}
        r = await c.post("/decide", json=ev)
        j = r.json()
        check("card 4th HOLD card testing", j.get("decision") == "HOLD" and j.get("matched_rules") == ["R-CT-01"] and j.get("reason_codes") == ["CARD_TESTING"], r.text)
        check("card facts f.card_count_10m=3", j.get("facts", {}).get("f.card_count_10m") == 3, r.text)

        # --- duplicate / payload mismatch ---
        r1 = await c.post("/decide", json=ev)
        check("duplicate same payload repeats HOLD", r1.json().get("decision") == "HOLD", r1.text)
        ev2 = dict(ev); ev2["amount"] = 60
        r2 = await c.post("/decide", json=ev2)
        check("duplicate different payload 409", r2.status_code == 409 and r2.json().get("error") == "PAYLOAD_MISMATCH", r2.text)

        # --- validation ---
        bad = {"session_id": "S-CARD", "seq": 6, "type": "TRANSFER", "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
               "customer": cust(), "account_id": "A-1", "amount": -5, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "EB", "name": "X", "first_seen": None}}
        r = await c.post("/decide", json=bad)
        check("invalid amount 400", r.status_code == 400 and r.json().get("error") == "INVALID_FIELD", r.text)
        # seq 6 was invalid, so a valid seq 6 should still work (invalid does not take turn)
        good6 = dict(bad); good6["amount"] = 1000
        r = await c.post("/decide", json=good6)
        check("valid seq6 after invalid works", r.status_code == 200 and r.json().get("decision") == "APPROVE", r.text)
        # unknown account
        bad2 = dict(good6); bad2["seq"] = 7; bad2["account_id"] = "A-999"
        r = await c.post("/decide", json=bad2)
        check("unknown account 400", r.status_code == 400 and r.json().get("error") == "UNKNOWN_ACCOUNT", r.text)
        # unknown session
        r = await c.post("/decide", json={"session_id": "S-NOPE", "seq": 2, "type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00", "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": True})
        check("unknown session 400", r.status_code == 400 and r.json().get("error") == "UNKNOWN_SESSION", r.text)
        # unknown type
        r = await c.post("/decide", json={"session_id": "S-CARD", "seq": 99, "type": "WIZARD", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00"})
        check("unknown type 400", r.status_code == 400 and r.json().get("error") == "UNKNOWN_TYPE", r.text)

        # --- freeze + insufficient + hold capacity ---
        rules2 = [rule("R-FR-01", 10, 'If the amount is 50000 Taka or more, decline it as mule activity and freeze the account, and don\'t check any further rules.'),
                  rule("R-H-01", 20, 'If the amount is 10000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.')]
        r = await c.post("/decide", json=start("S-FREEZE", rules2, cap=1, balance=100000))
        check("freeze start ACK", r.status_code == 200, r.text)
        # 15000 -> HOLD (capacity 1)
        ev = {"session_id": "S-FREEZE", "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": cust(), "account_id": "A-1", "amount": 15000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "EB", "name": "X", "first_seen": None}}
        r = await c.post("/decide", json=ev); check("hold 1st", r.json().get("decision") == "HOLD", r.text)
        # second HOLD in same hour -> capacity exceeded -> APPROVE
        ev["seq"] = 3; ev["ts"] = "2026-12-10T22:20:00+06:00"; ev["received_at"] = "2026-12-10T22:20:00+06:00"
        r = await c.post("/decide", json=ev)
        check("hold capacity exceeded -> APPROVE", r.json().get("decision") == "APPROVE" and r.json().get("reason_codes") == ["HOLD_CAPACITY_EXCEEDED"], r.text)
        # 60000 -> DECLINE freeze
        ev["seq"] = 4; ev["amount"] = 60000; ev["ts"] = "2026-12-10T22:30:00+06:00"; ev["received_at"] = "2026-12-10T22:30:00+06:00"
        r = await c.post("/decide", json=ev)
        check("decline freeze", r.json().get("decision") == "DECLINE" and r.json().get("actions") == [{"type": "FREEZE", "account_id": "A-1"}], r.text)
        # next transfer -> ACCOUNT_FROZEN
        ev["seq"] = 5; ev["amount"] = 100; ev["ts"] = "2026-12-10T22:31:00+06:00"; ev["received_at"] = "2026-12-10T22:31:00+06:00"
        r = await c.post("/decide", json=ev)
        check("frozen decline", r.json().get("decision") == "DECLINE" and r.json().get("reason_codes") == ["ACCOUNT_FROZEN"], r.text)
        # money in to frozen still approves
        ev2 = {"session_id": "S-FREEZE", "seq": 6, "type": "SALARY_CREDIT", "ts": "2026-12-10T22:32:00+06:00", "received_at": "2026-12-10T22:32:00+06:00", "customer": cust(), "account_id": "A-1", "amount": 5000, "source": "ACME"}
        r = await c.post("/decide", json=ev2)
        check("salary to frozen approves", r.json().get("decision") == "APPROVE", r.text)
        # analyst verdict FRAUD on seq2 hold releases 15000: balance check via next event balance_after
        # balance so far: 100000 -15000 hold -15000 approve(cap exceeded) -0 decline -0 frozen +5000 salary = 75000
        # after FRAUD release +15000 => 90000. Next transfer 100 frozen still, balance_after should be 90000
        v = {"session_id": "S-FREEZE", "seq": 7, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:33:00+06:00", "received_at": "2026-12-10T22:33:00+06:00", "ref_seq": 2, "verdict": "FRAUD"}
        r = await c.post("/decide", json=v); check("verdict ACK", r.json().get("decision") == "ACK", r.text)
        ev["seq"] = 8; ev["ts"] = "2026-12-10T22:34:00+06:00"; ev["received_at"] = "2026-12-10T22:34:00+06:00"
        r = await c.post("/decide", json=ev)
        check("fraud release balance 90000", r.json().get("balance_after") == 90000, r.text)

        # --- stale: send seq3, wait gap, then seq2 late ---
        r = await c.post("/decide", json=start("S-STALE", []))
        ev = {"session_id": "S-STALE", "seq": 3, "type": "LOGIN", "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00", "customer": cust(), "device_id": "D-1", "geo": "Dhaka", "success": True}
        # send seq3 alone (no seq2) - should wait 1.5s then give up seq2 and process seq3
        r = await c.post("/decide", json=ev)
        check("ooo gap gives up missing, seq3 ACK", r.status_code == 200 and r.json().get("decision") == "ACK", r.text)
        ev2 = dict(ev); ev2["seq"] = 2; ev2["ts"] = "2026-12-10T22:01:00+06:00"; ev2["received_at"] = "2026-12-10T22:01:00+06:00"
        r = await c.post("/decide", json=ev2)
        check("late seq2 STALE_SEQ 409", r.status_code == 409 and r.json().get("error") == "STALE_SEQ", r.text)

        # --- concurrency: 10 parallel transfers of 20000 from 100000 balance, no rule ---
        r = await c.post("/decide", json=start("S-CONC", [], balance=100000))
        async def one(i):
            e = {"session_id": "S-CONC", "seq": 2+i, "type": "TRANSFER", "ts": f"2026-12-10T22:{i+1:02d}:00+06:00", "received_at": f"2026-12-10T22:{i+1:02d}:00+06:00", "customer": cust(), "account_id": "A-1", "amount": 20000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "EB", "name": "X", "first_seen": None}}
            # seq order is by ts, but concurrent send may arrive out of order - server should order them
            return await c.post("/decide", json=e)
        results = await asyncio.gather(*[one(i) for i in range(10)])
        approves = sum(1 for rr in results if rr.json().get("decision") == "APPROVE")
        declines = sum(1 for rr in results if rr.json().get("decision") == "DECLINE")
        check(f"concurrency 5 approve 5 insufficient (got {approves}/{declines})", approves == 5 and declines == 5, str([rr.json() for rr in results]))

    print(f"\nEXTRA TOTAL passed={PASS} failed={FAIL}")

if __name__ == "__main__":
    asyncio.run(main())
