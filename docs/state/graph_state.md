# LangGraph shared state

Status: approved from plan. Edit this file before changing `models/models.py`.

Agents communicate only through this state. Conditional edges read `validation.passed`, `validation.needs_info`, `critique.verdict`, `approval.decision`, and `payment.status`.

## GraphState

| Field | Type | Writer | Purpose |
|---|---|---|---|
| `run_id` | str | CLI | Correlates logs for one invoice run |
| `invoice_path` | str | CLI | Source file |
| `as_of_date` | date | CLI | Default `2026-02-01` |
| `raw_text` | str \| null | ingestion | Untrusted source text |
| `invoice` | Invoice \| null | ingestion | Normalized invoice |
| `extraction_attempts` | int | ingestion | Bounded self-correction counter |
| `validation` | ValidationReport \| null | validation | Deterministic findings |
| `info_request` | InfoRequest \| null | request_info | Draft vendor email for recoverable missing fields |
| `approval` | ApprovalDecision \| null | approval | VP decision |
| `critique` | CritiqueResult \| null | critique | Reflection result |
| `approval_attempts` | int | approval | Max 2 |
| `fx` | FxQuote \| null | approve | Conversion quote prepared before VP review |
| `payment` | PaymentResult \| null | payment | Ledger outcome |
| `final_status` | str \| null | graph | `paid`, `rejected`, `duplicate`, `held`, `needs_info`, `pending_vp_review`, `pending_vp_fx_review`, `failed` |
| `audit_events` | list[dict] | every node | Structured trail |
| `llm_traces` | list[dict] | ingestion, approval, critique | Provider, tool calls, and decision rationale for each invoice |
| `errors` | list[str] | every node | Recoverable and terminal errors |

## Invoice

Required business fields: vendor, amount/total, items with quantities, due date.

Also store: invoice number, revision, invoice date, currency, line items, subtotal, tax, shipping, payment terms, notes, source path/format, and field provenance (`parsed`, `normalized`, `llm_extracted`, `missing`).

Missing values stay null. Do not invent them.

## LineItem

`raw_item`, `item`, `quantity`, `unit_price`, `line_total`, `notes`.

## ValidationReport

`passed`, `needs_info`, `issues[]` with `code`, `severity` (`blocking` \| `warning`), `message`, optional `field`, plus `aggregated_quantities`, `computed_subtotal`, `computed_total`, `stock_snapshot`.

`needs_info` is true only when every blocking issue is a recoverable missing field such as vendor or due date. Hard failures such as unknown items, stock problems, negative quantities, arithmetic errors, fraud, or duplicates do not take this path.

## InfoRequest

`to`, `subject`, `body`, `missing_fields`. The email is drafted and stored. It is never sent automatically.

## ApprovalDecision

`decision`: `approve` \| `reject` \| `needs_human_review`  
`rationale`, `risk_flags`, `scrutiny_applied`

## CritiqueResult

`verdict`: `accept` \| `revise`  
`issues`

## FxQuote

`base_currency`, `quote_currency`, `rate`, `as_of_date`, `source`, `original_amount`, `converted_amount`, `requires_human_review`

Non-USD invoices always set `requires_human_review=true`. The quote is shown to the VP and then held for a human. The pipeline does not auto-pay foreign-currency invoices.

Invoices over 10000 USD equivalent also require extra scrutiny and are held for human VP approval on the dashboard.

## PaymentResult

`status`: `paid` \| `skipped` \| `duplicate` \| `failed` \| `held`  
`vendor`, `amount`, `currency`, `detail`
