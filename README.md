# ResearchFlow AI

ResearchFlow AI is an advanced, production-grade LangGraph multi-agent pipeline designed for deep, autonomous business research and intelligence gathering. By coordinating four specialized agentic personas—Clarity, Research, Validator, and Synthesis—through a Directed Acyclic Graph (DAG) state machine, the system transforms vague, multi-turn conversational queries into professional, highly validated executive reports.

![ResearchFlow AI Interface](app/screenshots/app_preview.png)


---

## Key Highlights and Features

- **Interactive LLM Provider Switching (Ollama vs. Groq vs. Gemini):** Toggle dynamically at startup (or via the UI sidebar) between running a 100% offline local model (Ollama with `phi3:mini`) and lightning-fast cloud flagship APIs (Groq with `llama-3.3-70b-versatile`). No manual `.env` file editing needed.
- **AI-Driven Multi-Turn Query Condensation:** Seamlessly supports continuous conversation. Pronouns (such as *"their"*, *"it"*, or *"him"*) and follow-up context are dynamically resolved into independent, standalone research queries using history transcript analysis.
- **State Reset Leakage Protection:** Query-specific states (`attempts`, `research_data`, and validation feedback) are dynamically wiped clean on brand-new turns, preventing old report data from bleeding into new searches while maintaining conversation memory intact.
- **Iterative Human-in-the-Loop Clarification:** Ambiguous queries are identified at the boundary and returned to the user for clarification before web-search credits are consumed.
- **Self-Correcting Validator and Retry Loops:** The Validator agent audits gathered search data against the user's research request. If gaps are identified, it generates structured feedback and loops back to the Research agent for targeted search expansion (up to 3 rounds).
- **Offline Graceful Fallbacks:** Fully operational without API credentials. Every node automatically degrades to robust, deterministic mock logics if API keys are absent or configured as placeholders.

---

## Architecture and Orchestration Flow

```mermaid
flowchart TD
    %% Startup & Configuration
    START([START]) --> SELECT_PROVIDER{"Select LLM Provider\n(Interactive Startup Prompt / UI Sidebar)"}
    
    SELECT_PROVIDER -->|Choice 1| LOCAL_OLLAMA["Local Ollama\n(phi3:mini)"]
    SELECT_PROVIDER -->|Choice 2| CLOUD_GROQ["Cloud Groq\n(llama-3.3-70b-versatile)"]
    
    LOCAL_OLLAMA --> INIT_GRAPH
    CLOUD_GROQ --> INIT_GRAPH
    
    INIT_GRAPH["Initialize LangGraph\n& Checkpointer (Thread ID)"] --> INPUT_LOOP{"Query Loop"}
    
    INPUT_LOOP -->|Brand New Query| RESET_STATE["Reset Turn-Specific State\n(attempts=0, research_data=[])"]
    INPUT_LOOP -->|Clarification Response| SKIP_RESET["Skip Reset\n(Preserves ongoing turn state)"]
    
    RESET_STATE --> OPTIMIZE_QUERY
    SKIP_RESET --> OPTIMIZE_QUERY
    
    OPTIMIZE_QUERY["AI Query Condenser\n(llm_router.py)\nResolves pronouns & history\ninto standalone search terms"] --> CA
    
    %% Agent Dag Flow
    CA["Clarity Agent\n───────────────────\nEvaluates query precision\n(Real LLM or Local Fallback)"] --> CRoute{Clarity\nRouter}
    
    CRoute -->|needs_clarification| HITL["Yield to User\n(Awaiting input)"]
    HITL -->|User responds| INPUT_LOOP
    
    CRoute -->|clear| RA
    
    RA["Research Agent\n───────────────────\nTavily MCP Search\nDeduplicates results by URL\nScores confidence (0-10)\nattempts += 1"] --> RRoute{Research\nRouter}
    
    RRoute -->|confidence ≥ 6\nOR attempts ≥ 3| SA
    RRoute -->|confidence < 6\nAND attempts < 3| VA
    
    VA["Validator Agent\n───────────────────\nAudits research adequacy\nOutputs structured feedback"] --> VRoute{Validator\nRouter}
    
    VRoute -->|insufficient\nAND attempts < 3| RA
    VRoute -->|sufficient\nOR attempts ≥ 3| SA
    
    SA["Synthesis Agent\n───────────────────\nMerges research_data\nProduces professional MD report"] --> PRINT_OUTPUT["Render Report"]
    
    PRINT_OUTPUT --> INPUT_LOOP

    %% Styling Elements
    classDef agent fill:#eff8ff,stroke:#175cd3,stroke-width:2px,color:#0d2d6b
    classDef router fill:#fefcfa,stroke:#b54708,stroke-width:1.5px,color:#7a2e00
    classDef terminal fill:#f9f5ff,stroke:#7f56d9,stroke-width:2px,color:#3b1d8a
    classDef hitl fill:#fff1f0,stroke:#d92d20,stroke-width:1.5px,color:#7a0916
    classDef sys fill:#f0fdf4,stroke:#15803d,stroke-width:1.5px,color:#14532d

    class CA,RA,VA,SA agent
    class CRoute,RRoute,VRoute router
    class START,PRINT_OUTPUT terminal
    class HITL hitl
    class SELECT_PROVIDER,LOCAL_OLLAMA,CLOUD_GROQ,INIT_GRAPH,INPUT_LOOP,RESET_STATE,SKIP_RESET,OPTIMIZE_QUERY sys
```

---

## Specialized Agentic Personas

| Agent | Core Model | Key Responsibilities |
| :--- | :--- | :--- |
| **Clarity Agent** | Dynamic Model Selection | Inspects query specificity; triggers a human-in-the-loop clarification loop if missing a clear topic or subject. |
| **Research Agent** | Dynamic Model Selection | Optimizes queries for search engines, interacts with Tavily MCP, deduplicates search payloads, and self-scores result confidence. |
| **Validator Agent** | Dynamic Model Selection | Acts as a quality controller, cross-checking search payloads with the initial query to find knowledge gaps. |
| **Synthesis Agent**| Dynamic Model Selection | Combines compiled research results, processes tabular formatting, and outputs a publication-grade markdown report. |

---

## Managed State Fields

| Field Name | Type | Writer Node | Description |
| :--- | :--- | :--- | :--- |
| `messages` | `List[BaseMessage]` | *All* (Append-only) | Stores full user queries, agent outputs, and system transitions. |
| `clarity_status` | `"clear" \| "needs_clarification"` | `clarity_agent` | Decides if we can run search or must prompt for clarity. |
| `confidence_score` | `int` (0–10) | `research_agent` | Scored confidence of the gathered research data. |
| `validation_result`| `"sufficient" \| "insufficient"`| `validator_agent` | Determines if we need loopback search retries. |
| `research_data` | `List[Dict]` | `research_agent` | Accumulated payload of results (deduplicated by URL). |
| `attempts` | `int` | `research_agent` | Turn-specific loop count (circuit breaker triggers at 3). |
| `validator_feedback`| `Optional[str]` | `validator_agent` | Explicit gap feedback to redirect the subsequent search. |
| `degraded_mode` | `Optional[str]` | *Any* | Tracks API failures to trigger graceful offline behaviors. |

---

## Installation and Setup

### 1. Clone the Project
```bash
git clone <your-repository-url>
cd ResearchFlow_AI
```

### 2. Configure Your Virtual Environment
```bash
# Create Python 3.10+ Virtual Environment
python3 -m venv .venv

# Activate the Environment
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install Dependencies (runtime + test/UI tools; deployments use requirements.txt only)
pip install -r requirements-dev.txt
```

### 3. Setting Up Your Local Model (Optional)
If you would like to run 100% locally on your computer:
1. Download and install [Ollama](https://ollama.com/).
2. Pull the lightweight and powerful Phi-3 Mini model:
   ```bash
   ollama pull phi3:mini
   ```
3. Keep the Ollama background service running.

### 4. Create Your `.env` File
Copy the committed template and fill in the keys you have:
```bash
cp .env.example .env
```
`.env.example` documents every variable: the provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`), `TAVILY_API_KEY`, the optional `LLM_PROVIDER`, `OLLAMA_MODEL` and `GROQ_MODEL` overrides, and `DATABASE_URL`. For a local Ollama setup, for example:
```ini
LLM_PROVIDER=ollama
OLLAMA_MODEL=phi3:mini
GROQ_API_KEY=gsk_...
TAVILY_API_KEY=tvly-...
```
`.env` is gitignored and never deployed. It is loaded from the project root by `app/settings.py`, whatever directory you start the app from, and variables already set in your shell take precedence.

*Note: Any key left empty, as a `your_...` template or set to `"placeholder"` automatically triggers graceful mock fallbacks, so an unedited copy of the template runs the graph fully offline. The API logs a warning at startup for each missing or inconsistent setting.*

---

## Running the Application

ResearchFlow AI ships with three interfaces: the web app (deployable to Vercel), a Streamlit UI and a terminal CLI.

### Option A — Web App (React + FastAPI, deployable to Vercel)

The web UI lives in `web/` (Vite + React + TypeScript + Tailwind). It talks to a FastAPI layer (`app/server/`, exposed by `api/index.py`) that streams each agent's progress over Server-Sent Events.

Run it locally with two terminals (requires Node 20+):

```bash
# Terminal 1 — API on http://127.0.0.1:8000
.venv/bin/uvicorn api.index:app --reload --port 8000

# Terminal 2 — UI on http://localhost:5173 (proxies /api to the API)
npm install
npm run dev
```

- **Provider picker** — lists only providers whose API keys are configured; with none, the app runs as an offline demo on mock data.
- **Live pipeline** — each agent is shown as running, complete, or skipped while the run streams.
- **Clarification turns** — vague questions get a clarifying question; the answer continues the same thread.
- **Reports** — rendered markdown, collapsible sources, and a copy button.

Frontend checks: `npm test` (Vitest), `npm run typecheck`, `npm run build`.

#### Deploying to Vercel

1. Import the repository in Vercel. `vercel.json` already configures the Vite build (`dist/`) and the Python function `api/index.py`, and routes `/api/*` to it.
2. Add a Postgres database from the Vercel Marketplace (Neon or Supabase) and make sure `DATABASE_URL` is set. Use the **pooled** connection string. Conversation state lives there, because each request can run on a different instance (ADR-007). Without it, research requests on Vercel fail with 503.
3. Under **Project Settings → Environment Variables**, add the variables from `.env.example` that you use: at least one provider key and `TAVILY_API_KEY`. Do not set `LLM_PROVIDER=ollama`, since Ollama is local only. With the Vercel CLI you can also pull them back for local work: `vercel env pull .env`.
4. Redeploy after changing variables, then check the function logs: the API logs one warning per missing or inconsistent setting at cold start (never the values).
5. `vercel.json` sets `maxDuration: 300` for the research function. Check that your Vercel plan allows it. `.python-version` pins the function to Python 3.12.

Research runs are rate limited (ADR-010), with counters in the Postgres database so the limits hold across instances:
- `RESEARCH_LIMIT_PER_CLIENT_PER_HOUR` (default 20) limits runs per client address.
- `RESEARCH_LIMIT_PER_DAY` (default 500) caps runs across all clients, which bounds total provider and Tavily spend.
- Over a limit, the API answers 429 with `Retry-After`. Set a limit to `0` to disable it.
- Clients are told apart by IP address: on Vercel from its edge headers, elsewhere from the connecting socket. If you host it outside Vercel behind a reverse proxy, every client shares the proxy's address and one allowance.

The endpoint still has no authentication, so anyone with the URL can use the daily budget. Add Vercel Deployment Protection if the app is not meant to be public.

### Option B — Streamlit Web UI (local)

```bash
.venv/bin/streamlit run streamlit_app.py
```

Open the URL printed in the terminal (default `http://localhost:8501`). The UI provides:

- **Sidebar provider selector** — switch between Local Ollama (`phi3:mini`) and Cloud Groq (`llama-3.3-70b`) dynamically without editing `.env`.
- **Live pipeline stage cards** — four cards (Clarity → Research → Validator → Synthesis) animate in real-time as each agent completes, showing per-agent metrics (confidence score, attempt count, validation result).
- **Research sources panel** — collapsible expander listing every deduplicated source URL with title, snippet, and relevance score.
- **Final report block** — rendered markdown report with a summary metrics row (attempts, confidence, validation, source count).
- **New Session button** — resets thread ID and all pipeline state with one click.

### Option C — Terminal CLI

```bash
.venv/bin/python main.py
```

Upon launch you will be greeted by the terminal menu to select your mode:
```text
🤖 Choose your LLM Execution Mode for this session:
   [1] Local (Ollama - phi3:mini) 🏠
   [2] Cloud API (Groq - llama-3.3-70b-versatile) ⚡

👉 Enter choice (1 or 2) [default: 1]:
```

Input your choice or hit **Enter** to default to the local model. Type `exit` or `quit` to exit.

---

## Running Tests

Ensure system performance and integration safety by running the test suite:
```bash
# Run the Python test suite offline (zero API credits consumed)
.venv/bin/python -m pytest tests/ -v

# Frontend unit tests
npm test
```

---

## Known Issues

Open issues, deployment caveats and unverified behaviour are tracked in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

---

## Architectural Design Decisions (ADRs)

Key engineering patterns and architectural choices are recorded in `.claude/commons/decisions/`:

*   **ADR-000:** Native use of `Literal` types for routing states.
*   **ADR-001:** Validator agent inherits explicit `HumanMessage` in its `invoke` chain.
*   **ADR-002:** Clarity fallback relies on proper-noun tokenization checks rather than static keyword patterns.
*   **ADR-003:** Full URL-based payload deduplication in the `research_data` collection on loopbacks.
*   **ADR-004:** Synthesis fallback dynamically synthesizes reports from `research_data` when offline.
*   **ADR-005:** Thread isolation generated as a unique `uuid4()` session to eliminate state bleed.
*   **ADR-006:** Context payloads are injected as `HumanMessage` instead of `SystemMessage` in the synthesis prompt to optimize modern chat alignments.
*   **ADR-007:** Durable Postgres checkpointer (`DATABASE_URL`) for serverless deployment; in-memory state is refused on Vercel.
*   **ADR-008:** Untrusted text is escaped before it is placed inside prompt delimiters.
*   **ADR-010:** Research runs are rate limited per client and globally, with counters shared through Postgres.

