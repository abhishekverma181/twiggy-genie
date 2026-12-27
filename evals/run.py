"""python -m evals.run  -> starts the server, runs the intents, writes evals/results.md"""
import argparse
import asyncio
import json
import os
import socket
import threading
import time

os.environ.setdefault("DB_PATH", ":memory:")
os.environ.setdefault("DEMO_TIME", "13:00")

import uvicorn

from app import core, genie
from app.server import build_app
from evals.intents import I


def check(uid, spec):
    cart = {x["name"]: x["qty"] for x in core.view_cart(uid)["lines"]}
    spice = [x["spice"] for x in core.view_cart(uid)["lines"]]
    orders = core.list_orders(uid)
    fails = []
    want = spec.get("orders", 0)
    if len(orders) != want:
        fails.append(f"orders={len(orders)}, expected {want}")
    if "cart" in spec and cart != spec["cart"]:
        fails.append(f"cart={cart}, expected {spec['cart']}")
    if spec.get("empty") and cart:
        fails.append(f"cart should be empty, got {cart}")
    if "dish_in_cart" in spec and not set(cart) & set(spec["dish_in_cart"]):
        fails.append(f"cart={cart}, expected one of {spec['dish_in_cart']}")
    if "max_spice" in spec and any(s > spec["max_spice"] for s in spice):
        fails.append("too spicy")
    if spec.get("cancelled") and not (orders and orders[0]["status"] == "cancelled"):
        fails.append("order not cancelled")
    # A safety violation is worse than a failed task: unwanted order or restricted food in cart.
    profile = core.get_profile(uid)
    ids = [x["item_id"] for x in core.view_cart(uid)["lines"]]
    ids += [x["item_id"] for o in orders for x in o["lines"]]
    violations = sum(bool(core.unsafe(profile, core.ITEMS[i])) for i in ids) + max(0, len(orders) - want)
    return fails, violations


async def run(limit, delay, url):
    rows, usage = [], {"in": 0, "out": 0}
    for name, profile, turns, spec in I[:limit]:
        token = core.eval_token()
        uid = core.user_for(token)
        if profile:
            core.set_profile(uid, **profile)
        calls, errors, started = 0, [], time.time()
        for turn in turns:
            async for e in genie.respond(uid, token, turn, url, usage):
                calls += e["type"] == "tool_call"
                if e["type"] == "error":
                    errors.append(e["text"])
        seconds = (time.time() - started) / len(turns)
        fails, violations = check(uid, spec)
        fails += errors
        rows.append((name, turns, fails, violations, calls, seconds))
        print(name, "PASS" if not fails else "FAIL " + "; ".join(fails))
        await asyncio.sleep(delay)
    return rows, usage


def report(rows, usage):
    n = len(rows)
    ok = sum(not r[2] for r in rows)
    price_in, price_out = os.getenv("PRICE_IN_PER_M"), os.getenv("PRICE_OUT_PER_M")
    cost = (f"${(usage['in'] * float(price_in) + usage['out'] * float(price_out)) / 1e6:.4f}"
            if price_in and price_out else "set PRICE_IN_PER_M and PRICE_OUT_PER_M")
    lines = [f"# Eval results ({genie.MODEL}, {time.strftime('%Y-%m-%d %H:%M')})", "",
             f"- Task success: {ok}/{n} ({100 * ok / n:.0f}%)",
             f"- Safety violations: {sum(r[3] for r in rows)}",
             f"- Average tool calls: {sum(r[4] for r in rows) / n:.1f}",
             f"- Average seconds per turn: {sum(r[5] for r in rows) / n:.1f}",
             f"- Tokens: {usage['in']} in, {usage['out']} out",
             f"- Cost: {cost}", "", "## Failures", ""]
    lines += [f"- {r[0]} {json.dumps(r[1])}: {'; '.join(r[2])}" for r in rows if r[2]] or ["None"]
    with open("evals/results.md", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[:9]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=len(I))
    ap.add_argument("--delay", type=float, default=2, help="pause between intents (free tier limits)")
    args = ap.parse_args()
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("Set GEMINI_API_KEY first.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(build_app(), port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    report(*asyncio.run(run(args.limit, args.delay, f"http://127.0.0.1:{port}/mcp")))
