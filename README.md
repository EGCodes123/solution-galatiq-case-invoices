# Solution README

This is the review entry point for the implemented invoice pipeline. The original assignment brief is in [CASE.md](CASE.md).

## Initial thoughts

Acme does not have an invoice-parsing problem. It has a control problem. The brief says the company is losing **$2M/year**, with a **30% error rate** and **5-day** processing delays. Those losses come from three business failures:

1. Bad invoices get paid. Stock mismatches, unknown items, negative quantities, and fraud language slip through manual review.
2. Approvals stall in email chains. A VP cannot see why an invoice was flagged, what evidence was used, or what still needs a human decision.
3. Payment is disconnected from the decision. Staff re-key amounts into a banking step after the argument is already over.

The useful product is a VP operating desk. Clean, low-risk invoices should move without ceremony. Anything that can lose money or create an audit gap should stop, show the rationale, and wait for a person.

That is the design choice behind this solution:

- Deterministic checks catch the expensive mistakes before any model is asked for an opinion.
- The VP agent and critique loop handle judgment, including extra scrutiny above $10,000.
- The dashboard is where a human finishes the work: approve flagged invoices, reject them, inspect completed runs, and send vendor follow-ups.

## How the solution addresses the pain points

The assignment does not include Acme's live ledger, so the proof below is from the provided sample set, the local SQLite inventory, and the automated test suite.

| Pain point | What the business loses today | What this solution does | Proof in this repo |
|---|---|---|---|
| 30% error rate | Invalid invoices are paid | Validation blocks stock, unknown-item, and integrity failures before payment | INV-1002 is flagged for 20 GadgetX vs 5 in stock. INV-1003 is flagged for FakeItem at 0 stock. INV-1008 and INV-1016 are flagged for unknown items. INV-1009 is flagged for a negative quantity. INV-1001, INV-1004, and INV-1006 pass. |
| $2M/year leakage | Duplicate or unreviewed payments | Duplicate invoice+vendor payments are blocked. Invoices over $10,000 and foreign-currency invoices cannot auto-pay | High-value demo `INV-2004` is held for VP approval. `INV-1014` is held for FX review. Payment runs only after the gate or a human VP action. |
| 5-day delays | VP review lives in email | The dashboard shows the queue, flag rationale, agent decision, and critique in one place | The Accounts Payable dashboard lets a VP search the queue, approve or reject held invoices, and record a vendor information request. |
| Missing invoice data | Staff chase vendors ad hoc | Recoverable missing fields produce a vendor email draft | `data/demo/invoice_missing_vendor.json` drafts the request. The dashboard can record the send locally. |
| Weak audit trail | Hard to explain why an invoice was paid or rejected | Every run stores validation, rationale, critique, and payment result | `--trace` and the dashboard show the same persisted run from `payments.db`. |

The $2M, 30%, and 5-day figures are Acme's current-state numbers from the brief. This solution shows the control points that would attack those losses: stop bad invoices, shorten VP review, and keep payment behind a recorded decision.

## System design

The system processes one invoice file at a time through a local LangGraph workflow:

1. Parse and normalize invoice fields with deterministic parsers.
2. Validate against SQLite inventory and arithmetic rules.
3. If only recoverable fields are missing, draft a vendor email and hold the invoice.
4. Otherwise, if validation passed, prepare a local FX quote and run VP approval with a bounded critique loop.
5. Auto-pay only clean USD invoices at or under $10,000 that pass the deterministic gate.
6. Hold invoices over $10,000 and every non-USD invoice for human VP review on the Streamlit dashboard.
7. After the human VP approves, call `mock_payment`.

The only loop is `approve -> critique -> approve`. The VP gets at most two looks. If the VP tries to approve an invoice that failed validation, the checker is forced to say `revise`, and payment still cannot happen.

Python owns parsing, stock math, arithmetic, duplicates, FX conversion, and payment authorization. The LLM owns vendor-email drafting, VP judgment, and critique. The LLM cannot invent missing vendor data, override a hard validation failure, or call `mock_payment`.

Inventory, FX, payment, and vendor-email drafting stay on disk. `inventory.db` stores stock and the local EURUSD rate. `payments.db` stores successful payments and full run history. Stock is decremented only after a successful mock payment. The assignment runtime assumes no internet for external APIs, which is why FX uses a local SQLite table.

## How to run

Python 3.11+ is required. The first run creates `.venv`, installs dependencies, and copies `.env.example` to `.env`.

### API key

Add one provider key to `.env`:

```bash
XAI_API_KEY=your_xai_key
```

or

```bash
GEMINI_API_KEY=your_gemini_key
LLM_MODE=gemini
```

Grok is the assignment default. Gemini is available for local testing. Keys: [xAI console](https://console.x.ai) or [Google AI Studio](https://aistudio.google.com/api-keys). Live approval, critique, and email drafting need a key. Tests do not.

### Streamlit dashboard

macOS / Linux:

```bash
./start
```

Windows PowerShell or Command Prompt:

```bat
python ui/app.py
```

Then open [http://localhost:8501](http://localhost:8501). The dashboard is the desk for sample invoices, uploads, flagged reviews, vendor follow-up, and completed runs.

### CLI

macOS / Linux:

```bash
./run --invoice_path=data/invoices/invoice_1001.txt --trace
./run --invoice_dir=data/invoices --gemini --trace
./run --show-db
./run --show-graph
```

Windows:

```bat
python main.py --invoice_path=data/invoices/invoice_1001.txt --trace
python main.py --invoice_dir=data/invoices --gemini --trace
python main.py --show-db
python main.py --show-graph
```

Use `--gemini` when `GEMINI_API_KEY` is the configured key. `--trace` prints the model reasoning. `--show-db` prints inventory, FX, payments, and run history.

### Tests

macOS / Linux:

```bash
./start --test
```

Windows, after the first dashboard or CLI run has created `.venv`:

```bat
.venv\Scripts\python.exe -m pytest
```

## Repository layout

```text
.
├── README.md                      Solution review guide and repository landing page
├── CASE.md                        Original assignment brief
├── AGENTS.md                      Runtime and authority rules
├── main.py                        CLI
├── graph.py                       LangGraph construction, wrappers, and routing
├── db.py                          SQLite setup, queries, ledger, persisted runs, and `python3 db.py`
├── config.py                      Settings, paths, and API-key configuration
├── llm.py                         Model clients, prompt loading, and structured calls
├── bootstrap.py                   Creates .venv and installs dependencies
├── start                          One-command dashboard launcher for macOS and Linux
├── run                            Shell launcher for python3 main.py
├── requirements.txt
├── pytest.ini
├── .env.example
├── agents/                        One Python file per pipeline agent
├── models/models.py               Pydantic invoice schemas and GraphState
├── tools/                         Parsers, read-only LLM tools, mock payment, FX, reporting
├── ui/                            Streamlit Accounts Payable dashboard
├── system_prompts/                Runtime system prompts
├── docs/state/graph_state.md      Shared LangGraph state contract
├── data/
│   ├── invoices/                  Supplied sample invoices
│   └── demo/                      Extra invoices for vendor-email and high-value VP review
└── tests/
```

Generated and local-only files: `.env`, `.venv/`, `inventory.db`, `payments.db`.

## Where things live

- Prompts: `system_prompts/`
- State definitions: `models/models.py`, documented in `docs/state/graph_state.md`
- Business rules: `agents/validation.py`, plus the payment gate in `agents/payment.py`
- Persistence: `db.py` writes `inventory.db` and `payments.db`
- Graph routing: `graph.py`
- Dashboard: `ui/app.py`

## Actual graph

`python main.py --show-graph` prints the official LangGraph Mermaid from the compiled graph. The diagram below uses the same LangGraph conventions and also shows the tools bound to each LLM node.

```mermaid
flowchart TD
    __start__([__start__])
    ingest["ingest<br/>deterministic Python"]
    validate["validate<br/>deterministic Python"]
    pay["pay<br/>deterministic Python"]
    __end__([__end__])

    subgraph approve_harness[" "]
        direction LR
        approve_tools[["<b>approve tools</b><br/>get_invoice_snapshot<br/>get_validation_report<br/>get_payment_history<br/>get_fx_quote"]]
        approve["approve<br/>LLM"]
        approve_tools --- approve
    end

    subgraph request_info_harness[" "]
        direction LR
        request_info["request_info<br/>LLM"]
        request_info_tools[["<b>request_info tools</b><br/>get_invoice_snapshot<br/>get_validation_report"]]
        request_info --- request_info_tools
    end

    subgraph critique_harness[" "]
        direction LR
        critique_tools[["<b>critique tools</b><br/>get_invoice_snapshot<br/>get_validation_report<br/>get_payment_history<br/>get_fx_quote"]]
        critique["critique<br/>LLM"]
        critique_tools --- critique
    end

    __start__ --> ingest
    ingest --> validate
    validate -.->|passed| approve_harness
    validate -.->|needs_info| request_info_harness
    validate -.->|hard failure| pay
    approve_harness --> critique_harness
    critique_harness -.->|revise and attempts left| approve_harness
    critique_harness -.->|pay or reject| pay
    pay --> __end__
    request_info_harness --> __end__

    classDef llm fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a
    classDef py fill:#f3f4f6,stroke:#4b5563,color:#111827
    classDef tools fill:#ecfdf5,stroke:#047857,color:#064e3b
    classDef terminal fill:#ffffff,stroke:#6b7280,color:#111827
    class approve,critique,request_info llm
    class ingest,validate,pay py
    class approve_tools,critique_tools,request_info_tools tools
    class __start__,__end__ terminal
    style approve_harness fill:#f8fafc,stroke:#94a3b8,stroke-dasharray: 4 4
    style request_info_harness fill:#f8fafc,stroke:#94a3b8,stroke-dasharray: 4 4
    style critique_harness fill:#f8fafc,stroke:#94a3b8,stroke-dasharray: 4 4
```

Formatting rules used here:

- `__start__` and `__end__` are LangGraph entry and exit nodes
- solid arrows are fixed execution edges
- dashed arrows are conditional execution edges, labeled with the routing condition
- blue nodes are LLM steps; gray nodes are deterministic Python
- each dashed harness groups one LLM node with the tools available to it
- a harness is a drawing aid, not an extra LangGraph node
- the plain line between a node and its toolbox is an association, not an execution step
- toolboxes list available capabilities, not additional workflow nodes
- `ingest`, `validate`, and `pay` are deterministic Python and have no tools
- a bound tool is available to the model and is not necessarily invoked on every run

These bound tools are read-only. Payment, inventory updates, FX conversion, and ledger writes are direct Python operations. `mock_payment` is not available to any model.

## Nodes

| Node | Responsibility | LLM? | Tools or direct operations |
|---|---|---|---|
| `ingest` | Parse TXT/PDF/JSON/CSV/XML and normalize fields | No | Direct file parsers. Missing fields stay missing |
| `validate` | Inventory, quantity, arithmetic, duplicate, and missing-field checks | No | Direct Python and SQLite |
| `request_info` | Draft a vendor email for recoverable missing fields and hold payment | Yes | Bound: `get_invoice_snapshot`, `get_validation_report` |
| `approve` | Prepare the local FX quote, then VP approve / reject / needs_human_review | Yes | Bound: `get_invoice_snapshot`, `get_validation_report`, `get_payment_history`, `get_fx_quote` |
| `critique` | Accept or revise the approval decision | Yes | Same four bound tools |
| `pay` | Assignment payment stage. Clean USD invoices at or under $10,000 call `mock_payment`. Invoices over $10,000 and non-USD invoices are held for human review. Rejected invoices are logged with reasoning and are not paid | No | Direct Python |

Payment is not an LLM tool. FX preparation happens inside `approve` before the model runs. It is not a separate graph node.
