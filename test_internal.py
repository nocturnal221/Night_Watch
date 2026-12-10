import asyncio, httpx, sys
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
def cust(cid):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100, "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=10, trust_env=False) as c:
        rules = [{"id": "R-CF-01", "priority": 10, "enabled": True, "text": "If the payee has been confirmed as a fraudster, decline it as mule activity, and keep checking the rest."},
                 {"id": "R-H-01", "priority": 20, "enabled": True, "text": "If the amount is 20000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."}]
        start = {"session_id": "S-INT", "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
                 "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}, {"account_id": "A-2", "customer_id": "C-2", "balance": 10000}],
                            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": rules}}}
        r = await c.post("/decide", json=start); print("start", r.status_code, r.json())
        # INTERNAL transfer 20000 -> HOLD (R-H-01), A-1 reserved, A-2 not yet credited
        ev = {"session_id": "S-INT", "seq": 2, "type": "TRANSFER", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": cust("C-1"), "account_id": "A-1", "amount": 20000, "rail": "INTERNAL", "device_id": "D-1", "geo": "Dhaka", "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "Second", "first_seen": None}}
        r = await c.post("/decide", json=ev); print("internal hold", r.json())
        assert r.json()["decision"] == "HOLD" and r.json()["balance_after"] == 80000
        # verdict LEGIT -> capture, A-2 credited. Check via a small transfer from A-2: balance_after should be 10000+20000-1000=29000
        v = {"session_id": "S-INT", "seq": 3, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:11:00+06:00", "received_at": "2026-12-10T22:11:00+06:00", "ref_seq": 2, "verdict": "LEGIT"}
        r = await c.post("/decide", json=v); print("verdict legit", r.json())
        ev2 = {"session_id": "S-INT", "seq": 4, "type": "TRANSFER", "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00", "customer": cust("C-2"), "account_id": "A-2", "amount": 1000, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka", "counterparty": {"account_id": "X-9", "bank": "EB", "name": "X", "first_seen": None}}
        r = await c.post("/decide", json=ev2); print("A-2 transfer after legit", r.json())
        assert r.json()["balance_after"] == 29000, r.json()
        # FRAUD verdict on seq4 transfer to X-9 -> X-9 confirmed fraud. Next transfer to X-9 should DECLINE by R-CF-01
        v = {"session_id": "S-INT", "seq": 5, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:13:00+06:00", "received_at": "2026-12-10T22:13:00+06:00", "ref_seq": 4, "verdict": "FRAUD"}
        r = await c.post("/decide", json=v); print("verdict fraud", r.json())
        ev3 = {"session_id": "S-INT", "seq": 6, "type": "TRANSFER", "ts": "2026-12-10T22:14:00+06:00", "received_at": "2026-12-10T22:14:00+06:00", "customer": cust("C-1"), "account_id": "A-1", "amount": 1000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": {"account_id": "X-9", "bank": "EB", "name": "X", "first_seen": None}}
        r = await c.post("/decide", json=ev3); print("transfer to confirmed fraud", r.json())
        assert r.json()["decision"] == "DECLINE" and r.json()["matched_rules"] == ["R-CF-01"], r.json()
        print("INTERNAL + CONFIRMED FRAUD: ALL PASS")
asyncio.run(main())
