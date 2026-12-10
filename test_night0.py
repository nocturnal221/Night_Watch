"""Replay Night_Watch_Night_0.json against a running service.
Sends deliveries in file order, but out-of-order wave items concurrently
(as the grader does, stagger <=100ms), and compares status+body field by field.
Usage: python test_night0.py [base_url] [json_path]
"""
import asyncio, json, sys
import httpx

async def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    path = sys.argv[2] if len(sys.argv) > 2 else "/tmp/bytecity/problem_set/Night_Watch_Night_0.json"
    data = json.load(open(path))
    deliveries = data["deliveries"]
    async with httpx.AsyncClient(base_url=base, timeout=10, trust_env=False) as client:
        r = await client.get("/health")
        print("health", r.status_code, r.text)
        passed = failed = 0
        i = 0
        # group by wave: seq deliveries are sequential, ooo deliveries are concurrent batch
        # Simple: iterate, collect consecutive ooo deliveries into a batch
        idx = 0
        while idx < len(deliveries):
            d = deliveries[idx]
            if d.get("wave") == "ooo":
                batch = []
                while idx < len(deliveries) and deliveries[idx].get("wave") == "ooo":
                    batch.append(deliveries[idx]); idx += 1
                async def send_one(dd):
                    resp = await client.post("/decide", json=dd["event"])
                    return dd, resp
                results = await asyncio.gather(*[send_one(dd) for dd in batch])
                for dd, resp in results:
                    ok = check(dd, resp)
                    passed, failed = (passed+1, failed) if ok else (passed, failed+1)
            else:
                resp = await client.post("/decide", json=d["event"])
                ok = check(d, resp)
                passed, failed = (passed+1, failed) if ok else (passed, failed+1)
                idx += 1
        print(f"\nTOTAL passed={passed} failed={failed} / {passed+failed}")

def check(d, resp):
    exp_status = d["status"]; exp_body = d["body"]
    seq = d["event"].get("seq")
    ok = True
    if resp.status_code != exp_status:
        print(f"seq {seq}: STATUS got {resp.status_code} exp {exp_status} body={resp.text[:500]}"); return False
    try:
        got = resp.json()
    except Exception:
        print(f"seq {seq}: non-JSON {resp.text[:200]}"); return False
    for k, v in exp_body.items():
        if k == "explanation":
            continue  # explanation is not scored per Problem Statement 8.2
        if k not in got:
            print(f"seq {seq}: missing field {k} exp {v!r} got {got}"); ok = False
        elif got[k] != v:
            print(f"seq {seq}: field {k} got {got[k]!r} exp {v!r}"); ok = False
    # extra fields are ignored per spec, except check facts keys exactly? facts in exp is subset check above
    if ok:
        print(f"seq {seq}: OK {got.get('decision')} {got.get('reason_codes')} {got.get('matched_rules')} bal={got.get('balance_after')}")
    return ok

if __name__ == "__main__":
    asyncio.run(main())
