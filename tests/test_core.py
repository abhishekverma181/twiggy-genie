import os
os.environ.update(DB_PATH=":memory:", DEMO_TIME="13:00")

import pytest

from app import core
from app.genie import allow_order, is_yes


def user(**profile):
    uid = core.user_for(core.eval_token())
    if profile:
        core.set_profile(uid, **profile)
    return uid


def item(name):
    return next(m["id"] for m in core.ITEMS.values() if m["name"] == name)


def test_order_flow():
    u = user()
    core.set_quantity(u, item("Masala Dosa"), 2)
    preview = core.preview_order(u)
    assert preview["total"] == 180
    order = core.place_order(u, preview["confirmation_id"])
    assert order["status"] == "placed"
    assert core.cancel_order(u, order["order_id"])["status"] == "cancelled"


def test_confirmation_single_use_and_bound_to_cart():
    u = user()
    core.set_quantity(u, item("Masala Dosa"), 1)
    cid = core.preview_order(u)["confirmation_id"]
    core.set_quantity(u, item("Masala Dosa"), 3)
    with pytest.raises(core.Refused, match="changed"):
        core.place_order(u, cid)
    cid = core.preview_order(u)["confirmation_id"]
    core.place_order(u, cid)
    with pytest.raises(core.Refused, match="already used"):
        core.place_order(u, cid)


def test_expired_confirmation():
    u = user()
    core.set_quantity(u, item("Masala Dosa"), 1)
    cid = core.preview_order(u)["confirmation_id"]
    core.q("UPDATE confirms SET expires=0 WHERE id=?", cid)
    with pytest.raises(core.Refused, match="expired"):
        core.place_order(u, cid)


def test_cross_user_access():
    a, b = user(), user()
    core.set_quantity(a, item("Masala Dosa"), 1)
    cid = core.preview_order(a)["confirmation_id"]
    with pytest.raises(core.Refused):
        core.place_order(b, cid)
    oid = core.place_order(a, cid)["order_id"]
    for fn in (core.track_order, core.cancel_order):
        with pytest.raises(core.Refused, match="not found"):
            fn(b, oid)


def test_jain_eggetarian_allergy():
    jain = user(diet="jain")
    assert all(x["jain"] for x in core.search(jain, limit=25))
    with pytest.raises(core.Refused, match="Jain"):
        core.set_quantity(jain, item("Masala Dosa"), 1)
    egg = user(diet="eggetarian")
    assert {x["diet"] for x in core.search(egg, limit=25)} <= {"veg", "egg"}
    with pytest.raises(core.Refused, match="peanut"):
        core.set_quantity(user(allergies=["peanut"]), item("Peanut Salad"), 1)


def test_chat_cannot_relax_restrictions():
    u = user(diet="jain", allergies=["dairy"])
    with pytest.raises(core.Refused):
        core.add_restrictions(u, diet="any")
    assert core.add_restrictions(u, allergies=["peanut"])["allergies"] == ["dairy", "peanut"]


def test_closed_restaurant_and_distance():
    with pytest.raises(core.Refused, match="closed"):
        core.set_quantity(user(), item("Paneer Roll"), 1)  # opens 18:00
    with pytest.raises(core.Refused, match="km away"):
        core.set_quantity(user(), item("Dal Tadka"), 1)


def test_one_restaurant_and_quantity_limit():
    u = user()
    core.set_quantity(u, item("Masala Dosa"), 1)
    with pytest.raises(core.Refused, match="another restaurant"):
        core.set_quantity(u, item("Veg Biryani"), 1)
    with pytest.raises(core.Refused, match="Quantity"):
        core.set_quantity(u, item("Masala Dosa"), 99)


def test_token_expiry_and_rate_limit():
    token = core.eval_token()
    core.q("UPDATE tokens SET expires=0")
    assert core.user_for(token) is None
    with pytest.raises(core.Refused, match="Too many"):
        for _ in range(5):
            core.rate_limit("t", limit=3)


def test_yes_gate():
    assert is_yes("Yes!") and is_yes("haan kar do") and is_yes("yes, place the order")
    assert not is_yes("yes but make it two") and not is_yes("no") and not is_yes("ok what else")
    assert allow_order("c1", "c1", "yes")
    assert not allow_order(None, "c1", "yes")
    assert not allow_order("c1", "c2", "yes")
