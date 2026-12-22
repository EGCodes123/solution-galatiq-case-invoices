# Solution README

This is the review entry point for the implemented invoice pipeline. The same guide is the repository landing page in [README.md](README.md). The original assignment brief is in [ASSIGNMENT.md](ASSIGNMENT.md).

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

### How the solution addresses the pain points

The assignment does not include Acme's live ledger, so the proof below is from the provided sample set, the local SQLite inventory, and the automated test suite.

| Pain point | What the business loses today | What this solution does | Proof in this repo |
|---|---|---|---|
| 30% error rate | Invalid invoices are paid | Validation blocks stock, unknown-item, and integrity failures before payment | INV-1002 is flagged for 20 GadgetX vs 5 in stock. INV-1003 is flagged for FakeItem at 0 stock. INV-1008 and INV-1016 are flagged for unknown items. INV-1009 is flagged for a negative quantity. INV-1001, INV-1004, and INV-1006 pass. |
| $2M/year leakage | Duplicate or unreviewed payments | Duplicate invoice+vendor payments are blocked. Invoices over $10,000 and foreign-currency invoices cannot auto-pay | High-value demo `INV-2004` is held for VP approval. `INV-1014` is held for FX review. Payment runs only after the gate or a human VP action. |
| 5-day delays | VP review lives in email | The dashboard shows the queue, flag rationale, agent decision, and critique in one place | `python3 ui/app.py` opens the Human Review Dashboard. A VP can search the queue, approve or reject held invoices, and record a vendor information request without leaving the run. |
| Missing invoice data | Staff chase vendors ad hoc | Recoverable missing fields produce a vendor email draft | `data/demo/invoice_missing_vendor.json` drafts the request. The dashboard can record the send locally. |
| Weak audit trail | Hard to explain why an invoice was paid or rejected | Every run stores validation, rationale, critique, and payment result | `--trace` and the dashboard show the same persisted run from `payments.db`. |

On the 20 supplied sample invoices, validation currently passes 11 files and fails 9. The failures are the planted stock, identity, and integrity problems. The automated suite checks those outcomes without live model calls. Live approval still needs a Grok or Gemini key, because the VP judgment step is a real model call.

The $2M, 30%, and 5-day figures are Acme's current-state numbers from the brief. This solution does not claim to have measured a new production error rate. It shows the control points that would attack those losses: stop bad invoices, shorten VP review, and keep payment behind a recorded decision.

## What the system does

The system processes one invoice file at a time through a local LangGraph workflow:

1. Parse and normalize invoice fields with deterministic parsers
2. Validate against SQLite inventory and arithmetic rules
3. If only recoverable fields are missing, draft a vendor email and hold the invoice
4. Otherwise, if validation passed, prepare a local FX quote and run VP approval with a bounded critique loop
5. Flag every non-USD invoice and every invoice over $10,000 for VP review
6. Auto-pay only clean USD invoices at or under $10,000 that pass the deterministic gate
7. Hold flagged invoices for human VP review on the Streamlit dashboard
8. After the human VP approves, call `mock_payment`

The system runs locally. Inventory, FX, payment, and vendor-email drafting stay on disk. No real bank, email, or FX API is called.

The assignment runtime says: assume no internet for external APIs, and simulate everything locally. That constraint is why FX uses a local SQLite table. If the task allowed external APIs, this solution would fetch a live market rate from an FX API such as Frankfurter or the ECB reference rates, then still hold the invoice for VP payment.

## Setup

```bash
python3 db.py
python3 main.py --show-db
```

The first run creates `.venv`, installs `requirements.txt`, and copies `.env.example` to `.env` if needed. `db.py` creates `inventory.db` and `payments.db` from the shared schema and seed data. The CLI and dashboard also initialize those databases if they are missing.

Edit `.env`:

```bash
# Assignment default: Grok via the xAI API
XAI_API_KEY=your_xai_key
# GROK_API_KEY=your_xai_key
XAI_MODEL=grok-3
LLM_MODE=live

# Local testing fallback when no Grok key is available
GEMINI_API_KEY=your_gemini_key
LLM_MODE=gemini
```

`python` may be unavailable on macOS. Use `python3` or `./run`.

## Run

```bash
python3 main.py --invoice_path=data/invoices/invoice_1001.txt
python3 main.py --invoice_path=data/invoices/invoice_1001.txt --grok --trace
python3 main.py --invoice_path=data/invoices/invoice_1001.txt --gemini --trace
python3 main.py --invoice_path=data/demo/invoice_missing_vendor.json --gemini --trace
python3 main.py --invoice_path=data/demo/invoice_high_value.json --gemini --trace
python3 main.py --invoice_dir=data/invoices --gemini --trace
python3 main.py --show-db
python3 main.py --show-graph
python3 ui/app.py
```

`--trace` prints extracted fields, validation results, model outputs, and any drafted vendor email.

To reset local history:

```bash
rm -f inventory.db payments.db
python3 db.py
```

The dashboard also has **Reset scenario** in the sidebar. Confirm the checkbox, then click the button to restore starting inventory and clear the queue.

## Test

```bash
pytest
```

The default test suite does not make paid model calls. Graph tests that would reach approval are limited to validation-reject and payment-gate cases. The request-info and FX review tests stub the model calls. Tests use isolated temporary databases.

## Repository layout

```text
.
├── README.md                      Solution review guide and repository landing page
├── SOLUTION_README.md             Same review guide
├── ASSIGNMENT.md                  Original assignment brief
├── AGENTS.md                      Runtime and authority rules
├── main.py                        CLI
├── graph.py                       LangGraph construction, wrappers, and routing
├── db.py                          SQLite setup, queries, ledger, persisted runs, and `python3 db.py`
├── config.py                      Settings, paths, and API-key configuration
├── llm.py                         Model clients, prompt loading, and structured calls
├── bootstrap.py                   Creates .venv and installs dependencies
├── run                            Shell launcher for python3 main.py
├── requirements.txt
├── pytest.ini
├── .env.example
├── agents/                        One Python file per pipeline agent
│   ├── ingestion.py
│   ├── validation.py              Deterministic business rules and the validate node
│   ├── approval.py
│   ├── critique.py
│   ├── request_info.py
│   └── payment.py                 FX prep, payment gate, rejection, and human VP review
├── models/models.py               Pydantic invoice schemas and GraphState
├── tools/
│   ├── parsers.py                 Format detection, parsing, and normalization
│   ├── agent_tools.py             Shared read-only LLM tools and access lists
│   ├── payment_api.py             Mock payment API
│   ├── fx.py                      Local FX lookup and conversion
│   └── reporting.py               CLI logs, --trace output, and --show-db snapshot
├── ui/app.py                      Streamlit Human Review Dashboard
├── ui/helpers.py                  Queue, summary, upload, and export helpers
├── system_prompts/                Runtime system prompts
│   ├── approval.md
│   ├── critique.md
│   └── request_info.md
├── docs/state/graph_state.md      Shared LangGraph state contract
├── data/
│   ├── invoices/                  Supplied sample invoices
│   ├── demo/                      Extra invoices for vendor-email and high-value VP review
│   └── generate_pdfs.py           Optional PDF regenerator from the assignment
└── tests/
```

Generated and local-only files: `.env`, `.venv/`, `inventory.db`, `payments.db`.

## Where the pieces live

- Prompts: `system_prompts/`
- State definitions: `models/models.py`, documented in `docs/state/graph_state.md`
- Business rules: `agents/validation.py`, plus the payment gate in `agents/payment.py`
- Persistence: `db.py` writes `inventory.db` and `payments.db`
- Graph routing: `graph.py`

## Actual graph

`python3 main.py --show-graph` prints the official LangGraph Mermaid from the compiled graph. The diagram below uses the same LangGraph conventions and also shows the tools bound to each LLM node.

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
- approve tools sit immediately left of `approve`
- critique tools sit immediately left of `critique`
- request_info tools sit immediately right of `request_info`
- toolboxes list available capabilities, not additional workflow nodes
- `approve` and `critique` share the same four tools
- `request_info` has two tools
- `ingest`, `validate`, and `pay` are deterministic Python and have no tools
- `pay` is the assignment payment stage: clean USD invoices at or under $10,000 call `mock_payment`, invoices over $10,000 and non-USD invoices are held for human VP review, and rejected invoices are logged with reasoning
- a bound tool is available to the model and is not necessarily invoked on every run

| LLM node | Bound tools |
|---|---|
| `approve` | `get_invoice_snapshot`, `get_validation_report`, `get_payment_history`, `get_fx_quote` |
| `critique` | `get_invoice_snapshot`, `get_validation_report`, `get_payment_history`, `get_fx_quote` |
| `request_info` | `get_invoice_snapshot`, `get_validation_report` |

These bound tools are read-only. Payment, inventory updates, FX conversion, and ledger writes are direct Python operations. `mock_payment` is not available to any model.

## Feedback loop

The only loop is `approve -> critique -> approve`. Think of it as a VP and a second checker looking at the same invoice.

1. The VP (`approve`) looks at the invoice and says `approve`, `reject`, or `needs_human_review`.
2. The checker (`critique`) reads that decision and the same evidence. The checker can say `accept` or `revise`.
3. If the checker says `revise` and this is still the first VP look, the invoice goes back to the VP. The VP now sees the checker's notes.
4. The VP gets at most two looks. After that, the checker cannot send it back again.
5. After critique, the invoice goes to `pay`. If the checker accepted a clean USD `approve` at or under $10,000, payment runs. An accepted invoice over $10,000, a foreign-currency invoice, or `needs_human_review` is held for the human VP. Any other outcome is logged as a rejection.

The loop cannot run forever. If the VP tries to approve an invoice that failed validation, the checker is forced to say `revise`.

### Examples

**Clean USD invoice, first look is good.**  
`INV-1001` is Widgets Inc. for $5,000. Validation passed. The VP says `approve`. The checker says `accept`. The invoice goes to `pay` and is paid.

**VP misses something, checker sends it back.**  
The VP says `approve` on a high-value invoice but forgets to apply extra scrutiny. The checker says `revise` with that note. The VP looks again, applies scrutiny, and either approves or rejects. The checker then accepts or, if this was already the second look, the invoice is rejected.

**VP tries to approve a bad invoice.**  
Suppose the VP says `approve` on `INV-1002`, which failed stock checks. The checker is forced to say `revise`. Even if the VP insists, payment still cannot happen because validation failed.

**Foreign-currency invoice.**  
`INV-1014` is in EUR. The VP reviews the local FX quote and says `needs_human_review`. The checker says `accept`. The invoice goes to `pay`, which holds it as `pending_vp_fx_review`. A person then pays or rejects it on the dashboard.

**High-value invoice.**  
`INV-2004` is a valid USD invoice for $11,250. Validation passes, but the amount is over $10,000, so extra scrutiny applies. After approval and critique, `pay` holds it as `pending_vp_review`. The dashboard shows the flag rationale, and the human VP approves or rejects it.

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

## State movement

Every node reads and writes one `GraphState` object:

- `ingest` writes `invoice` and `raw_text`
- `validate` writes `validation`
- `request_info` writes `info_request`, `payment`, `final_status=needs_info`
- `approve` writes `fx` from the local table, then writes `approval`
- `critique` writes `critique`
- `pay` writes `payment` and `final_status`. Paid USD invoices become `paid`. Rejected invoices become `rejected`. High-value USD invoices become `pending_vp_review`. Non-USD invoices become `pending_vp_fx_review`

Conditional edges inspect `validation.passed`, `validation.needs_info`, `approval.decision`, `critique.verdict`, and `approval_attempts`.

## Deterministic rules vs LLM judgment

Python owns:

- parsing and normalization
- inventory and stock math
- arithmetic checks
- duplicate detection
- FX conversion
- payment authorization

The LLM owns:

- vendor-email drafting for recoverable missing fields
- VP approval judgment
- critique of that judgment

The LLM cannot invent missing vendor data, override a hard validation failure, or call `mock_payment`.

## Persistence and payment safety

- `inventory.db` stores stock and the local EURUSD rate `1.0850` as of `2026-02-01`
- `payments.db` stores successful payments, invoice-run history, and full `pipeline_runs` state for the dashboard
- A previously paid invoice number + vendor is treated as a duplicate and is not paid again
- Stock is decremented only after a successful mock payment
- FX quotes come from the local SQLite table. The assignment runtime assumes no internet for external APIs
- Non-USD invoices are flagged to the VP and held for human review. They are not auto-paid
- Invoices over $10,000 USD equivalent are flagged, held, and shown on the dashboard with the rationale. The human VP approves or rejects them there
- `python3 ui/app.py` opens the Streamlit Human Review Dashboard. It is the human desk for flagged invoices, vendor follow-up, and completed runs

## UI/UX and Above/Beyond

The dashboard is an accounts-payable workspace named **Human Review Dashboard**. The header states the next task, overview metrics come from persisted runs and the payment ledger, and a short note says payments and vendor emails are simulated locally. The page is organized as add an invoice, choose an invoice, then review and act.

The queue supports search by invoice number, vendor, or filename, plus filters for all invoices, invoices that need attention, paid invoices, and rejected invoices. Each row shows vendor, amount and currency, status, due date, and source. Selection stays on the same run across reruns and filters. After processing or a human decision, the dashboard opens that invoice and switches the filter so the outcome is easy to find.

The review pane is split into Decision, Invoice details, and Activity:

- Decision explains why the invoice was paid, rejected, held, or waiting for vendor information. Blocking validation failures are separated from warnings. FX review shows the original amount, proposed rate, converted USD amount, source, and date together. Eligible invoices show the mock payment amount before approval. Rejected, failed, and duplicate invoices cannot be paid from the interface.
- Invoice details show persisted source text beside extracted fields, line items, missing fields, and field provenance. Untrusted invoice text is rendered as code. PDF review shows extracted text only.
- Activity lists the recorded audit events, including retries and human decisions, and names workflow stages that never ran. Tool-call traces stay in an optional expander.

Above/Beyond additions:

- Local upload accepts TXT, PDF, JSON, CSV, and XML, enforces a 2 MB limit, sanitizes filenames, and stores files under `output/uploads`. Processing starts only when Process is clicked. Sample scenarios remain available.
- The filtered queue can be exported as CSV with spreadsheet formula protection. The selected run can be exported as JSON evidence. An existing vendor email draft can be downloaded as text.
- Vendor follow-up shows recipient, subject, body, and missing fields. Simulated sending uses the existing backend. After a send is recorded, the dashboard shows that state and does not offer another send click.

Demonstration journey:

1. Start the dashboard with `python3 ui/app.py`.
2. Process `Clean invoice · should pay` and confirm it appears as Paid, with the USD amount added to the paid total.
3. Process `Stock shortage · should reject` and confirm the Decision tab shows the blocking stock issue and no pay action.
4. Process `Over $10,000 · needs your approval`, review the rationale, then approve or reject it. The mock payment amount is shown before approval.
5. Process `Foreign currency · needs your approval` and review the FX conversion block before paying at the proposed rate.
6. Process `Missing vendor · draft email`, download the draft, and record the simulated send. A second send is not offered after the event is recorded.
7. Search the queue, export the filtered CSV, and export the selected run as JSON.

## Assumptions and trade-offs

- As-of date defaults to `2026-02-01`
- Amounts over 10000 USD equivalent get extra scrutiny and then wait for human VP approval. They are not auto-rejected and not auto-paid
- Missing fields stay missing
- Repeated SKUs are aggregated for stock checks
- Recoverable missing fields are currently invoice number, vendor, and due date
- Hard failures such as unknown items, stock problems, negative quantities, arithmetic errors, or duplicates are rejected without a vendor email
- Fraud language is a warning. It does not by itself fail validation or send a vendor email
- INV-1009 is rejected, not held, because it also has a negative quantity and arithmetic mismatch
- None of the 20 sample invoices trigger the email path. Use `data/demo/invoice_missing_vendor.json` to test the draft
- None of the passing sample invoices exceed $10,000. Use `data/demo/invoice_high_value.json` to test the VP hold
- Vendor emails are drafted on the dashboard. Sending is simulated locally because the runtime has no internet. Nothing leaves the machine.
- FX uses a local table, currently EURUSD `1.0850` as of `2026-02-01`, because the task forbids external APIs. Without that constraint, the preferred approach would be an external FX API. The LLM does not invent or search for rates.

## Limitations

- Live approval, critique, and email drafting require a Grok or Gemini key
- There is no live mailbox integration. Vendor sends are recorded locally
- The local FX table is a fixed rate, not a live market or bank settlement rate. An external FX API would be used if the assignment allowed internet access
- Foreign-currency invoices and invoices over $10,000 are held until a human VP approves or rejects them on the dashboard
- Sample PDFs are text PDFs, not scanned images
- The dashboard does not perform OCR or display PDF page images. Uploaded PDFs are reviewed from extracted text
- Queue CSV, run JSON, and email-draft downloads are local files. They are not sent to another system
