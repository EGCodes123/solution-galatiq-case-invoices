# Solution README

This is the review entry point for the implemented invoice pipeline. The original assignment brief is in [CASE.md](CASE.md).

## Demo video

LangGraph workflow walkthrough, Accounts Payable dashboard, sample invoice outcomes, and human review actions.

[Watch the demo video](https://drive.google.com/file/d/1xxy66HnmT1AQL8USjZXKQhxVEjZHs6K6/view?usp=sharing)

## Business impact

Acme does not have an invoice-parsing problem. It has a control problem. The brief says the company is losing **$2M/year**, with a **30% error rate** and **5-day** processing delays. Those losses come from three business failures:

1. Bad invoices get paid. Stock mismatches, unknown items, negative quantities, and fraud language slip through manual review.
2. Approvals stall in email chains. A VP cannot see why an invoice was flagged, what evidence was used, or what still needs a human decision.
3. Payment is disconnected from the decision. Staff re-key amounts into a banking step after the argument is already over.

The useful product is a VP operating desk. Clean, low-risk invoices should move without ceremony. Anything that can lose money or create an audit gap should stop, show the rationale, and wait for a person.

Each technical choice maps to one of those losses:

| Technical decision | Business impact |
|---|---|
| Deterministic validation before any model call | Stops the expensive mistakes that drive the 30% error rate: bad stock, unknown items, broken arithmetic, duplicates. Fraud language and paid-invoice revisions are held for a person |
| VP approval plus a bounded critique loop | Catches weak or unsupported payment decisions before money moves |
| Hold invoices over $10,000 and every non-USD invoice | Keeps high-risk payments behind a recorded human decision, which attacks leakage |
| Dashboard queue, rationale, and review actions | Replaces email-chain VP review and shortens the 5-day delay |
| Persist every run, critique, and payment result | Gives Acme an audit trail for why an invoice was paid, held, or rejected |

## How the solution addresses the pain points

The assignment does not include Acme's live ledger, so the proof below is from the provided sample set, the local SQLite inventory, and the automated test suite.

| Pain point | What the business loses today | What this solution does | Proof in this repo |
|---|---|---|---|
| 30% error rate | Invalid invoices are paid | Validation blocks stock, unknown-item, and integrity failures before payment | INV-1002 is flagged for 20 GadgetX vs 5 in stock. INV-1003 is flagged for FakeItem at 0 stock. INV-1008 and INV-1016 are flagged for unknown items. INV-1009 is flagged for a negative quantity. INV-1001, INV-1004, and INV-1006 pass. |
| $2M/year leakage | Duplicate or unreviewed payments | Duplicate invoice+vendor payments are blocked. Invoices over $10,000, foreign-currency invoices, fraud-language invoices, and revisions of paid invoices cannot auto-pay | High-value demo `INV-2004` is held for VP approval. `INV-1014` is held for FX review. Payment runs only after the gate or a human VP action. |
| 5-day delays | VP review lives in email | The dashboard shows the queue, flag rationale, agent decision, and critique in one place | The Accounts Payable dashboard lets a VP search the queue, approve or reject held invoices, and record a vendor information request. |
| Missing invoice data | Staff chase vendors ad hoc | Recoverable missing fields produce a vendor email draft | `data/demo/invoice_missing_vendor.json` drafts the request. The dashboard can record the send locally. |
| Weak audit trail | Hard to explain why an invoice was paid or rejected | Every run stores validation, rationale, critique, and payment result | `--trace` and the dashboard show the same persisted run from `payments.db`. |

The $2M, 30%, and 5-day figures are Acme's current-state numbers from the brief. This solution shows the control points that would attack those losses: stop bad invoices, shorten VP review, and keep payment behind a recorded decision.

## Requirements addressed

| Criterion | How this solution addresses it |
|---|---|
| Functionality | An invoice can be processed from the CLI or dashboard through ingest, validate, approve/critique or vendor follow-up, and pay, hold, reject, or needs-info. |
| Code Quality | The pipeline is split into agents, tools, state, and persistence. `./start --test` runs the automated suite, including validation, payment gates, FX, dashboard helpers, and self-correction. Runs are logged and stored in `payments.db`. |
| Agentic Sophistication | LangGraph orchestrates the agents. Approval, critique, and request-info use read-only tools and structured outputs. Critique can send a decision back for a second VP look. |
| Shipping Mindset | The MVP is a local working system. Payment, FX, and vendor email are simulated. Live bank APIs, a mailbox, OCR, and cloud deployment were left out. |
| Presentation | The business-impact table and pain-point table tie each control to error rate, leakage, delay, missing data, or auditability. |
| Above/Beyond | Extra formats, FX review, vendor-email drafts, human VP actions, uploads, exports, demo invoices, and self-correction tests. The submission video walks through the same desk. |
| UI/UX | The Accounts Payable dashboard shows the queue, status mix, decision rationale, critique history, and the actions a VP can actually take. |

## System design

The system processes one invoice file at a time through a local LangGraph workflow:

1. Parse and normalize invoice fields with deterministic parsers.
2. Validate against SQLite inventory and arithmetic rules.
3. If only recoverable fields are missing, draft a vendor email and hold the invoice.
4. Otherwise, if validation passed, prepare a local FX quote and run VP approval with a bounded critique loop.
5. Auto-pay only clean USD invoices at or under $10,000 that pass the deterministic gate.
6. Hold invoices over $10,000, every non-USD invoice, fraud-language invoices, and revisions of already-paid invoices for human VP review on the Streamlit dashboard.
7. After the human VP approves, call `mock_payment`.

The only loop is `approve -> critique -> approve`. The VP gets at most two looks. If critique returns `revise` and a look remains, the second approval prompt includes the previous decision and the critique issues. The VP must address that feedback and either change the decision or justify keeping it. If critique still says `revise` after the second look, payment rejects the invoice. It is not paid. If the VP tries to approve an invoice that failed validation, or approves a scrutiny invoice without applying scrutiny, the checker is forced to say `revise`, and payment still cannot happen.

Python owns parsing, stock math, arithmetic, duplicates, FX conversion, and payment authorization. The LLM owns vendor-email drafting, VP judgment, and critique. The LLM cannot invent missing vendor data, override a hard validation failure, or call `mock_payment`.

Inventory, FX, payment, and vendor-email drafting stay on disk. `inventory.db` stores stock and the local EURUSD rate. `payments.db` stores successful payments and full run history. Stock is decremented only after a successful mock payment. The assignment runtime assumes no internet for external APIs, which is why FX uses a local SQLite table.

## How to run

Python 3.11+ is required. On macOS and Linux, use `python3`. The `python` command is often missing there. `./start` and `./run` already call `python3`. On Windows, install official Python from [python.org](https://www.python.org/downloads/) and enable the `py` launcher. Do not use MSYS2, Git Bash, or Cygwin Python. Run commands from the project folder. `start.bat` and `run.bat` are the Windows launchers.

### 1. Clone the repo

```bash
git clone https://github.com/EGCodes123/solution-galatiq-case-invoices.git
cd solution-galatiq-case-invoices
```

### 2. Start the dashboard

This first run creates `.venv`, installs dependencies, and copies `.env.example` to `.env`.

macOS / Linux:

```bash
./start
```

or

```bash
python3 ui/app.py
```

Windows PowerShell or Command Prompt, from the project folder:

```bat
start.bat
```

or

```bat
py -3 ui\app.py
```

If `py` is not installed, use the official Windows `python` command, not MSYS2:

```bat
python ui\app.py
```

If `.venv` was created earlier by MSYS2, delete that folder and run `start.bat` again.

Then open [http://localhost:8501](http://localhost:8501). Leave this terminal running. The dashboard is the desk for sample invoices, uploads, flagged reviews, vendor follow-up, and completed runs.

### 3. Set your API key in `.env`

Open `.env` in the project folder and add one provider key.

Grok is the assignment default. Use this when you have an xAI key:

```bash
XAI_API_KEY=your_xai_key
LLM_MODE=live
```

`LLM_MODE=live` and `LLM_MODE=grok` both select Grok. Keys: [xAI console](https://console.x.ai).

Gemini is available for local testing. Use this when you have a Gemini key:

```bash
GEMINI_API_KEY=your_gemini_key
LLM_MODE=gemini
```

Keys: [Google AI Studio](https://aistudio.google.com/api-keys). Live approval, critique, and email drafting need a key. Tests do not.

After you save `.env`, stop the dashboard with Ctrl+C and start it again so it loads the new key.

### 4. Open a new terminal for CLI runs

Open a second terminal, `cd` into the same project folder, and run invoices from the command line. The dashboard can stay open in the first terminal.

macOS / Linux:

```bash
./run --invoice_path=data/invoices/invoice_1001.txt --trace
./run --invoice_dir=data/invoices --trace
./run --show-db
```

Windows, from the project folder:

```bat
run.bat --invoice_path=data/invoices/invoice_1001.txt --trace
run.bat --invoice_dir=data/invoices --trace
run.bat --show-db
```

or

```bat
py -3 main.py --invoice_path=data/invoices/invoice_1001.txt --trace
```

`--trace` prints the model reasoning. `--show-db` prints inventory, FX, payments, and run history.

If `.env` has `LLM_MODE=gemini`, add `--gemini` when you want that run to use Gemini even if you later switch the file back to Grok:

```bash
./run --invoice_dir=data/invoices --gemini --trace
```

On Windows:

```bat
run.bat --invoice_dir=data/invoices --gemini --trace
```

For Grok, omit `--gemini`. You can also pass `--grok` to force Grok for that run. If you call Python directly on macOS or Linux, use `python3 main.py ...` instead of `python main.py ...`. On Windows, use `py -3 main.py ...` or `python main.py ...`.

### Tests

macOS / Linux:

```bash
./start --test
```

Windows:

```bat
start.bat --test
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
├── start.bat                      One-command dashboard launcher for Windows
├── run                            Shell launcher for python3 main.py
├── run.bat                        Windows launcher for python main.py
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

The diagram below uses LangGraph conventions and also shows the tools bound to each LLM node.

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
| `critique` | Accept or revise the approval decision against the same evidence | Yes | Same four bound tools |
| `pay` | Assignment payment stage. Clean USD invoices at or under $10,000 call `mock_payment`. Invoices over $10,000, non-USD invoices, fraud-language invoices, and revisions of paid invoices are held for human review. Exact duplicates finish as `duplicate`. Rejected invoices are logged with reasoning and are not paid | No | Direct Python |

Payment is not an LLM tool. FX preparation happens inside `approve` before the model runs. It is not a separate graph node.

## Above and beyond

The assignment asked for a working local prototype. This solution also includes the pieces a VP would need to review the work:

- Submission video: [Watch the demo video](https://drive.google.com/file/d/1xxy66HnmT1AQL8USjZXKQhxVEjZHs6K6/view?usp=sharing), a LangGraph workflow walkthrough plus the Accounts Payable dashboard, sample invoice outcomes, and human review actions.
- Extra invoice formats beyond the brief's PDF and text examples: JSON, CSV, and XML.
- Foreign-currency handling with a local FX quote and a human FX hold.
- Vendor-email drafts for recoverable missing fields, with a simulated send recorded on the dashboard.
- Human VP actions for high-value and FX invoices: approve and pay, pay at the proposed rate, or reject.
- Dashboard uploads, queue search and filters, CSV export, run-evidence JSON, and email-draft download.
- Demo invoices for the paths the 20 sample files do not cover: missing vendor and over $10,000.
- Self-correction tests with mocked model responses, so the critique loop can be checked without an API key.
- Approval and critique history on the terminal trace and dashboard when the loop takes a second look.
