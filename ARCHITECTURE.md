# Architecture and engineering decisions

```mermaid
flowchart LR
  Browser[Genie Web UI] -->|Bearer + NDJSON| Chat[Agent controller]
  Chat -->|Optional tool-call hints| LLM[OpenAI-compatible LLM]
  Chat -->|Same MCP JSON-RPC tools| MCP[/mcp]
  External[Inspector or MCP client] -->|Bearer + Streamable HTTP| MCP
  Browser -->|Profile / cart / orders / SSE| API[Commerce REST API]
  MCP --> Service[Commerce service]
  API --> Service
  Service -->|BEGIN IMMEDIATE| DB[(SQLite)]
  Data[Original dataset] -->|Seed| DB
  DB --> Lifecycle[Time-based simulator]
  Lifecycle --> API
```

## Components

- `app/core.py`: data seeding, scrypt account auth, token hashes, profiles, search, cart writes, previews and order lifecycle. All commerce mutations use SQLite `BEGIN IMMEDIATE`, which serializes writes and rolls back on validation failure.
- `app/protocol.py`: Pydantic tool models, typed schemas and one dispatch registry shared by the HTTP API and MCP. The agent sends JSON-RPC requests to the same ASGI MCP endpoint (in-process transport, no duplicate tool logic). External clients use a real network endpoint.
- `app/agent.py`: deterministic intent parser and controller, per-user state and optional LLM function-calling search hints. User text is not concatenated with untrusted catalogue instructions. Tool results are grounded in database records. Agent confirmation can only originate from exact approval phrases, never from a model. Confirmation is invalidated in agent state on non-approval turns. `new conversation` invalidates outstanding confirmations.
- `app/main.py`: FastAPI REST, MCP Streamable HTTP JSON response mode, NDJSON chat stream, SSE order events and static UI. SQLite persists simulator order timestamps; status is derived from elapsed time and cancellation state, not a background job.
- `app/static`: responsive HTML/CSS/JS, chat, cart controls, trace, menu exploration, order history, preferences and browser voice.
- `tests`, `scripts`, `evidence`: backend regressions, independent live HTTP check, evals and browser checks.

## Data model

`restaurants` and `dishes` retain original IDs and JSON metadata; dishes reference restaurants. `users` own profile, active session policy and monotonic cart revision. `tokens` store only SHA-256 hashes and expiration. `cart` is keyed by `(user_id,dish_id)` with positive bounded quantity. `confirmations` bind opaque high-entropy IDs to owner, revision, expiration, usage and high-value stage. `orders` store immutable cart snapshot, address, total, created timestamp and cancelled/placed base status. `chat` stores conversation state keyed by user. User IDs are never accepted from tool callers; the bearer token determines identity.

## Safety invariants

1. Every cart write and checkout re-reads current user profile, active policy, canonical dish, restaurant open state and authoritative unit prices. Diet, listed allergens, city, ETA constraints and budget are evaluated in code, not prompt text. A cart has one restaurant, and a failed replacement rolls back.
2. Search strips all restaurant description fields at the trust boundary (raw dataset is preserved). No hidden instructions can reach the model through descriptions. The optional LLM cannot invoke a mutation directly. UI uses text nodes for returned strings.
3. Preview is generated server-side with a five-minute, single-use random token. A mutation bumps the revision, invalidating any old preview. `place_order` validates ownership, expiry, unused state and exact cart revision within the same write transaction, checks constraints again, inserts order and consumes confirmation atomically. No raw price or address from the model is accepted.
4. Above ₹2,000, the first valid placement attempt sets a stage flag and returns a second-confirmation request, without inserting an order. A second call with `high_value_confirmed=true` succeeds only after that stage. The chat controller requires two explicit approval turns. An external MCP client is expected to solicit a human approval; the server cannot cryptographically prove a human typed it, only enforce the preview and second-stage contract. Profile budget is a hard limit, so oversized requests require changing the profile first.
5. Profiles are explicit account actions. Active conversation restrictions can tighten the profile; they cannot relax the profile. The simulated delivery address uses provided coordinates or the known city centre. Travel ETA uses Haversine distance × 1.25 road factor, at 24 km/h, rounded up, plus prep time. This is an approximation, not a real routing service. Price is the dataset subtotal only (no fees or taxes provided).
6. Order ownership applies to reads and cancellation. Status is PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED at configurable intervals; cancellation before preparation.

## Walkthrough questions

**Why confirmation ID lives in code:** models are not trusted state or security authorities. Server-generated single-use revision-bound IDs prevent direct, stale, replayed or cross-user commits. Approval and commit are distinct.

**Ask versus act:** vague requests, missing quantity targets, missing restaurant names and impossible requests return one clarification or safe alternative. Clear requests search and add to cart only; placing requires exact approval of preview. Policy constraints survive quantity edits. Optional LLM only enriches search hints, not approvals.

**One actual failure and fix:** the first core regression run found cancellation used two SQL parameters with a one-placeholder update. The update was corrected to include both order ID and user ID, then the suite was rerun and all 12 original tests passed; two additional tests subsequently passed for session restrictions/reset and concurrent confirmation replay. The three catalogue/budget evaluation failures are deliberately reported rather than artificially marked successful.

## Limitations and hardening

- SQLite is chosen for reproducible single-machine execution and easy Windows setup. For high traffic use Postgres, migrations, rate limits, authentication lifecycle, distributed chat locks, audit logs and persistent worker infrastructure. Do not use multiple application workers for this version's chat orchestration.
- Guest/eval token endpoint is deliberately enabled by default to meet organizer contract. Disable outside the evaluation or place behind suitable access controls. Direct bearer-token authentication is not full MCP OAuth discovery; clients supporting manually configured headers should work, but official SDK/Inspector and live provider still need local verification. Latest protocol revision is not exhaustively tested.
- Rule parser is intentionally limited; more natural language coverage needs a configured LLM and more robust structured extraction. Basic Hinglish and browser voice are partial bonus features, not fully evaluated. No actual payments, group ordering or weather integration.
- Source data's allergen tags and diet labels are assumed authoritative for the competition; real food safety would require independent ingredient and cross-contact information. Do not promise real-world allergy safety.
