# NOVA

**An AI agent that can act on your real calendar and inbox — and a safety layer that
makes that survivable.**

The agent loop, tool registry, memory and approval gate are written from scratch in
Python. No LangChain, no agent framework — so every token in the context window is one
I can account for.

`2,529 lines` · `16 modules` · `99 offline tests` · `0 agent frameworks`

<!-- Put the recording at docs/demo.gif (see docs/DEMO.md), then uncomment:
![NOVA proposing a calendar event and creating it only after the user replies yes](docs/demo.gif) -->

> Nothing reaches Google until a human types `yes`. That gate is control flow, not a prompt.

---

## The hard part isn't making an agent work. It's making it safe to hand one your accounts.

Three guarantees, each enforced in code rather than requested in a prompt — because a
prompt is a request, and an attacker only needs it granted once.

**1. The model cannot execute a write action.**
`create_event` never calls Google. It files a proposal; code renders the confirmation
line from validated fields, and only a literal `yes` runs it.

> In testing, the model's own chat reply got the year wrong while the code-written
> approval line was correct — which is precisely why the model is not in that path.

**2. The model never chooses whose data it touches.**
`chat_id` arrives from the transport and overwrites anything the model supplies. Every
query is scoped by it in SQL, not in application logic.

> The model is an untrusted input, not a trusted principal.

**3. It reads your email, so assume it gets hijacked.**
Third-party content is labelled untrusted, there is no send-email code path anywhere in
the codebase, and anything an injected instruction could trigger still needs your `yes`.

> A planted instruction in a test email was ignored — but the control is the gate, not
> the label.

---

## What it can do

| Ask NOVA… | What happens |
|---|---|
| "What's the latest news on the IPL?" | searches the web (DuckDuckGo) |
| "I'm preparing for AI engineer interviews." | decides on its own to save that fact, and remembers it after restarts |
| "What do I have tomorrow?" | reads your Google Calendar |
| "Add gym tomorrow at 7am" | **proposes** the event. Nothing is created until you reply `yes` |
| "Any unread emails from today?" | searches Gmail and reads emails |
| "Draft a reply saying I'll be late" | saves a draft in Gmail. It never sends |

Telegram commands: `/connect` links a Google account and `/disconnect` unlinks it,
`/memories` lists stored facts, `/forget <n>` deletes one, `/reset` clears the conversation.

## How it works

```mermaid
flowchart TD
    U["<b>You</b><br/>Telegram · terminal · HTTP"]
    F["<b>bot.py</b> · <b>webapp.py</b><br/>recent history · identity · approvals"]
    A["<b>agent.py</b> — the agent loop<br/>36 lines, comments included"]
    G["<b>Groq</b> · gpt-oss-120b<br/>stateless: sees only what we send"]
    R["<b>tools.py</b> — the registry<br/>run_tool injects the real chat_id"]
    M["<b>memory.py</b><br/>SQLite facts"]
    W["<b>ddgs</b><br/>web search"]
    C["<b>gcal.py</b> · <b>gmail.py</b><br/>Calendar · read · draft"]
    O["<b>google_auth.py</b><br/>one OAuth token per chat"]
    P["<b>approvals.py</b><br/>holds the write action"]
    H(["Human types <b>yes</b>"])
    X(["Claude Code · any MCP client"])
    MCP["<b>mcp_server.py</b><br/>the same registry, 82 lines"]

    U --> F
    X --> MCP --> R
    F -- "chat_id comes from the transport,<br/>never from the model" --> A
    A -- "history + tool menu" --> G
    G -. "text, or a request to call a tool" .-> A
    A --> R
    R --> M
    R --> W
    R -- "reads go straight through" --> C
    R -- "writes only <b>propose</b>" --> P
    C --> O
    P -.-> H
    H == "the only path to a write" ==> C

    classDef you fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
    classDef core fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef plain fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    classDef gate fill:#fff7ed,stroke:#ea580c,color:#431407
    class U you
    class A,R core
    class F,G,M,W,C,O,X,MCP plain
    class P,H gate
```

- **The agent loop** (`agent.py`): send the conversation plus a menu of tools. While the
  model asks for tool calls, run them and feed the results back — capped at 5 round trips
  so a looping model cannot burn the quota.
- **The tool registry** (`tools.py`): each tool is a Python function plus a JSON schema in
  one dictionary. `run_tool` injects the real `chat_id` here. Adding a tool never touches
  the loop.
- **Memory:** short-term is the per-chat history, trimmed to 20 messages. Long-term is
  facts in SQLite, saved by the model itself via `remember_fact` and loaded into the
  system prompt every message.
- **Identity:** on Telegram it comes from the transport; on the web from a server-side
  session cookie, keyed to Google's `sub` claim rather than an email address (emails get
  reassigned). Neither can be set by the model or by a request body.
- **MCP** (`mcp_server.py`): the same registry exposed as an MCP server, so Claude Code or
  any MCP client can use NOVA's tools.

### The loop itself

Two things to notice: the approval check happens **before** the model is given the
message at all, and the round-trip counter fails closed rather than open.

```mermaid
flowchart TD
    S(["a message arrives"]) --> AP{"approval<br/>pending?"}
    AP -- yes --> CODE["<b>code</b> decides — not the model.<br/>Only a literal 'yes' runs it"]
    CODE --> OUT(["reply"])
    AP -- no --> CALL["send history + tool menu"]
    CALL --> TC{"tools<br/>requested?"}
    TC -- no --> OUT
    TC -- yes --> CAP{"round trip<br/>&lt; 5?"}
    CAP -- no --> STOP(["give up — fails closed"])
    CAP -- yes --> RUN["run each tool, append<br/>results as role: tool"]
    RUN -- "the loop" --> CALL

    classDef gate fill:#fff7ed,stroke:#ea580c,color:#431407
    classDef core fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef plain fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    classDef stop fill:#fef2f2,stroke:#dc2626,color:#450a0a
    class AP,CODE gate
    class CALL,RUN,TC,CAP core
    class S,OUT plain
    class STOP stop
```

### What a single question actually costs

Real output. "What's on my calendar tomorrow?" — the model works out it needs today's
date before it can ask for tomorrow's events, then the access rule refuses:

```
round trip 1 · 829 tokens
  ↳ get_current_time({})
    → Monday, 23 November 2026, 11:42 AM
round trip 2 · 871 tokens
  ↳ get_events({"start_date":"2026-11-24","end_date":"2026-11-24"})
    → No Google account is linked to this chat, so I cannot read the calendar or email.
round trip 3 · 899 tokens
```

Two chained tool calls, three model round trips, 2,599 tokens. The `while` loop that
drives all of it is 36 lines, comments included (`agent.py` is 155 in total, the rest
being the system prompt and a terminal chat). Everything else above is the registry and
the safety layer doing their jobs.

## Security design

- **Write actions need approval, enforced in code.** `create_event` stores a pending
  action and the bot shows a code-written description (`⚠️ Waiting for approval: …`). It
  runs only if your next message is exactly `yes`. The model takes no part in the decision.
- **Validate before asking for consent.** `create_event` checks the account exists and the
  times parse *before* proposing — never ask a human to approve something that cannot
  complete.
- **Access follows the linked account, not ownership.** Every calendar and Gmail tool acts
  as the Google account linked to the asking chat, and refuses a chat that has linked none.
  Owning the bot grants no access to anyone else's data; the owner is not special.
- **Authentication is not authorization.** Signing in on the web asks only for
  `openid email profile`. Calendar and Gmail are a separate, later consent — which is both
  least privilege and the only workable answer to Google's restricted-scope rules.
- **Least privilege:** `gmail.readonly` to read; drafts are never sent (no send code path
  exists). Calendar scope is limited to events.
- **Secrets never reach git:** keys live in `.env`. `credentials*.json`, `token.json` and
  `*.db` are all gitignored.

## Project layout

| File | Job |
|---|---|
| `agent.py` | the agent loop, plus a terminal chat (`python agent.py`) |
| `tools.py` | tool functions, the registry, and `run_tool` |
| `bot.py` | Telegram front end: polling, per-chat history, commands, approvals |
| `approvals.py` | the confirmation step for write actions |
| `memory.py` | SQLite store of facts per chat |
| `tokens.py` | SQLite store of one Google token per chat |
| `accounts.py` / `sessions.py` | web accounts and server-side session cookies |
| `google_auth.py` | OAuth: scopes, token refresh, sign-in and account-linking flows |
| `links.py` | single-use, expiring `state` values for the trip to Google |
| `webapp.py` | the HTTP API and the OAuth callback |
| `demo.py` | the chat API's conversations, isolation and rate limits |
| `gcal.py` / `gmail.py` | Google Calendar and Gmail API calls |
| `mcp_server.py` | the tools as an MCP server |
| `config.py` | loads `.env`; one required setting, the rest checked where they are used |
| `tests/` | 99 offline tests (`python -m pytest`) |
| `deploy/` | systemd service and VM guide |

## Setup

```powershell
py -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env      # then fill in the values (see comments inside)
```

**There is one required setting: a Groq API key** (free, from console.groq.com). Fill
that in and `python agent.py` works — the agent loop, web search and memory, all of it.

Everything else is optional, because each one is needed by exactly one entry point and is
checked where it is used rather than at import:

| Setting | Needed by | Without it |
|---|---|---|
| `GROQ_API_KEY` | everything | nothing runs |
| `TELEGRAM_BOT_TOKEN` | `bot.py` | `bot.py` says so and names what still works; every other entry point runs |
| `MY_CHAT_ID` | nothing | local tools get their own identity instead of sharing your Telegram chat's |
| `GOOGLE_CREDENTIALS_FILE` | calendar · Gmail | those tools report that no account is linked |
| `GOOGLE_WEB_CREDENTIALS_FILE` · `PUBLIC_BASE_URL` | `/connect`, web sign-in | the feature is simply off |

**Telegram (optional):** create a bot with @BotFather and put its token in `.env`.

**Google — calendar and Gmail (optional):** in Google Cloud Console, enable the Calendar
and Gmail APIs, set the OAuth consent screen to External / Testing and add yourself as a
test user. Create a **Desktop app** client, save its JSON as `credentials.json`, then:

```powershell
python google_auth.py             # links whoever this machine acts as
python google_auth.py 5551234     # links a specific Telegram chat id, by hand
```

Letting other people link their own account needs a second OAuth client of type **Web
application** (a Desktop client can only redirect to localhost), saved as
`credentials_web.json`, with `PUBLIC_BASE_URL` set. Without that file the feature is
simply off.

## Running

```powershell
python agent.py        # chat in the terminal - needs only the Groq key
python bot.py          # the Telegram bot, with the HTTP API beside it
python webapp.py       # the HTTP API and the OAuth callback on their own
python -m pytest       # 99 tests, no network, no real data
```

```powershell
claude mcp add nova -- D:\nova\venv\Scripts\python.exe D:\nova\mcp_server.py
```

Deployment: see [deploy/DEPLOY.md](deploy/DEPLOY.md) — a free Linux VM as a systemd service.

## Known limitations

I'd rather you read these from me than find them yourself.

- Google sign-in expires every 7 days while the Cloud app is in Testing mode, and
  `gmail.readonly` is a **restricted** scope: letting the public connect their inbox needs
  a verified app and a paid annual security assessment. Sign-in works for anyone; data
  access does not.
- Every saved fact is sent with every message. Fine for hundreds; beyond that it needs
  embeddings and top-k retrieval, plus a write path that dedups and resolves contradictions.
- Conversation history and pending approvals live in memory, so a restart clears them.
  Facts, tokens, accounts and sessions are on disk.
- Google tokens are stored as plain text. Acceptable for a single owner on a machine only
  they can reach; the column needs encrypting before strangers link accounts.
- Only one write action can wait for approval per chat, and it never expires.
- `search_web` output is not labelled untrusted, unlike email. That is an inconsistency,
  not a decision.
- `temperature` is left at the API default. For deterministic tool selection it should be
  near zero.
- There is no eval set. The unit tests prove the plumbing; nothing measures whether the
  model picks the right tool, which is the thing that will actually regress.

**What I'd fix first:** the eval set, then durable state with approval TTLs, then
encrypting the token column. In that order, because the first one is how you find out the
other two mattered.

## Why from scratch

To know exactly what is in the context window. The loop is 36 lines; a framework would
have hidden the part that matters most. In production I would use one — by choice, and
knowing what it was doing for me.
