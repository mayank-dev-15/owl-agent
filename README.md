# 🦉 Owl Agent

**A private, local-first agentic AI.** It chats, plans, and *does* — reading and
writing files, running shell commands, searching your code and fetching web
pages — all confined to a workspace on your machine.

Bring **your own API key** for any supported provider, or run fully local with
[Ollama](https://ollama.com) / LM Studio. Keys are stored only on your machine.

```
pip install -r requirements.txt
owl-agent ui          # → http://localhost:8737
```

## What it does

| | |
|---|---|
| 🧠 **Real agent loop** | Multi-step tool use: the model calls tools, gets results, keeps going until the task is done (step limit configurable). |
| 🔧 **Local tools** | `read_file`, `write_file`, `edit_file`, `list_dir`, `search_files` (grep), `run_command` (bash), `fetch_url`. |
| 🔑 **BYO API key** | Paste keys in the Settings UI or CLI. Stored in `~/.owl-agent/config.json` (chmod 600), sent **only** to the provider you choose. |
| 🖥 **Local web UI** | Streaming chat, tool-call cards, sessions with history, image attachments (vision), markdown + code copy — zero external assets, works offline. |
| 🛡 **Sandboxed** | File tools can't escape the workspace; shell runs with cwd = workspace, hard timeouts and a catastrophic-command blocklist. |
| 🔌 **Streaming + retries** | SSE streaming for every provider, exponential-backoff retries on 429/5xx/network, human-readable error mapping (auth / billing / rate limit / bad model). |

## Supported providers

| Provider | Key needed | Notes |
|---|---|---|
| OpenAI | ✔ | `gpt-4o`, `gpt-4.1`, … |
| Anthropic | ✔ | Claude family (Messages API) |
| Google Gemini | ✔ | Gemini 2.x (Generative Language API) |
| OpenRouter | ✔ | Any model on OpenRouter |
| Groq | ✔ | Fast Llama/Mixtral inference |
| DeepSeek | ✔ | `deepseek-chat`, `deepseek-reasoner` |
| Together AI | ✔ | Open models |
| **Ollama** | ✖ | 100% local — `ollama serve` + a pulled model |
| **LM Studio** | ✖ | 100% local — start the local server |
| Mock | ✖ | Offline demo, no key & no network |

Keys are also read from env vars if present: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
`GEMINI_API_KEY`/`GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`,
`DEEPSEEK_API_KEY`, `TOGETHER_API_KEY`.

## Quick start

```bash
pip install -r requirements.txt

# 1) launch the web UI (opens your browser)
owl-agent ui                       # add --workspace /path/to/project to set the sandbox root

# 2) open Settings in the UI (or the CLI below) and paste a key
owl-agent keys set openai
owl-agent keys list
owl-agent models openai            # live model list from the provider

# 3) chat
owl-agent chat                     # terminal REPL, streaming, with tools
owl-agent run "fix the failing tests in this repo and run pytest"
```

No key handy? `owl-agent ui`, click the model pill → pick **Mock (offline demo)**
— you'll get the full UI/agent experience with a canned model.

## CLI

```
owl-agent ui [--host] [--port] [--workspace DIR] [--no-open]
owl-agent chat [--provider PID] [--model M]
owl-agent run "TASK" [--provider PID] [--model M] [--max-steps N] [--workspace DIR]
owl-agent keys set|list|remove
owl-agent models [PROVIDER]
owl-agent status
```

## How the API layer works

Every provider is adapted to one normal form (messages, tool calls, stream
events, usage), so the agent loop and UI never care which model you picked:

```
owl_agent/providers/
├── base.py            # Msg/StreamEvent/ProviderError + retrying SSE helper
├── openai_compat.py   # OpenAI, OpenRouter, Groq, DeepSeek, Together, Ollama, LM Studio
├── anthropic.py       # Messages API (content blocks, tool_use/tool_result)
├── gemini.py          # Generative Language API (functionCall/functionResponse)
├── mock.py            # offline scripted provider
└── registry.py        # providers, defaults, key metadata
```

Error handling: 401/403 → "check your key", 402 → billing, 429/5xx/network →
automatic retry with backoff *before the first token*, 404 → model-not-found.
Every error surfaces in the UI with an actionable hint.

## Safety model

- File tools resolve paths against the workspace root — `..`, absolute paths
  and symlinks out of the workspace are rejected.
- `run_command` executes with `cwd = workspace`, a per-command timeout, output
  caps, and a blocklist for destructive patterns (`rm -rf /`, fork bombs,
  disk writes, …). It can be disabled entirely in Settings.
- `fetch_url` is http/https only and can be disabled in Settings.
- The server binds `127.0.0.1` by default; use `--host 0.0.0.0` only on
  networks you trust.

## Architecture

```
owl_agent/
├── agent.py      # agent loop: stream → tool calls → execute → repeat (max_steps)
├── tools.py      # tool implementations + JSON schemas + sandboxing
├── server.py     # FastAPI: /api/chat (SSE), keys, config, sessions, models
├── session.py    # JSON session store (~/.owl-agent/sessions/)
├── config.py     # local config + key storage (chmod 600)
├── cli.py        # click CLI (ui/chat/run/keys/models/status)
└── web/          # the UI: vanilla JS/CSS, offline-capable, no build step
```

## Development

```bash
pip install -r requirements.txt
pytest            # agent loop, providers (wire-format tests via httpx mocks), tools, API
```

MIT License.
