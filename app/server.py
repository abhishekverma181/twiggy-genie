"""One process: MCP server at /mcp, REST API, and the Genie web app."""
import json
import os
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from . import core, genie

PORT = int(os.getenv("PORT", "8000"))
mcp = MCPServer("twiggy")


def _call(ctx: Context, fn, *args, **kwargs):
    header = (ctx.headers or {}).get("authorization", "")
    uid = core.user_for(header.removeprefix("Bearer "))
    if uid is None:
        return {"error": "Invalid or expired token."}
    try:
        return {"result": fn(uid, *args, **kwargs)}
    except core.Refused as e:
        return {"error": str(e)}


@mcp.tool()
def search_menu(ctx: Context, query: str = "", diet: str | None = None,
                exclude_allergens: list[str] | None = None, max_price: float | None = None,
                max_spice: int | None = None, max_eta: int | None = None) -> dict:
    """Find dishes from open restaurants that can deliver. query matches dish, restaurant or area
    (use few words, or empty for all). diet: veg, eggetarian or jain. spice is 0 to 3.
    max_eta is in minutes. The user's saved restrictions are always applied."""
    return _call(ctx, core.search, query, diet, exclude_allergens, max_price, max_spice, max_eta)


@mcp.tool()
def set_cart_quantity(ctx: Context, item_id: str, quantity: int) -> dict:
    """Set the quantity of an item in the cart (not an increment). 0 removes it."""
    return _call(ctx, core.set_quantity, item_id, quantity)


@mcp.tool()
def view_cart(ctx: Context) -> dict:
    """Show the cart."""
    return _call(ctx, core.view_cart)


@mcp.tool()
def clear_cart(ctx: Context) -> dict:
    """Empty the cart."""
    return _call(ctx, core.clear_cart)


@mcp.tool()
def preview_order(ctx: Context) -> dict:
    """Price the cart and get a confirmation_id. Does not place the order."""
    return _call(ctx, core.preview_order)


@mcp.tool()
def place_order(ctx: Context, confirmation_id: str) -> dict:
    """Place the previewed order. Only call after the user has said yes to the preview."""
    return _call(ctx, core.place_order, confirmation_id)


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> dict:
    """Get order status."""
    return _call(ctx, core.track_order, order_id)


@mcp.tool()
def list_orders(ctx: Context) -> dict:
    """List recent orders."""
    return _call(ctx, core.list_orders)


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> dict:
    """Cancel an order that is placed or preparing."""
    return _call(ctx, core.cancel_order, order_id)


@mcp.tool()
def get_profile(ctx: Context) -> dict:
    """The user's location, diet and allergies."""
    return _call(ctx, core.get_profile)


@mcp.tool()
def add_restrictions(ctx: Context, allergies: list[str] | None = None, diet: str | None = None) -> dict:
    """Save a new allergy or a stricter diet the user mentions. Allergy names: peanut, nuts,
    dairy, gluten, egg."""
    return _call(ctx, core.add_restrictions, allergies, diet)


# ---------- REST ----------
def _uid(request):
    uid = core.user_for(request.headers.get("authorization", "").removeprefix("Bearer "))
    if uid is None:
        raise PermissionError
    return uid


def api(fn):
    async def handler(request):
        try:
            body = await request.json() if request.method == "POST" else {}
            return JSONResponse(fn(request, body))
        except PermissionError:
            return JSONResponse({"error": "Please log in again."}, 401)
        except core.Refused as e:
            return JSONResponse({"error": str(e)}, 400)
        except (KeyError, ValueError, TypeError, AttributeError):
            return JSONResponse({"error": "Bad request."}, 400)
    return handler


def _auth(request, fn):
    core.rate_limit("auth:" + request.client.host, 20)
    return {"token": fn()}


def _profile(request, body):
    uid = _uid(request)
    if request.method == "POST":
        allowed = {k: body[k] for k in ("name", "lat", "lon", "diet", "allergies") if k in body}
        return core.set_profile(uid, **allowed)
    return core.get_profile(uid)


async def chat(request):
    try:
        uid = _uid(request)
        core.rate_limit(f"chat:{uid}", 20)
        message = str((await request.json())["message"])[:1000]
    except PermissionError:
        return JSONResponse({"error": "Please log in again."}, 401)
    except core.Refused as e:
        return JSONResponse({"error": str(e)}, 429)
    except (KeyError, ValueError, TypeError):
        return JSONResponse({"error": "Bad request."}, 400)
    token = request.headers["authorization"].removeprefix("Bearer ")

    async def events():
        async for event in genie.respond(uid, token, message, f"http://127.0.0.1:{PORT}/mcp"):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


async def index(request):
    return FileResponse(Path(__file__).parent.parent / "static" / "index.html")


class MCPAuth:
    """Reject /mcp requests without a valid bearer token, and rate limit them."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            token = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
            uid = core.user_for(token)
            if uid is None:
                return await JSONResponse({"error": "Invalid or missing bearer token."}, 401)(scope, receive, send)
            try:
                core.rate_limit(f"mcp:{uid}")
            except core.Refused as e:
                return await JSONResponse({"error": str(e)}, 429)(scope, receive, send)
        await self.app(scope, receive, send)


def build_app():
    # Host-header checks are off because every /mcp call already needs a bearer token.
    app = mcp.streamable_http_app(
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    app.router.routes.extend([
        Route("/", index),
        Route("/api/signup", api(lambda r, b: _auth(r, lambda: core.signup(b["email"], b["password"], b.get("name", "")))), methods=["POST"]),
        Route("/api/login", api(lambda r, b: _auth(r, lambda: core.login(b["email"], b["password"]))), methods=["POST"]),
        Route("/api/eval/token", api(lambda r, b: _auth(r, core.eval_token)), methods=["GET", "POST"]),
        Route("/api/profile", api(_profile), methods=["GET", "POST"]),
        Route("/api/cart", api(lambda r, b: core.view_cart(_uid(r)))),
        Route("/api/chat", chat, methods=["POST"]),
    ])
    return MCPAuth(app)


if __name__ == "__main__":
    uvicorn.run(build_app(), host=os.getenv("HOST", "127.0.0.1"), port=PORT)
