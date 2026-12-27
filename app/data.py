"""Loads the two JSON files. If your field names differ, change ONLY this file."""
import json
import os
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).parent.parent / "data"))


def _restaurant(r):
    return {"id": str(r["id"]), "name": r["name"], "area": r.get("area", ""),
            "lat": float(r["lat"]), "lon": float(r["lon"]),
            "open": r["open_time"], "close": r["close_time"],
            "prep": int(r.get("prep_minutes", 20))}


def _item(m):
    al = m.get("allergens")
    return {"id": str(m["id"]), "restaurant_id": str(m["restaurant_id"]), "name": m["name"],
            "price": float(m["price"]), "diet": m.get("diet", "unknown").lower(),
            "jain": bool(m.get("jain", False)), "spice": int(m.get("spice", 1)),
            # None = not listed. Treated as unsafe for anyone with an allergy.
            "allergens": None if al is None else [a.lower() for a in al],
            "available": bool(m.get("available", True))}


def load():
    restaurants = [_restaurant(r) for r in json.loads((DATA_DIR / "restaurants.json").read_text())]
    items = [_item(m) for m in json.loads((DATA_DIR / "menu_items.json").read_text())]
    return {r["id"]: r for r in restaurants}, {m["id"]: m for m in items}
