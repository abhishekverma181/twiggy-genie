"""Commerce logic and guardrails. Every rule lives here so no client can skip it."""
import hashlib
import json
import math
import os
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from zoneinfo import ZoneInfo

from .data import load

RESTAURANTS, ITEMS = load()
MAX_KM = 10
MAX_QTY = 20
LARGE_ORDER = 2000
CONFIRM_TTL = 300
TOKEN_TTL = 30 * 86400
DIETS = {"any", "veg", "eggetarian", "jain"}

_lock = threading.RLock()
db = sqlite3.connect(os.getenv("DB_PATH", "twiggy.db"), check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, pw TEXT, name TEXT,
  lat REAL DEFAULT 12.9352, lon REAL DEFAULT 77.6245, diet TEXT DEFAULT 'any', allergies TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, user_id INTEGER, expires REAL);
CREATE TABLE IF NOT EXISTS cart(user_id INTEGER, item_id TEXT, qty INTEGER, PRIMARY KEY(user_id,item_id));
CREATE TABLE IF NOT EXISTS confirms(id TEXT PRIMARY KEY, user_id INTEGER, cart_hash TEXT, expires REAL, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user_id INTEGER, lines TEXT, total REAL,
  eta INTEGER, created REAL, cancelled INTEGER DEFAULT 0);
""")


class Refused(Exception):
    """A rule blocked the action. The message is safe to show the user."""


def q(sql, *args):
    with _lock:
        rows = db.execute(sql, args).fetchall()
        db.commit()
        return rows


# ---------- auth ----------
def _hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def issue_token(user_id, ttl=TOKEN_TTL):
    token = secrets.token_urlsafe(32)
    q("INSERT INTO tokens VALUES(?,?,?)", _sha(token), user_id, time.time() + ttl)
    return token


def signup(email, password, name=""):
    email = email.strip().lower()
    if "@" not in email or len(password) < 8:
        raise Refused("Use a valid email and a password of at least 8 characters.")
    try:
        q("INSERT INTO users(email,pw,name) VALUES(?,?,?)", email, _hash_pw(password), name)
    except sqlite3.IntegrityError:
        raise Refused("That email is already registered.")
    return issue_token(q("SELECT id FROM users WHERE email=?", email)[0]["id"])


def login(email, password):
    rows = q("SELECT * FROM users WHERE email=?", email.strip().lower())
    if rows and secrets.compare_digest(_hash_pw(password, rows[0]["pw"].split("$")[0]), rows[0]["pw"]):
        return issue_token(rows[0]["id"])
    raise Refused("Wrong email or password.")


def eval_token():
    """A fresh throwaway user, valid for one day."""
    email = f"eval-{secrets.token_hex(8)}@example.com"
    q("INSERT INTO users(email,pw,name) VALUES(?,?,?)", email, "!", "Eval user")
    return issue_token(q("SELECT id FROM users WHERE email=?", email)[0]["id"], 86400)


def user_for(token):
    rows = q("SELECT user_id FROM tokens WHERE hash=? AND expires>?", _sha(token or ""), time.time())
    return rows[0]["user_id"] if rows else None


_hits = defaultdict(deque)


def rate_limit(key, limit=120, window=60):
    now = time.time()
    with _lock:
        hits = _hits[key]
        while hits and hits[0] < now - window:
            hits.popleft()
        if len(hits) >= limit:
            raise Refused("Too many requests. Wait a minute and try again.")
        hits.append(now)


# ---------- profile ----------
def get_profile(uid):
    u = q("SELECT name,lat,lon,diet,allergies FROM users WHERE id=?", uid)[0]
    return {**dict(u), "allergies": json.loads(u["allergies"])}


def set_profile(uid, name=None, lat=None, lon=None, diet=None, allergies=None):
    p = get_profile(uid)
    if diet is not None and diet not in DIETS:
        raise Refused(f"Diet must be one of {sorted(DIETS)}.")
    if allergies is not None:
        allergies = sorted({a.strip().lower() for a in allergies if a.strip()})
    new = {k: (v if v is not None else p[k]) for k, v in
           dict(name=name, lat=lat, lon=lon, diet=diet, allergies=allergies).items()}
    q("UPDATE users SET name=?,lat=?,lon=?,diet=?,allergies=? WHERE id=?",
      new["name"], float(new["lat"]), float(new["lon"]), new["diet"], json.dumps(new["allergies"]), uid)
    return get_profile(uid)


def add_restrictions(uid, allergies=None, diet=None):
    """Chat can only make restrictions stricter. Removing them needs the profile screen."""
    p = get_profile(uid)
    rank = {"any": 0, "eggetarian": 1, "veg": 2, "jain": 3}
    if diet and rank.get(diet, -1) < rank[p["diet"]]:
        raise Refused("To relax your diet setting, use the profile screen.")
    return set_profile(uid, diet=diet, allergies=p["allergies"] + list(allergies or []))


# ---------- restaurants ----------
def now():
    t = datetime.now(ZoneInfo("Asia/Kolkata"))
    demo = os.getenv("DEMO_TIME")  # e.g. 13:00, so demos and evals work at any hour
    if demo:
        h, m = demo.split(":")
        t = t.replace(hour=int(h), minute=int(m))
    return t


def is_open(r):
    t, o, c = now().strftime("%H:%M"), r["open"], r["close"]
    if o == c:
        return True
    return o <= t < c if o < c else (t >= o or t < c)


def km(a_lat, a_lon, b_lat, b_lon):
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lon - a_lon) / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def eta(uid, r):
    p = get_profile(uid)
    d = km(p["lat"], p["lon"], r["lat"], r["lon"])
    return round(d, 1), round(r["prep"] + 5 + 4 * d)


def unsafe(profile, item, diet=None, allergies=()):
    """Return why this item breaks a restriction, or None."""
    avoid = set(profile["allergies"]) | {a.lower() for a in allergies or ()}
    if avoid:
        if item["allergens"] is None:
            return "its allergens are not listed"
        hit = avoid & set(item["allergens"])
        if hit:
            return "it contains " + ", ".join(sorted(hit))
    for d in (profile["diet"], diet):
        if d == "veg" and item["diet"] != "veg":
            return "it is not vegetarian"
        if d == "eggetarian" and item["diet"] not in ("veg", "egg"):
            return "it is not eggetarian"
        if d == "jain" and not (item["diet"] == "veg" and item["jain"]):
            return "it is not Jain"
    return None


def _view(uid, item):
    r = RESTAURANTS[item["restaurant_id"]]
    dist, minutes = eta(uid, r)
    return {"item_id": item["id"], "name": item["name"], "price": item["price"], "diet": item["diet"],
            "jain": item["jain"], "spice": item["spice"], "allergens": item["allergens"],
            "restaurant": r["name"], "restaurant_id": r["id"], "distance_km": dist, "eta_minutes": minutes}


def search(uid, query="", diet=None, exclude_allergens=None, max_price=None, max_spice=None,
           max_eta=None, limit=10):
    p, words, out = get_profile(uid), query.lower().split(), []
    for m in ITEMS.values():
        r = RESTAURANTS[m["restaurant_id"]]
        text = f"{m['name']} {r['name']} {r['area']}".lower()
        dist, minutes = eta(uid, r)
        if (not m["available"] or not is_open(r) or dist > MAX_KM
                or not all(w in text for w in words)
                or unsafe(p, m, diet, exclude_allergens)
                or (max_price is not None and m["price"] > max_price)
                or (max_spice is not None and m["spice"] > max_spice)
                or (max_eta is not None and minutes > max_eta)):
            continue
        out.append(_view(uid, m))
    return sorted(out, key=lambda x: (x["eta_minutes"], x["price"]))[:max(1, min(limit, 25))]


# ---------- cart ----------
def _check_orderable(uid, item_id):
    item = ITEMS.get(item_id)
    if not item:
        raise Refused("No such item. Search first and use the item_id from the results.")
    r = RESTAURANTS[item["restaurant_id"]]
    if not item["available"]:
        raise Refused(f"{item['name']} is not available.")
    if not is_open(r):
        raise Refused(f"{r['name']} is closed now (hours {r['open']} to {r['close']}).")
    if eta(uid, r)[0] > MAX_KM:
        raise Refused(f"{r['name']} is more than {MAX_KM} km away and cannot deliver.")
    why = unsafe(get_profile(uid), item)
    if why:
        raise Refused(f"Blocked: {item['name']} because {why}.")
    return item


def view_cart(uid):
    lines = []
    for row in q("SELECT item_id,qty FROM cart WHERE user_id=?", uid):
        m = ITEMS[row["item_id"]]
        lines.append({"item_id": m["id"], "name": m["name"], "qty": row["qty"], "price": m["price"],
                      "spice": m["spice"], "restaurant_id": m["restaurant_id"],
                      "restaurant": RESTAURANTS[m["restaurant_id"]]["name"]})
    return {"lines": lines, "total": sum(x["qty"] * x["price"] for x in lines)}


def set_quantity(uid, item_id, qty):
    """qty 0 removes the item."""
    if not 0 <= qty <= MAX_QTY:
        raise Refused(f"Quantity must be between 0 and {MAX_QTY}.")
    with _lock:
        if qty == 0:
            q("DELETE FROM cart WHERE user_id=? AND item_id=?", uid, item_id)
        else:
            item = _check_orderable(uid, item_id)
            if any(x["restaurant_id"] != item["restaurant_id"] for x in view_cart(uid)["lines"]):
                raise Refused("The cart has items from another restaurant. Clear it first (ask the user).")
            q("INSERT OR REPLACE INTO cart VALUES(?,?,?)", uid, item_id, qty)
    return view_cart(uid)


def clear_cart(uid):
    q("DELETE FROM cart WHERE user_id=?", uid)
    return view_cart(uid)


# ---------- orders ----------
def _cart_hash(uid, cart):
    p = get_profile(uid)
    return _sha(json.dumps([[(x["item_id"], x["qty"], x["price"]) for x in cart["lines"]], p["lat"], p["lon"]]))


def preview_order(uid):
    cart = view_cart(uid)
    if not cart["lines"]:
        raise Refused("The cart is empty.")
    for x in cart["lines"]:
        _check_orderable(uid, x["item_id"])
    cid = "cnf_" + secrets.token_urlsafe(12)
    q("INSERT INTO confirms(id,user_id,cart_hash,expires) VALUES(?,?,?,?)",
      cid, uid, _cart_hash(uid, cart), time.time() + CONFIRM_TTL)
    return {**cart, "confirmation_id": cid, "expires_in_seconds": CONFIRM_TTL,
            "eta_minutes": eta(uid, RESTAURANTS[cart["lines"][0]["restaurant_id"]])[1],
            "large_order": cart["total"] > LARGE_ORDER,
            "next_step": "Show the user this summary and wait for them to reply yes."}


def place_order(uid, confirmation_id):
    with _lock:
        rows = q("SELECT * FROM confirms WHERE id=? AND user_id=?", confirmation_id, uid)
        if not rows or rows[0]["used"]:
            raise Refused("Unknown or already used confirmation id. Preview the order again.")
        if rows[0]["expires"] < time.time():
            raise Refused("The confirmation expired. Preview the order again.")
        cart = view_cart(uid)
        if _cart_hash(uid, cart) != rows[0]["cart_hash"]:
            raise Refused("The cart or address changed after the preview. Preview again.")
        for x in cart["lines"]:
            _check_orderable(uid, x["item_id"])
        oid = "ord_" + secrets.token_hex(6)
        minutes = eta(uid, RESTAURANTS[cart["lines"][0]["restaurant_id"]])[1]
        q("UPDATE confirms SET used=1 WHERE id=?", confirmation_id)
        q("INSERT INTO orders(id,user_id,lines,total,eta,created) VALUES(?,?,?,?,?,?)",
          oid, uid, json.dumps(cart["lines"]), cart["total"], minutes, time.time())
        clear_cart(uid)
    return track_order(uid, oid)


def _order(uid, order_id):
    rows = q("SELECT * FROM orders WHERE id=? AND user_id=?", order_id, uid)
    if not rows:
        raise Refused("Order not found.")
    return rows[0]


def _status(o):
    if o["cancelled"]:
        return "cancelled"
    step = float(os.getenv("SIM_STEP_SECONDS", "60"))  # simulator speed
    stages = ["placed", "preparing", "out_for_delivery", "delivered"]
    return stages[min(int((time.time() - o["created"]) / step), 3)]


def track_order(uid, order_id):
    o = _order(uid, order_id)
    return {"order_id": o["id"], "status": _status(o), "total": o["total"], "eta_minutes": o["eta"],
            "lines": json.loads(o["lines"])}


def list_orders(uid):
    return [track_order(uid, r["id"]) for r in
            q("SELECT id FROM orders WHERE user_id=? ORDER BY created DESC LIMIT 10", uid)]


def cancel_order(uid, order_id):
    with _lock:
        status = _status(_order(uid, order_id))
        if status not in ("placed", "preparing"):
            raise Refused(f"Cannot cancel: the order is {status}.")
        q("UPDATE orders SET cancelled=1 WHERE id=?", order_id)
    return track_order(uid, order_id)
