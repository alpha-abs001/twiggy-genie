# Twiggy Genie

**AI food ordering over MCP · competition build**

A self-contained commerce backend, authenticated remote MCP server and responsive Genie web app. Includes the original 120-restaurant / 3,000-dish catalogue and all 40 evaluation intents. All orders are simulated; no payment is collected.

## Quick start (Windows)

1. Extract the ZIP. Install Python **3.11–3.13** if necessary (check `py --version`).
2. Open the extracted `twiggy-genie` folder. Double-click `start_windows.bat`, or open PowerShell in this folder and run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

3. Open **http://127.0.0.1:8000**. API docs: **http://127.0.0.1:8000/docs**. Database auto-seeds to `var/twiggy.sqlite3` on first start. Guest mode works without any key; create a real local account from the sidebar.
4. Try “order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian”, then “yes”. Try “make it two” before approval (the server refuses if this exceeds the budget), “swap the paneer for something less spicy”, “track my order”, or “order my usual”.

Linux/macOS: `./start.sh` or create a venv and run the same uvicorn command. Stop with Ctrl+C. Do not commit `var/`, `.env` or tokens.

### Optional LLM mode

Copy `.env.example` to `.env`, set `LLM_API_KEY`, `LLM_MODEL`, and (if using another OpenAI-compatible provider) `LLM_BASE_URL`. Run `python -m uvicorn app.main:app --env-file .env`. Set provider-specific token prices if you want estimated cost. The optional function-calling model extracts search hints for less structured requests; a deterministic controller validates and executes actual MCP tools. No model can directly approve, mutate safety constraints, or execute orders. Without a key the app uses a local rule-based intent parser, not a local trained LLM. The LLM integration has **not** been live-tested with a paid provider in the supplied environment. Explicit diet, allergy, budget and confirmation checks are always local.

## MCP required contract

`POST /api/eval/token` with a fresh profile returns a seven-day opaque bearer token. Default budget is ₹500 if omitted. Supported diets: `veg`, `jain`, `eggetarian`, `nonveg`. Use the returned token with every `/mcp` request.

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

PowerShell equivalent:
```powershell
$body = @{diet='veg';allergens=@('peanut');city='Bengaluru';budget=500} | ConvertTo-Json
$token = (Invoke-RestMethod -Uri http://127.0.0.1:8000/api/eval/token -Method Post -ContentType 'application/json' -Body $body).token
$headers = @{Authorization="Bearer $token";Accept='application/json, text/event-stream'}
$rpc = @{jsonrpc='2.0';id=1;method='tools/list'} | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1:8000/mcp -Method Post -ContentType 'application/json' -Headers $headers -Body $rpc
```

### External client setup

Use [MCP Inspector](https://github.com/modelcontextprotocol/inspector): run `npx @modelcontextprotocol/inspector` with Node.js installed, select Streamable HTTP, set URL `http://127.0.0.1:8000/mcp`, and supply `Authorization: Bearer <token>` in authentication/headers. Connect and list tools. The server supports the stateless JSON-response form of Streamable HTTP (2025-03-26, 2025-06-18, 2025-11-25 initialize negotiation). A limited discovery handler for newer clients is present, but full 2026 interoperability has not been verified. The original environment lacked the official SDK package and could not install it; an independent HTTP client was run successfully instead. To check the official SDK locally, `pip install mcp` then `python scripts/mcp_sdk_check.py`. This project implements the protocol directly rather than depending on an uninstalled SDK. Reference: https://modelcontextprotocol.io/specification/2025-11-25/basic/transports

| Tool | Inputs / behavior |
|---|---|
| search_restaurants | `query`, `cuisine`, `city`, `restaurant_id`, `max_price`, `min_rating`, `max_eta`, `diet`, `veg_only`, `exclude_allergens`, `min_spice`, `max_spice`, `exclude_query`, `limit` (all optional) |
| get_menu | `restaurant_id` (e.g. R001); lists dishes with eligibility and ETA |
| add_to_cart | `dish_id`, `quantity` (default 1), `mode` (add/set/remove/replace), `replace_dish_id` for atomic swap |
| view_cart | `{}` |
| preview_order | `{}`; five-minute single-use `confirmation_id` |
| place_order | `confirmation_id`, optional `high_value_confirmed` (for second approval above ₹2,000) |
| track_order | `order_id` |
| cancel_order | `order_id`; allowed before PREPARING |

For a complete real-HTTP demonstration run `python scripts/mcp_smoke.py --url http://127.0.0.1:8000`. An independent script verifies initialize, list, all eight tools, replay rejection and first SSE event.

## Features and judging coverage

| Requirement | Implementation |
|---|---|
| M1 | Sign up, login, logout, profile with address/city/coordinates, diet, allergens, budget; per-user isolation; salted scrypt and hashed bearer tokens |
| M2 | Seeded commerce API, filters, distance ETA, cart and order lifecycle; closed restaurants blocked |
| M3 | `/mcp` remote HTTP JSON-RPC, all eight tools, Pydantic input and output schemas, authenticated and expiring revision-bound confirmation |
| M4 | Natural-language requests, quantity changes, atomic swaps, clarification, preview + explicit yes, optional LLM function-calling hints |
| M5 | Transactional budget/diet/allergen/city/open-status checks, prompt-injection descriptions removed, two-step high-value approval |
| M6 | Reproducible 40-intent evaluator, metrics below |
| G1 | NDJSON streamed response and readable trace of real tool calls |
| G2 | “Order my usual” from last order (revalidates each dish) |
| G3 | SSE delivery progress in chat + order history polling |
| Bonus | Browser speech recognition and speech synthesis, basic Hinglish terms; browser support and microphone permission needed (voice not verified here) |

## Measured results

See `evidence/evaluation.json`, `evidence/evaluation-summary.txt`, `evidence/core-tests.txt`, `evidence/mcp-http-test.json` and `evidence/browser-tests.txt`, and `evidence/stream-test.json`.

| Metric | Measured |
|---|---:|
| Sample intents | 40 |
| Passed strict local expectations | 37/40 (92.5%) |
| Recorded constraint violations | 0 |
| Mean MCP calls / intent | 3.62 |
| Mean latency (local test client, includes confirmation where applicable) | 26.51 ms |
| Offline model API cost | $0.00 |
| Core test suite | 14 passed |

Three failures were kept as failures: intents 20 and 34 ask for vegetarian, tree-nut-free desserts below ₹150 in Mumbai and Hyderabad, with no open eligible matches; intent 29 asks for chicken biryani for two in Pune, with no open match within the default ₹500 budget. The app refuses safely rather than inventing dishes or exceeding the budget. Intent 6 references “Spice House 7”, which does not exist in the actual catalogue; a clarification is returned. These are project-local evaluation metrics, not the organizer's hidden-test score. The script checks sample expectation fields and verifies a subsequent explicit yes for successful previews; it is not an exhaustive model-quality benchmark. Model cost is zero because no live model was used. The browser harness renders the real HTML/CSS/JS and calls a running Uvicorn backend through Python HTTP. Direct browser navigation was blocked by the test environment; the harness buffers streamed chat and observes the first SSE event. Eight screenshots in `evidence/` show the rendered interface. An independent real-HTTP streaming test also verified incremental NDJSON tool/text events and all five SSE delivery states (see `evidence/stream-test.json`). Direct-browser verification is still recommended.

## Repeat the tests

```bash
python -m pip install pytest playwright
python -m pytest -q
python scripts/evaluate.py
# Start the app separately first, then:
python scripts/mcp_smoke.py --url http://127.0.0.1:8000
# Install Chromium for Playwright if needed: python -m playwright install chromium
# For normal browsers use direct runner (set TWIGGY_URL to the running server):
```

On Windows PowerShell: `$env:TWIGGY_URL='http://127.0.0.1:8000'; python scripts/browser_check_direct.py`. The restricted-environment harness is `scripts/browser_check.py`. To regenerate screenshots, these scripts use fresh guest sessions, not any existing account.

## Deployment and submission

Docker files are provided but container build/deployment was not executed here. Example:

```bash
docker build -t twiggy-genie .
docker run --rm -p 8000:8000 -v twiggy-data:/srv/twiggy/var twiggy-genie
```

Deploy behind HTTPS using a host with persistent storage (SQLite, one application worker). Set `MCP_ALLOWED_ORIGINS` for any trusted browser client origin. For a public evaluation deployment keep `ENABLE_EVAL_TOKEN=1` so graders can mint test tokens; for a non-evaluation deployment disable it and use account signup. Add rate limits, token rotation, HTTPS and monitoring before public production use. The web guest UI requires the evaluation token endpoint. The API is intentionally local by default. Never publish live user databases or provider keys. Group orders and live weather suggestions are not implemented.

Create the public GitHub repository after the brief unlocks, upload this source, and deploy before submitting. No public repository or hosting credentials were available in the build environment, so no repo or public URL has been created. Suggested commands after creating an empty public repo:

```bash
git init
git add .
git commit -m "Build Twiggy Genie commerce, MCP and agent"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
git push -u origin main
```

Read `ARCHITECTURE.md` for walkthrough answers and important limits. All ingredients/allergens in this build are synthetic dataset records, not restaurant-verified real-world allergy guarantees.
