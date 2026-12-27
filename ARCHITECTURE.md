# Architecture

    Browser -> /api/chat -> Genie (app/genie.py) -> /mcp -> app/core.py -> SQLite
    Any MCP client -----------------------------------^

- `core.py`: all commerce rules. Nothing bypasses it.
- `server.py`: MCP tools (Streamable HTTP, bearer token per user), REST auth/profile/cart, UI.
- `genie.py`: tool-calling loop with streaming.

## Guardrails
| Rule | Where |
|---|---|
| Confirmation id: tied to user, cart and address; 5 minutes; one use | core |
| Allergy and diet checks on search, cart and order | core |
| Chat can add restrictions, never remove them | core |
| Closed, too far (over 10 km), one restaurant per cart, max quantity 20 | core |
| Token expiry, rate limits, users only see their own orders | core, server |
| place_order only if the next user message after a preview is a clear yes | genie |

## Limits
- The server cannot prove a human agreed. Other MCP clients must ask their own user.
- Chat history and rate limits are in memory: run a single process.
- SQLite needs a persistent disk; move to Postgres if the host has none.
- The order tracker is a time-based simulator.
- `/api/eval/token` lets anyone create a throwaway user. Remove it for a real product.
