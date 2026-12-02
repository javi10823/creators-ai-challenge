"""Smoke test of a running deployment, through the same door the founder will use.

    cd backend && uv run python ../scripts/smoke.py https://your-app.up.railway.app demo 'password'

It signs in, starts a real negotiation as a brand, follows the live event stream (so it also
proves the host's proxy does not buffer server-sent events), and prints what happened with
timings. It spends a few cents of model credits. Exit code 0 only if everything worked.
"""

import json
import sys
import time

import httpx


def sse(client: httpx.Client, url: str, deadline: float = 150.0):
    t0 = time.monotonic()
    with client.stream("GET", url, timeout=deadline) as r:
        r.raise_for_status()
        event = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event:
                yield time.monotonic() - t0, event, json.loads(line[6:])


def main(base: str, user: str, password: str) -> int:
    base = base.rstrip("/")
    c = httpx.Client(base_url=base, timeout=30, follow_redirects=True)

    def ok(label: str, cond: bool, extra: str = "") -> bool:
        print(f"{'OK  ' if cond else 'FAIL'} {label} {extra}")
        return bool(cond)

    good = True
    good &= ok("health", c.get("/api/health").json() == {"status": "ok"})
    good &= ok("closed without login", c.get("/api/creators").status_code == 401)
    r = c.post("/api/auth/login", json={"username": user, "password": password})
    good &= ok(
        "login",
        r.status_code == 200,
        f"(cookie secure={'secure' in r.headers.get('set-cookie', '').lower()})",
    )
    if r.status_code != 200:
        return 1
    creators = c.get("/api/creators").json()
    good &= ok("creators seeded", len(creators) == 2, str([x["name"] for x in creators]))
    lucia = next(x for x in creators if x["slug"] == "lucia-ferraro")
    sub = c.post(
        "/api/conversations",
        json={
            "creator_id": lucia["id"],
            "brand_name": "Smoke Test Skincare",
            "text": "Hi! We are Smoke Test Skincare. Our budget is $800 for a Reel and stories.",
        },
    )
    good &= ok(
        "start conversation",
        sub.status_code == 201,
        sub.text[:120] if sub.status_code != 201 else "",
    )
    if sub.status_code != 201:
        return 1
    s = sub.json()
    first, kinds, reply = None, [], None
    for t, event, data in sse(c, f"/api/inputs/{s['input_id']}/stream?after_seq={s['after_seq']}"):
        first = first if first is not None else t
        kinds.append(event)
        if event == "message":
            reply = data
        if event == "agent_error":
            print("agent error:", data)
        print(f"  {t:6.1f}s {event:14s} {str(data)[:90]}")
    good &= ok("live stream finished with done", kinds[-1:] == ["done"])
    good &= ok(
        "first event arrived promptly (no proxy buffering)",
        first is not None and first < 5,
        f"({first:.1f}s)" if first else "",
    )
    good &= ok(
        "agent replied (offer card or priced ask)",
        bool(reply and (reply.get("card") or "$" in (reply.get("content") or ""))),
        f"total={reply['card']['total']}" if reply and reply.get("card") else "",
    )
    inbox = c.get(f"/api/creators/{lucia['id']}/inbox").json()
    good &= ok(
        "shows up in the creator's inbox",
        any(i["brand_name"] == "Smoke Test Skincare" for i in inbox["items"]),
    )
    print("\nALL GOOD" if good else "\nSOMETHING FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
