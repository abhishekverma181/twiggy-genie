# Twiggy Genie

Food ordering with an MCP server and a Gemini chat agent. Needs Python 3.10 or newer.

## Run
    ./run.sh                 # first run creates .venv and .env
    nano .env                # paste GEMINI_API_KEY (from Google AI Studio)
    ./run.sh                 # open http://127.0.0.1:8000 and sign up
    ./run.sh test
    ./run.sh eval            # writes evals/results.md (--limit 25 for fewer)

## Use the MCP server from another client
    curl http://127.0.0.1:8000/api/eval/token
    npx @modelcontextprotocol/inspector
Choose Streamable HTTP, URL `http://127.0.0.1:8000/mcp`, header `Authorization: Bearer <token>`.

## Your own data
Replace the two files in `data/`. If field names differ, edit only `app/data.py`.
The current files are made-up sample data.

## Deploy
Build the `Dockerfile` on any host that runs containers, set `GEMINI_API_KEY` as a secret,
and attach a persistent disk at `/data`. Do not set `DEMO_TIME` if you want real opening hours.

## Recorded eval failure and fix
Fill in from your own run: intent, what happened, cause, fix, new result.
