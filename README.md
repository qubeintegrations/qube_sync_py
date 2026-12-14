# QubeSync Python Library

A Python library for QuickBooks Desktop integration through [QuBe Sync](https://docs.qubesync.com): a client for the v2 API, webhook verification, and (for v1) a DSL for building QuickBooks XML requests.

## Features

- 🔌 **v2 API client** - Connections, workflow runs and their questions, every QuickBooks operation as a typed method (`qube.customer.create`), with retries and idempotency
- 🧩 **Integration kit** - Connections, runs and QuickBooks ids in tables of its own, with onboarding, webhooks and questions for Django, Flask and FastAPI (`qubesync.kit`), so your app keeps only its own code
- 🔌 **v1 API client (legacy)** - Connect, queue requests, handle webhooks
- 🏗️ **Intuitive Request Builder DSL** - Build QBXML requests with Python syntax
- 🔒 **Webhook security** - Built-in signature verification for webhooks
- 🚀 **Multiple syntax styles** - Context managers, fluent chaining, or Ruby-like syntax
- ✅ **Fully tested** - comprehensive tests ensuring reliability
- 📦 **Clean imports** - Simple `from qubesync import ...` syntax

## Installation

```bash
pip install qubesync
```

Or install from source:

```bash
git clone https://github.com/qubeintegrations/qube_sync_py
cd qube_sync_py
pip install -e .
```

## v2 client

`qubesync.Client` calls the [QuBe Sync v2 API](https://docs.qubesync.com). It never reads the
environment: make one from your app's settings and pass the key in.

```python
import os
from qubesync import Client, APIError

qube = Client(api_key=os.environ["QUBE_API_KEY"])
```

`Client(api_key, *, base_url="https://qubesync.com", open_timeout=5, read_timeout=30, max_retries=2, total_timeout=60, on_retry=None)`.
Every method returns the response's `data` as plain dicts and lists. Methods that take a URL take
the link QuBe Sync gave you (a webhook's or run's `links`), or a path under `/api/v2`.

### Onboarding a customer

```python
connection = qube.create_connection(
    webhook_url="https://your-app.com/webhooks/qube",  # connection.* events
    name="Acme Ltd",                                    # optional
)
save(connection["id"])
redirect_to(connection["links"]["onboarding"])  # QuBe Sync walks your customer through setup

# Later: a fresh link, or a new webhook URL
qube.regenerate_onboarding(connection["id"])
qube.update_connection(connection["id"], webhook_url="https://your-app.com/webhooks/qube2")
```

`create_connection(webhook_url=..., type="simulated")` makes a connection to a simulated
QuickBooks company file instead, connected as it's made, for testing without a Windows computer.

Also `get_connection(id)`, `list_connections()`, `delete_connection(id)`, and for a setup
without hosted onboarding `set_password(id, password=None)` and `get_qwc(id)` (the QWC file's XML).

### Starting a run and answering its question

```python
run = qube.start_run(
    connection_id,
    "push_invoice",
    {"invoice": {...}},
    reference="invoice-1042",  # your record's id; also the Idempotency-Key
    webhook_url="https://your-app.com/webhooks/qube",
)

# In your webhook handler, for a workflow_run.awaiting_input event:
prompt = event.prompt
# ...show the prompt's choices to your user, then send the one they picked:
qube.answer(event.links["decisions"], choice="use:1")
qube.answer(event.links["decisions"], choice="create", data={"name": "Acme Ltd"})

# A choice whose field is searched: look records up as your user types
matches = qube.search(event.links["search"], field="customer", q="acm")
# A rows field's record column: "<field>.<column>", with the row's key
matches = qube.search(event.links["search"], field="records.list_id", q="acm", row="customer_ref")

qube.get_run(event.links["run"])                  # or qube.get_run(connection_id, run_id)
qube.cancel_run(event.links["cancel"], reason="customer cancelled the order")
```

Also `list_runs(connection_id, reference=None, state=None, outcome=None)`,
`redeliver_run(connection_id, run_id)`, which has QuBe Sync send the run's latest event again
(after an outage longer than the webhook retries) and returns `{"run_id", "event", "revision",
"webhook_url"}` (a 409 `APIError` when it has nothing to send yet, 429 when asked again too
soon), and `run_events(connection_id, run_id, after=None, limit=None)`, which returns the whole
body (`{"data": [...], "next_after": ...}`) so you can page with `after=`.

### Typed workflow starts

`qubesync workflows` fetches your app's workflow input types (`GET /api/v2/workflows/types`) and
writes them as a Python module you check in: a start method per workflow, and per branch of its
input, whose operation bodies have the same TypedDicts and field docs as the operation methods
below.

```sh
QUBE_API_KEY=... qubesync workflows            # qube_workflows.py (or python -m qubesync workflows)
QUBE_API_KEY=... qubesync workflows --check    # in CI: exits 1 when the module is out of date
```

```python
import qube_workflows

qube_workflows.client = qube  # once, at boot

qube_workflows.add_transaction.invoice(
    connection_id,
    {
        "customer_ref": {"list_id": "80000001-1700000000"},
        "invoice_line_add": [{"item_ref": {"full_name": "Consulting"}, "amount": 100.0}],
    },
    adds=[{"kind": "customer", "add": {"name": "Acme Ltd"}}],
    reference="invoice-%s" % invoice.id,
    webhook_url="https://your-app.com/webhooks/qube",
)

# The input alone, for start or a qubesync.kit Operation's input:
qube_workflows.add_transaction.invoice_input(params, adds=adds)
```

- A workflow whose input has branches (add_transaction's `operation`, upsert's `kind`) gets one
  method per branch, named by the branch, and an input builder, `<branch>_input`: the
  discriminator is filled in and the inputs are keyword-only (required ones without defaults),
  except a workflow's one operation body (add_transaction's `params`), which every branch takes
  positionally; a workflow with two (upsert's `add` and `update`) takes both as keywords.
  `start(connection_id, input, ...)` takes any branch's input. A workflow without branches gets
  `start(connection_id, *, <inputs>, reference=, webhook_url=)` and `input(...)`. Each builder
  leaves out None values. `connection_id` may be anything with a `qube_id` (a qubesync.kit
  Connection). A name that's a Python keyword or a start's own takes a trailing underscore:
  upsert's `class` input is `class_=`, a `version` input `version_=`, a workflow or branch named
  `class` is `class_` (its builder `class_input`).
- Each start takes `reference=`, `webhook_url=`, `version=None` and `client=` (the module's
  `client` unless given), and returns the run as `start_run` does.
- Each input is a TypedDict: `AddTransactionInvoiceInput` for a branch's (`<Workflow><Branch>Input`),
  `AddTransactionInput` for any of the workflow's (`<Workflow>Input`, the union of its branches, or
  its one shape). An operation body is that operation's params TypedDict
  (`qubesync.operations.invoice.InvoiceCreateParams`) and a nested entry with branches (an `adds`
  item) a union of a TypedDict per branch. An operation newer than your qubesync is a plain
  `Dict[str, Any]`, with a warning when the served operations aren't the library's
  (`qubesync.operations.DIGEST`). A field the workflow sets itself (QuBe Sync lists them as
  `set_by_workflow`: upsert's `list_id` and `edit_sequence`) is optional in that body, which then
  gets a TypedDict of its own (`RecordPaymentPaymentBody`, `UpsertCustomerUpdateBody`), and its
  docs say a value given for it is overwritten. The module imports only qubesync and `typing`,
  runs on Python 3.8, and passes `mypy --strict`.
- QuBe Sync still checks every start: a field the operation doesn't take is a 422 at the call, its
  error's `path` the body (`input.params`) and its `message` naming the field (`unknown parameter:
  "customer_rf"`).
- `--drafts` types each workflow's draft where it has one, so you can build against a workflow
  before publishing it. The header records the digest and the flag, and `--check` fetches with the
  same flag. When QuBe Sync can't be reached or answers 5xx, `--check` warns and exits 0; a 401
  exits 1.
- `--output PATH` chooses the module; `QUBE_BASE_URL` another host (with or without `/api/v2`).
- In the integration kit, an operation's `input` can return a builder's input, typed as it
  (`def input(self) -> AddTransactionInvoiceInput`).

### Queueing an operation

Every QuickBooks operation is a method on its entity: `qube.<entity>.<action>(connection_id, params, webhook_url=...)`,
with actions `create`, `update`, `query`, `delete` and `execute`.

```python
HOOK = "https://your-app.com/webhooks/qube"  # where QuickBooks' answer goes

queued = qube.customer.create(connection_id, {
    "name": "Acme Ltd",
    "bill_address": {"addr1": "1 Main St", "city": "Austin", "state": "TX"},
}, webhook_url=HOOK)

qube.invoice.create(connection_id, {
    "customer_ref": {"full_name": "Acme Ltd"},
    "invoice_line_add": [{"item_ref": {"full_name": "Widget"}, "quantity": 2}],
}, webhook_url=HOOK)

# A query sends its params as the query string, nested filters included
qube.invoice.query(connection_id, {
    "modified_date_range_filter": {"from_modified_date": "2026-10-01"},
    "max_returned": 100,
}, webhook_url=HOOK)

qube.txn_void.execute(connection_id, {"txn_id": "1A2B-1234567890", "txn_void_type": "Invoice"}, webhook_url=HOOK)
qube.class_.query(connection_id, webhook_url=HOOK)  # `class` is `class_`

# qbXML as written
qube.queue_qbxml(connection_id, request_xml, webhook_url=HOOK)
```

Each method sends an Idempotency-Key (`idempotency_key=`, or a UUID made for the call and
reused on its retries) and returns the queued request. A query QuickBooks answers in pages
still makes one call: the pages come to `webhook_url`, one webhook each. An entity's module is
imported the first time you use it (`qube.customer`), so the other 123 cost nothing.

The params are `TypedDict`s with every field's description, in `qubesync.operations.<entity>`
(`from qubesync.operations.invoice import InvoiceCreateParams`) and, for the nested types
entities share, `qubesync.operations._types` (`Ref`, `Address`...). mypy, pyright and your
editor check them; a method's docstring lists its fields and links its API reference page.

The escape hatch takes the operation id: `qube.queue("customer.create", connection_id, params,
webhook_url=HOOK)` is `qube.customer.create(...)`. For an operation newer than your installed
version, pass `method=` and `path=` (the path after the connection):
`qube.queue("widget.create", connection_id, params, webhook_url=HOOK, method="post", path="widgets")`.

Query strings follow the API: a list repeats its key (`ref_number=A&ref_number=B`), a nested
dict brackets its keys (`name_range[from]=A&name_range[to]=M`, a list inside it as
`filter[list_id][]=a`), and booleans are `true`/`false`.

The answer arrives at `webhook_url` (see [Webhooks](#webhooks)). Also `get_request(connection_id, id)` (or `get_request(link)`, such as a webhook's `links.self`),
`request_pages(connection_id, id)`, `discard_request(connection_id, id)`,
`list_requests(connection_id, page=None, page_size=None, state=None, ...)` (the whole body,
`{"data": [...], "meta": {"page": ..., "total_pages": ...}}`), and `iter_requests(connection_id, ...)`,
a generator over every page.

Anything else: `qube.request("GET", "/workflows", query={...})` returns the whole parsed body.

### Retries, idempotency and errors

- A GET, PUT or DELETE, or any request with an `Idempotency-Key`, is retried up to `max_retries`
  times (after 0.5 s, then 1 s) when the connection fails or times out, or QuBe Sync answers 429,
  502, 503 or 504. A 429 or 503's `Retry-After` is honoured, up to 30 s. Other POSTs
  (`create_connection`, `cancel_run`...) are sent once.
- A call returns or raises within `total_timeout` (60 s), retries and their waits included: each
  attempt's timeouts are cut to the time left, and a retry whose wait (backoff or `Retry-After`)
  would leave under a second isn't made, so the call raises what the last attempt got. Pass
  `max_retries=0` for calls made while a user waits on a page, if 60 s is too long.
- `answer` is retried when its decisions URL has a `prompt_token` (a run's `links.decisions`
  always does while it asks). A retry after a lost answer may raise a 409 `APIError` with code
  `prompt_changed`: the question has been answered, by the first attempt or by someone else.
  Without a `prompt_token` it's sent once, since an answer sent again could be taken for the
  run's next question.
- A retried DELETE (`delete_connection`, or `request("DELETE", ...)`) that gets a 404 returns
  `None`, as a 204 would, when an earlier attempt's answer was lost after it could have reached
  QuBe Sync (a read timeout, a connection reset or closed after opening, a 502 or 504): that
  attempt deleted it. Any other 404 raises, including a retry's 404 after a refused connection, a
  connect timeout, a 429 or a 503.
- `on_retry=` is called with a dict before each retry's wait: `attempt` (1, 2...),
  `max_retries`, `delay` and `elapsed` (seconds), `method`, `url` (without its query string),
  `status` (or `None`) and `error` (the `requests` exception, or `None`). It never gets the key,
  headers or body. It isn't called when no retry is made. An exception it raises stops the call
  and reaches your code.

  ```python
  qube = Client(api_key=key, on_retry=lambda r: log.warning("QuBe Sync retry %(attempt)d: %(method)s %(url)s %(status)s", r))
  ```
- `start_run` sends `reference` as the Idempotency-Key. `queue` and `queue_qbxml` send
  `idempotency_key=` when you pass one, or a UUID made for that call and reused on its retries,
  so a retry never queues a request twice.
- Any other non-2xx answer raises `APIError` (a `QubeSyncError`): `status`, `errors` (the body's
  `errors` as it came: a sentence, `{detail, code}`, fields, or a list of problems), `code`
  (`"prompt_changed"`, `"not_awaiting_input"`...), `message` (one line, safe to log), `body`, and
  `request_id` (send it to support). A connection that still fails after the retries raises the
  `requests` exception (`requests.ConnectionError`, `requests.Timeout`).
- A link on another host is refused with `ValueError` before anything is sent, so the API key
  only ever goes to `base_url`. The key never appears in `repr(client)` or an error.

```python
try:
    qube.answer(event.links["decisions"], choice="use:1")
except APIError as e:
    if e.code == "prompt_changed":
        refresh_question(run)
    else:
        log.error("%s (request %s)", e.message, e.request_id)
        raise
```

## Webhooks

`qubesync.webhooks` verifies a delivery's `X-QUBE-Signature` header and parses the body into a
typed event. It uses only the standard library, works with any framework, and never reads the
environment: pass your webhook secrets in.

```python
import os
from qubesync import webhooks

SECRETS = [os.environ["QUBE_WEBHOOK_SECRET"]]  # add the new one here while a secret rotates

def handle(raw_body, signature_header):
    """raw_body: the request body exactly as received (bytes or str), before any JSON parsing."""
    try:
        event = webhooks.verify(raw_body, signature_header, SECRETS)
    except webhooks.SignatureError as e:
        log.warning("webhook refused: %s", e)  # e.reason: missing, malformed, stale or mismatch
        return 401

    if event.dedupe_key and already_handled(event.dedupe_key):
        return 200  # a redelivery

    if event.type == "request":
        # One page of a request's answer, in one state.
        save_page(event.page_request_id, event.page, event.response_json, event.error)
        # event.perhaps_applied: timed_out, outcome_unknown or response_too_large. QuickBooks may
        # have applied it: query the record before sending a write again. A query is safe to
        # resend; page a response_too_large one (iterator, smaller max_returned) or narrow it.
        # event.response_xml_omitted: over 1 MB; client.response_xml_for(event) fetches it.
    elif event.type == "workflow_run":
        run = find_run(event.reference)
        if event.newer_than(run.revision):  # older or equal revisions arrived late: skip them
            run.update(revision=event.revision, state=event.run_state, prompt=event.prompt)
        # event.headline, event.outcome, event.output, event.summary["changes"], and on
        # workflow_run.failed event.error.message
    elif event.type == "notification":
        # Data a running workflow sent out. Never skip it by revision; dedupe_key is delivery_id.
        store_records(event.reference, event.name, event.data)
    elif event.type == "connection":
        conn = find_connection(event.connection_id)
        if event.newer_than(conn.revision):
            conn.update(revision=event.revision, status=event.event, stall_reason=event.stall_reason)
    elif event.type == "name_index":
        refresh_pickers(event.connection_id, event.name_index)
    # event.type == "unknown": a newer event this version doesn't know. Accept it (2xx).

    if event.dedupe_key:
        mark_handled(event.dedupe_key)
    return 200
```

- `webhooks.verify(raw_body, header, secrets, tolerance=300, now=None)` returns the event or
  raises `SignatureError`. `secrets` is a list (or one string); any of them may match. The
  timestamp must be within `tolerance` seconds of `now` (unix seconds or a `datetime`), either way.
  Passing a parsed dict raises `TypeError`, since the signature covers the exact bytes; an empty
  `secrets` list raises `ValueError`.
- `SignatureError.reason` is `"missing"`, `"malformed"`, `"stale"` or `"mismatch"`. Its message
  is safe to log: it never holds the secret, the signatures or the body.
- `webhooks.parse(raw_body)` builds the event without verifying, for tests or when you verified
  elsewhere.
- Every event has `type`, `event`, `timestamp`, `app_id`, `sandbox`, `dedupe_key`, `revision`,
  `reference`, the parsed `body` (also `to_dict()` and `get(key)`). Missing keys read as `None`.

| `type` | Event | Accessors | `dedupe_key` |
| --- | --- | --- | --- |
| `request` | no `event`, has `page_request_id` | `id`, `page_request_id`, `state`, `page`, `iteration_state`, `response_json`, `response_xml`, `error`, `error_type`, `perhaps_applied`, `response_xml_omitted`, `links`, `self_link` | `"<page_request_id>:<state>"` |
| `workflow_run` | `workflow_run.awaiting_input`, `.completed`, `.failed`, `.cancelled` | `run_id`, `reference`, `revision`, `run_state`, `workflow`, `workflow_id`, `connection_id`, `headline`, `prompt`, `outcome`, `output`, `error`, `summary`, `cancel_reason`, `links`, `newer_than(rev)` | `None` |
| `notification` | `workflow_run.notification` | `run_id`, `reference`, `revision`, `delivery_id`, `seq`, `name`, `state`, `from_`, `data`, `headline` | `delivery_id` |
| `connection` | `connection.*` | `delivery_id`, `revision`, `connection`, `connection_id`, `stall_reason`, `newer_than(rev)` | `delivery_id` |
| `name_index` | `name_index.*` | `connection_id`, `name_index` | `None` |
| `unknown` | anything else | `body`, `get(key)` | `None` |

A request event is `perhaps_applied` when it `timed_out`, or ended in an `error` whose `error_type`
is `outcome_unknown` (the Web Connector reported an error mid-write) or `response_too_large`
(QuickBooks ran it, but its answer was too big to keep). QuickBooks may have saved it, so look
before you send a create or an update again. A query is safe to resend; page a
`response_too_large` one (`iterator` and a smaller `max_returned`), or narrow it when QuickBooks
doesn't page it. Other errors, such as `quickbooks_business_error`, `xml_error` or a read's
`unexpected_error`, are not, and neither is a `discarded` request.

A request event whose body would be over 1 MB comes with `response_xml` `None`,
`response_xml_omitted` true and `self_link` (its `links.self`). `response_json` always comes.
`client.response_xml_for(event)` returns the event's `response_xml`, or fetches it from `self_link`
when it was omitted; `client.get_request(event.self_link)` returns the whole request. `self_link`
points at the API the request was queued through: a `/api/v2/...` URL for a request queued with
the v2 API, a `/api/v1/...` one for a v1 request.

Workflow run and notification events have `headline`, one plain sentence for a person (a log line,
a status on your page). Never parse it: branch on `event`, `outcome`, `output` and `error`.

A failed run's `error` is a `webhooks.WorkflowRunError`, a frozen dataclass with `code`
(QuickBooks' status code, such as 3100), `type` (a stable name to branch on, such as
`name_in_use`), `message` (safe to show), `quickbooks_message` and `hint`; all but `message` may
be `None`. `str(error)` is the message, `error["message"]` reads a field by name as the dict
did (any other key gives `None`), iterating gives the field names, like the dict did (so
`"hint" in error` and `dict(error)` work), and `error.to_dict()` (or `dataclasses.asdict(error)`)
gives the five keys, for storing it as JSON. An error from an older server, a str, reads as one
with only `message`; `event.get("error")` is the raw value. `error` is `None` when there's none.

Each outcome has its own `output`, with only the keys that ending sets; read the ending from
`event.outcome` (`output` has no `outcome`). `push_records` ends `pushed` or `pushed_with_errors`,
with `output["items"]` (one per record, a failed one with its own `error` object, a dict) and
`output["counts"]`. `summary["changes"]` lists what the run changed in QuickBooks. `links` holds
only the links that work: `decisions` and `search` only while the run is `awaiting_input`,
`cancel` until it ends. The library passes `output`, `summary` and `prompt` through as they came.

`newer_than(stored_revision)` is true when nothing is stored yet (`None`) or the event's
revision is higher.

### Flask

```python
from flask import Flask, request
from qubesync import webhooks

app = Flask(__name__)

@app.post("/webhooks/qube")
def qube_webhook():
    try:
        event = webhooks.verify(
            request.get_data(),  # the raw bytes; not request.json
            request.headers.get(webhooks.HEADER),
            SECRETS,
        )
    except webhooks.SignatureError:
        return "", 401
    handle_event(event)  # route by event.type as above, ideally on a background job
    return "", 204
```

`QubeSync.verify_and_build_webhook(body, signature)` (0.1.x, reads `QUBE_WEBHOOK_SECRET`)
still works and returns a plain dict.

## Integration kit

The kit is the part of a QuBe Sync integration that's the same in every app, the Python port of
the [qube_rails](https://rubygems.org/gems/qube_rails) engine:

- tables of its own: your customers' **connections** (an account can have several, one per
  company file), the **runs** your app starts (and any plain **requests**), the **QuickBooks
  ids** it learns, each kept against its connection, the **notifications** each run has taken,
  and when each sync last completed;
- onboarding: make a connection for the signed-in account, send one of its connections back
  through QuBe Sync's setup, or disconnect one;
- the webhook endpoints (verify the signature, find the row, enqueue) and their job (check the
  event is that run's or that connection's, apply it, call your handler);
- the question routes (answer by choice, search a record field), the start retry, the
  redelivery of a stuck run's latest event, and the question and run status templates;
- each record's sync status with QuickBooks, derived from those tables, and list-page filters;
- `Operation`, `Request` and `ConnectionEvents`, the bases of your classes.

It ships in this package, so `pip install -U qubesync` updates it, and your app keeps only its
own code, which the kit never names. Your own tables need no QuBe columns:

```
quickbooks_desktop/
    config.py              qubesync.kit.configure(...): the one place the kit reads your app from
    create_invoice.py      an Operation subclass per way your app starts a workflow
    connection_events.py   a ConnectionEvents subclass, for a connection's own events
```

`qubesync.kit` imports no framework and no ORM. The adapters each come with an extra:

```bash
pip install "qubesync[django]>=0.4.0"    # or [flask], or [fastapi]
```

| | The kit's tables | Routes | Templates |
| --- | --- | --- | --- |
| Django 3.2+ | `qubesync.django.models`, from its migrations (`python manage.py migrate qubesync`) | `include("qubesync.django.urls")` | `{% load qubesync %}`, `{% qube_question %}`, `{% qube_run_status %}`, `{% qube_error %}`, `{% qube_manage_connection %}`, `{% qube_assets %}` |
| Flask 2+ | `qubesync.kit.sqlalchemy` (SQLAlchemy 1.4+), through your session | `qubesync.flask.init_app(app)` | Jinja globals `qube_question`, `qube_run_status`, `qube_error`, `qube_manage_connection`, `qube_assets` |
| FastAPI | `qubesync.kit.sqlalchemy`, through your session | `qubesync.fastapi.router()` | `qubesync.fastapi.add_templates(templates)` |

The tables are `qube_connections`, `qube_runs`, `qube_quickbooks_records`,
`qube_notifications`, `qube_sync_marks`, `qube_requests` and `qube_request_deliveries`, with the
same columns, unique keys and indexes as qube_rails' (Django
names two plain indexes more shortly, as it keeps index names to 30 characters). They work on
PostgreSQL, MySQL and SQLite: `qube_runs`' `input`, `error`, `question` and `links` are JSON kept
as text, so no database's JSON type or driver matters, and nothing queries inside them. The
polymorphic ids (`owner_id`, `record_id`) are strings, so integer and UUID keys both fit.

With SQLAlchemy, add the kit's metadata to your Alembic's and autogenerate a revision:

```python
# migrations/env.py
import qubesync.kit.sqlalchemy
target_metadata = [Base.metadata, qubesync.kit.sqlalchemy.metadata]
```

**Upgrading to 0.5.0:** migrate before the new version serves any traffic. It adds
`qube_connections.connection_type` (not null, default `realtime`), `company_file_changed_at` and
`company_file_revision`, `qube_runs.headline`, and `qube_quickbooks_records.stale_since`,
`missing_since`, `review_since` and `review_name`, and every link read filters on them, so
without the migration every sync fails. Django: `python manage.py migrate qubesync` (migration
`0004_connection_type_and_company_file`). SQLAlchemy: `alembic revision --autogenerate` and
`alembic upgrade head` (give `connection_type` a server default of `'realtime'` if your
autogenerate leaves it out, so existing rows fill). Rows from before get `realtime`; a
connection's next event corrects one that isn't.

**Upgrading to the next version:** `qube_quickbooks_records.kind` is renamed `qb_kind`, as
every link argument now is (`link(record, qb_kind=...)`). Rename the column before the new
version serves any traffic. Django: `python manage.py migrate qubesync` (migration
`0005_rename_kind_to_qb_kind`). SQLAlchemy: autogenerate sees a dropped column and a new one,
which loses every link, so write the revision by hand:

```python
def upgrade():
    with op.batch_alter_table("qube_quickbooks_records") as batch:  # batch: SQLite
        batch.alter_column("kind", new_column_name="qb_kind")
```

or run `ALTER TABLE qube_quickbooks_records RENAME COLUMN kind TO qb_kind;` (PostgreSQL, MySQL
8, SQLite 3.25 and later). The unique index on (connection, kind, record) follows the column.

### Settings

`qubesync.kit.configure(...)` in `quickbooks_desktop/config.py`, the only place the kit reads
your app from:

```python
import qubesync.kit

qubesync.kit.configure(
    operations={"create_invoice": "quickbooks_desktop.create_invoice.CreateInvoice"},
    connection_events="quickbooks_desktop.connection_events.ConnectionEvents",
    current_account=lambda request: request.user.account,
    db_session=db.session,  # Flask and FastAPI only
)
```

| Setting | What it is | Default |
| --- | --- | --- |
| `operations` | slug -> operation class, or its dotted path (imported at first use) | none: raises |
| `connection_events` | your `ConnectionEvents` class, or its dotted path | none: raises |
| `current_account` | `(request) -> account`: the signed-in customer's account, which owns its connections. `None` answers 401 | none: raises |
| `authorize_question` | `(request, record, run) -> True` when the signed-in user may answer or search that run's question, or send its start again. The run carries its `operation` and its `connection` (whose `owner` connected it). Only `True` allows; anything else answers 404 (search: `[]` with 404), as for a missing run, and is logged | allows only when `current_account` owns the run's connection (compared by type and id, so a `None` or unsaved account never matches); raises `NotConfigured` while `current_account` isn't set |
| `enqueue` | `(delivery)`: hands `{"kind", "id", "body"}` (kind `"run"`, `"connection"` or `"request"`) to your queue, whose worker calls `qubesync.kit.run(kind, id, body)`. `False` or an exception answers 503 | a worker thread in this process, which retries, with a warning: a restart loses what hasn't run |
| `job_attempts` | how many times the default queue runs a delivery whose work raised, with a growing wait, before it logs an error | `10` |
| `dedupe` | where each run's taken notification delivery ids are kept: `once(run, delivery_id, fn)`, or `seen(key)` / `remember(key)` | `qubesync.kit.DatabaseDedupe`: the `qube_notifications` table, in the handler's transaction |
| `db_session` | `() -> Session`: your SQLAlchemy session for the request or job at hand (a `scoped_session`, or Flask-SQLAlchemy's `db.session`). Django needs none | none: raises (Flask, FastAPI) |
| `api_key` | | `QUBE_API_KEY` |
| `base_url` | | `QUBE_URL`, else `https://qubesync.com` |
| `webhook_secret` | a secret, or a list while one rotates | `QUBE_WEBHOOK_SECRET` |
| `webhook_url` | the base of every webhook URL | `QUBE_WEBHOOK_URL` |
| `client` | a `qubesync.Client` to use instead of the one made from `api_key` and `base_url` (tests) | |
| `production` | `True` where Connect must refuse `simulated=1` (404) | the adapter's guess: Django `not DEBUG`, Flask `not (app.debug or app.testing)`, FastAPI `not app.debug`; `True` elsewhere |
| `prune_runs_after` | a `datetime.timedelta` of a day or more: `qubesync.kit.prune_runs()` deletes ended runs and requests older than that ([Storage](#storage)) | `None`: kept |
| `connection_type` | `"realtime"` or `"standard"`: the type onboarding creates connections as. Workflows run only on realtime connections (billed as realtime); anything else raises `ValueError` | `"realtime"` |
| `ui_classes` | your CSS classes for the screens, by piece (`{"button": "btn btn-primary"}`), added beside the `qube-` classes ([Styling](#styling)); an unknown piece raises `ValueError`, naming them | `{}` |
| `messages` | your words for the screens, by key (`{"status.running": "..."}`, or nested), over the English ([Wording and translations](#wording-and-translations)); an unknown key raises `ValueError`, naming them | `{}` |
| `storyboard` | whether `GET qube/storyboard` shows every screen with sample data ([The storyboard](#the-storyboard)) | the adapter's guess at development: Django `DEBUG`, Flask and FastAPI `app.debug` |
| `storyboard_layout` | the template the storyboard extends, filling its block `content` (your base template) | `None`: a page of its own |

A setting your app hasn't written raises `qubesync.kit.NotConfigured`, naming that file, the
first time it's needed, so nothing silently passes. The environment is read at first use.
Secrets are never logged, and `repr(qubesync.kit.settings())` hides them.

Set `authorize_question` only to change who may answer. The default lets the account that owns
the run's connection answer it, which is right for most apps. Set your own to check more (that
this user may see the record) or less (staff who act for any account):

```python
qubesync.kit.configure(
    authorize_question=lambda request, record, run: (
        run.connection.owner == request.user.account and request.user.can_edit(record)
    ),
)
```

A notification (one page of a sync, say) is taken once per run by its `delivery_id`. By default
the id goes in `qube_notifications` inside the run row's lock and the same transaction as your
`notification` handler: a redelivery finds the row and is skipped, and a handler that raises
rolls its row back with its own writes, so the retry runs it again.
`qubesync.kit.CacheDedupe(cache, expires_in=86400)` keeps the ids in a cache instead (anything
with `get(key)` and `set(key, value, timeout=)`, as Django's cache and Flask-Caching are); it
needs a cache your workers share, and it isn't transactional: a crash between the handler's
commit and the cache write runs the handler again.

With SQLAlchemy, give your `find_record` the same session as `db_session`, so a handler's writes
and the kit's commit together. The kit's own steps (applying an event under a run's row lock, a
start, a link outside a handler) commit that session when they end and roll it back when they
raise, as a Django `atomic` block would. On SQLite, use SQLAlchemy's [recipe for SQLite's
transactions](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#serializable-isolation-savepoints-transactional-ddl):
pysqlite's own handling breaks the savepoints a link uses.

### Background work

The endpoint verifies a delivery, answers 200 at once, and hands the work to the `enqueue`
setting. Its default runs `qubesync.kit.perform` on a worker thread in your process (with a
database connection of its own under Django, and an app context under Flask), and a delivery
whose work raised runs again after a growing wait (3 s, 18 s, 83 s ...), `job_attempts` times in
all, then logs an error ("QuBe Sync: gave up on a webhook ..."). It's fine for development; a
restart loses what it hasn't run, so before production set `enqueue` to a durable queue whose
worker calls `qubesync.kit.run`:

```python
# quickbooks_desktop/tasks.py (Celery)
@app.task(autoretry_for=(Exception,), retry_backoff=True, max_retries=9)
def qube_delivery(kind, id, body):
    qubesync.kit.run(kind, id, body)

# quickbooks_desktop/config.py
qubesync.kit.configure(enqueue=lambda d: qube_delivery.delay(d["kind"], d["id"], d["body"]))
```

Retries are then your queue's. QuBe Sync stops sending a delivery once your endpoint has
answered 200, so if the work fails later your queue is the only thing that will run it again.
The endpoint answers 200 only once `enqueue` has taken the delivery: when it returns `False` or
raises, it answers 503, logged without the body, and QuBe Sync sends it again.

`run` raises when it can't do the work (a handler of yours raised, the database is down, the
run's operation was taken out of `operations`: `UnknownOperation`, or a connection's event came
before the connection's id was saved: `NotReady`). One case isn't retried: a delivery whose run,
connection or record has been deleted since it arrived. The endpoint answers 404 unless the row
exists, and your app saves a record before starting its run, so a row that's missing by the
time the job runs was deleted. `run` logs a warning ("QuBe Sync: dropped ...") and returns.

### Routes

Relative to where your app mounts them:

| Route | What it does |
| --- | --- |
| `POST quickbooks/connections` | Connect, for the signed-in account (`current_account`). Sends its newest connection of the type asked for that has never connected (`pending` or `setup_cancelled`) back through setup, so clicking Connect again doesn't pile up connections. Makes a new one (the row, then QuBe Sync's connection with the row's webhook URL and type, then its `qube_id`, with an optional `name`) when the account has none, or with `new=1`. The type is `type=realtime` or `type=standard`, else the `connection_type` setting (`"realtime"` by default, since workflows run only on realtime connections); any other answers 422. A never-connected row no event has typed (`revision` None: one from before 0.5.0, which the migration labelled `realtime`) is asked about: Connect reads the type of up to three such rows from QuBe Sync (short timeouts, no retries; the first that gets no answer ends the lookups, logged) and reuses one of the type asked for; a row it read is kept with `revision` 0 so it isn't asked again. Redirects (303) to the setup. With `simulated=1`, outside production (the `production` setting), it makes a new connection to a simulated QuickBooks company file instead (`create_connection(type="simulated")`, connected as it's made), and redirects (303) back to the page: for testing with no Windows computer. In production that answers 404. |
| `POST quickbooks/connections/<id>/onboarding` | One of the signed-in account's connections, back through setup, with its webhook URL brought up to date (or made at QuBe Sync, for a row QuBe Sync never answered). Another account's connection answers 404. |
| `POST quickbooks/connections/<id>/links/<link_id>/confirm`, `/reject` | A link under review is the same record (`confirm_link`) or not (`reject_link`), from `qube_review_links`, then back (303). Another account's connection, or a link on another connection, answers 404; one settled already goes back as it is. Behind your sign-in and CSRF. |
| `POST quickbooks/connections/<id>/company_file` | "Use a different company file" for one of the signed-in account's connections: its webhook URL brought up to date, its links renewed (`regenerate_onboarding`), and a redirect (303) to its `links.company_file`, QuBe Sync's page for switching it to another company file (its onboarding link if QuBe Sync gives none). A simulated connection, one QuBe Sync never answered, or another account's answers 404 ([A different company file](#a-different-company-file)). |
| `DELETE quickbooks/connections/<id>` | Disconnects one of the signed-in account's connections: QuBe Sync deletes its connection (already gone counts), then the row goes, with its runs, requests, QuickBooks links and sync marks (`connection.disconnect()`). 303 back; refused, with a message, while a run or request hasn't ended (a run kept as `realtime_required` and the kit's own link checks aside), or when QuBe Sync doesn't answer. Another account's connection answers 404. Behind your sign-in and CSRF. |
| `POST quickbooks/connections/<id>/disconnect` | The same, for an HTML form, which can't send `DELETE` (Django, Flask and FastAPI have no method override). |
| `POST webhooks/qube/runs/<id>` | A run's webhooks. |
| `POST webhooks/qube/connections/<id>` | A connection's webhooks. |
| `POST webhooks/qube/requests/<id>` | A plain request's webhooks ([Plain requests](#plain-requests)). |
| `POST qube/questions/runs/<id>` | Your user's answer to the run's question, from the template: 303 back to the page. Once QuBe Sync takes it, the run is `running` again (its sync status `sending`) until its next webhook, which waits on the Web Connector's next poll; a cancel reads "Cancelling…" (state `cancelling`, the kit's own) until then. When QuBe Sync says the question was answered or asked again since (a 409, or any 400), it's forgotten and the run reads as running, with a message (`errors.question_moved_on`); for a field QuBe Sync couldn't take (a 422), its words. Behind your sign-in and CSRF. |
| `GET qube/questions/runs/<id>/search` | A record field's matches, as JSON (`q` empty, to list the first records, or of 2 to 100 characters, and a `field`, else `[]`; a rows field's `row`, at most 200 characters). Behind your sign-in. |
| `POST qube/runs/<id>/retry_start` | A start QuBe Sync never confirmed, or one refused as `realtime_required` once the connection is upgraded, sent again with the same reference, from the run status template's "Try sending again": 303 back, with a message for a run that isn't `starting` or `realtime_required`. Behind your sign-in and CSRF, and `authorize_question`. |
| `POST qube/runs/<id>/redeliver` | A run that looks stuck (`run.looks_stuck()`: confirmed, not ended, and quiet for 10 minutes while running or waiting on a question this app never got): asks QuBe Sync to send its latest event again (`redeliver_run`), from the run status template's "Check for updates" button. 303 back, with a message when QuBe Sync has nothing to send yet (409), was asked a moment ago (429) or didn't answer, or the run isn't quiet. Behind your sign-in and CSRF, and `authorize_question`. |
| `GET qube/assets/<name>` | Flask and FastAPI: the behaviour script (`question.js`) and the stylesheet (`qubesync.css`), and nothing else. Not behind sign-in (FastAPI: on the webhooks router). Django serves them as static files. |
| `GET qube/storyboard`, `GET qube/storyboard/<screen>` | Every screen with sample data, while the `storyboard` setting is on (404 otherwise). Behind your sign-in. |
| `GET qube/storyboard/<screen>/search`, `POST qube/storyboard/<screen>/answer` | The storyboard's search, answered from the samples, and its answer, which sends nothing and goes back to the screen (303) saying so. |

The webhook routes verify the signature (401 if it doesn't check out), answer 404 when the row
isn't there, enqueue, and answer 200. No sign-in, no CSRF, the raw
body, any content type, up to 5 MB (413 beyond, unread). Each id in a URL is only a pointer: the
job checks the signed event's reference and connection id against the row (a request's event,
its id).

A refused webhook is logged with its reason, its path and what to check, never the secret, the
signature or the body: `mismatch` (it isn't signed with `QUBE_WEBHOOK_SECRET`: set that to the
app's webhook secret, which `qube env --write .env` writes, and restart; QuBe Sync sends it
again), `stale` (its time is over 5 minutes from this server's clock), `missing` or `malformed`
(no valid `X-Qube-Signature`: not from QuBe Sync).

Two buttons cover onboarding: Connect, for an account setting up its first company file (or
finishing a setup it started), and, once it has one, Connect another company file:

```html
<form method="post" action="/quickbooks/connections">{% csrf_token %}<button>Connect QuickBooks Desktop</button></form>
<form method="post" action="/quickbooks/connections">{% csrf_token %}
  <input type="hidden" name="new" value="1"><input type="hidden" name="name" value="Second file">
  <button>Connect another company file</button>
</form>
<!-- Disconnect: show its message with {% qube_error %} (Flask, FastAPI: qube_error) -->
<form method="post" action="/quickbooks/connections/{{ connection.id }}/disconnect">{% csrf_token %}<button>Disconnect</button></form>
<!-- A set-up connection's "Set up QuickBooks again" and "Use a different company file":
     {% qube_manage_connection connection %} (Flask: qube_manage_connection(connection);
     FastAPI: qube_manage_connection(request, connection)) -->
<!-- Outside production only: -->
<form method="post" action="/quickbooks/connections">{% csrf_token %}
  <input type="hidden" name="simulated" value="1"><button>Connect a simulated QuickBooks (for testing)</button>
</form>
```

Once a connection is set up, keep its setup within your customer's reach: they need it when
QuickBooks moves to another computer, the Web Connector entry is removed, or they want this
connection on another company file. `qube_manage_connection` shows "Set up QuickBooks again"
(the onboarding route) for any connection QuBe Sync has made (`connection.set_up_again()`: pending
right after "Use a different company file", or with its setup cancelled, too) and, while it's
connected or stalled and not simulated (`connection.company_file_switchable()`), "Use a different
company file" (the company_file route); nothing for a row QuBe Sync never made: offer Connect
then. Both links carry the onboarding token and expire with it, so each button renews them when
clicked.

### Connections

A `Connection` is one company file: `owner` (your account), `qube_id` (QuBe Sync's id, `None`
until it answers), `name`, `status` (`pending`, `connected`, `setup_cancelled`, `stalled`),
`stall_reason`, `revision`, `connection_type` (`realtime`, `standard` or `simulated`), and
`company_file_changed_at` and `company_file_revision` ([A different company
file](#a-different-company-file)). `Connection.owned_by(account)` lists an account's (Django's
`QuerySet`, SQLAlchemy's `Query`), `connection.connected()`, `not_checking_in()`, `set_up()`,
`standard()`, `simulated()` and `company_file_switchable()` say how it stands, and
`connection.webhook_url` is where its events go. `connection.refresh_type()` reads its type from
QuBe Sync again, after it's upgraded to realtime in the dashboard and before its next event says
so.

Its own events (`QUBE_WEBHOOK_URL/connections/<id>`) update `status`, `stall_reason`,
`connection_type` and `revision` when the event is for that connection (`qube_id`) and newer
than the last one applied, under the row's lock. Then your class runs, with `connection` and
`owner`.

`connection.disconnect()` deletes the row with its runs (and their notifications), its plain
requests (and their deliveries), its QuickBooks links and its sync marks, in one transaction,
after your class's `disconnected()` (no event: the account disconnected it), where you delete
your own rows that point at it. The disconnect route calls it once QuBe Sync has deleted its
connection. `connection.last_synced_at("pull_changes")` is when its last completed run of that
workflow started ([Storage](#storage)).

An event can come before the row has its `qube_id`: a simulated connection sends
`connection.connected` as it's made, before `create_connection` has answered. Such an event
finds QuBe Sync's connection made with the row's webhook URL and keeps its id, or raises
`NotReady`, so the job tries again shortly. Connect does the same for a row left without an id
(a crash between the create and the save), so one row never gets two connections. Adopting
lists the app's connections and takes only the one with the row's webhook URL that has never
connected (or simulated, which is connected as it's made), was made at or after the row (its `created_at`, with five minutes allowed for clock
difference), and has the row's name when the row has one; if two qualify it takes neither, and
a connection with no `created_at` is never adopted.

```python
# quickbooks_desktop/connection_events.py
import qubesync.kit


class ConnectionEvents(qubesync.kit.ConnectionEvents):
    # QuickBooks is connected: start syncing.
    def connected(self, event):
        InitialImport.start(self.owner, self.connection)

    # They chose "Cancel setup": offer to set it up again.
    def setup_cancelled(self, event):
        self.log_event(event)

    # connection.stall_reason: "not_checking_in" (turn on the QuickBooks computer and check the
    # Web Connector runs) or "quickbooks_unavailable" (open QuickBooks with the company file).
    def stalled(self, event):
        send_stalled_email(self.owner, self.connection)

    def resumed(self, event):
        self.log_event(event)

    # They chose "Use a different company file": its links are stale until checked on connected.
    def company_file_changed(self, event):
        SyncSetting.objects.filter(connection_id=self.connection.id).update(last_qb_id=None)

    # A batch of stale links was looked up on the new file: ask about review, warn about missing.
    def links_checked(self, qb_kind, found, relinked, review, missing, stale_left):
        notify_links_checked(self.owner, qb_kind, review, missing)

    # The account disconnected it: your rows that point at it go in the same transaction.
    def disconnected(self):
        SyncSetting.objects.filter(connection_id=self.connection.id).delete()
```

#### A different company file

`connection.company_file_changed` comes when the customer chooses "Use a different company file"
on the connection's setup page. The connection id stays the same, and every ListID, TxnID and
EditSequence stored for it is the old file's. The "new" file is often the same company
(renamed, moved, restored from a backup, copied to a new server) and keeps its ids, so they
aren't thrown away: they're checked. Under the connection row's lock, with the status and
revision, the kit:

- sets `status` back to `pending` (it's set up again; `connection.connected` follows when the
  Web Connector checks in) and clears `stall_reason`;
- marks the connection's `qube_quickbooks_records` rows stale (`stale_since`). A stale link is
  kept but never used: `qb_id_for`, `find_linked`, `quickbooks_record`, `in_quickbooks` and
  `sync_status` don't see it, so `quickbooks_ref` refers to the record by name and no request
  goes out with an old id (`connection.stale_links()` lists them);
- deletes its sync marks, so the next sync's `last_synced_at` is None;
- sets `company_file_changed_at`: a run from before it no longer counts for `sync_status`, so a
  record sent to the old file reads `not_sent` until its link is checked, and a check queued
  before it settles nothing and is asked again;
- sets `company_file_revision` to the event's revision.

One that comes after a later event (a retried delivery landing after `connection.connected`)
still forgets the old file when its revision is newer than `company_file_revision`, and your
`company_file_changed` hook runs, but `status` and `revision` are left alone. A redelivery of
one already applied does nothing. Your `company_file_changed(event)` (it logs by default) is
where you set aside QuickBooks ids your app keeps itself and tell the customer to finish the
setup.

When `connection.connected` comes, the kit checks the stale links against the file the
connection opens now (`qubesync.kit.LinkCheck`): a plain request per kind (`customer.query`,
`invoice.query`...) asking for up to 50 of its ids at once, by ListID, or by TxnID for a
transaction, and the next 50 when that answer is in. Which id a kind's query takes is
`qubesync.operations.OPERATIONS[...].id_param`; a kind that can't be looked up by id (company,
preferences, a kind your app named itself) is never queried: its links are kept as missing as
soon as the check starts, and reported like a checked batch. Its rows are `qube_requests` rows
whose record is the connection and whose operation is `qubesync.check_links:<kind>`, so they
need no entry in the `operations` setting. For each id:

- found with the same name (a list record's FullName, a transaction's RefNumber, compared
  ignoring case and spacing): the link is kept, current again, with the answer's EditSequence.
  A link kept without a name is kept on its id alone;
- found under another name: the link is held for review (`review_since`, and `review_name`, the
  name QuickBooks has now; `connection.review_links()`), unused, and its record waits until your
  app settles it;
- not found: the link is kept as missing (`missing_since`, `connection.missing_links()`), unused,
  so the record reads as not in QuickBooks and is matched by name (or asks your user) when it's
  next sent. The next company file change makes it stale again and checks it, so a customer who
  picked the wrong file and switches back gets their links back.

A found id isn't enough: QuickBooks stamps every ListID and TxnID with its record's creation
time, so two files sharing an id share an origin (one was copied or restored from the other),
and after a copy people reuse a record by renaming it. Your customer decides:

```python
for link in connection.review_links():
    ...  # is link.record (kept as link.name) the record QuickBooks now calls link.review_name?
connection.confirm_link(link)  # yes: current again, with QuickBooks' name
connection.reject_link(link)   # no: missing, so the record is matched by name or added when sent
```

Or show them on the connection's page, each with "Same record" and "Not the same" (the oldest
`Connection.REVIEW_LINKS_SHOWN`, 100; nothing renders when none is under review):

```django
{% qube_review_links connection %}            {# Django; label=a_callable gives a record's words #}
{{ qube_review_links(connection) }}           {# Flask #}
{{ qube_review_links(request, connection) }}  {# FastAPI #}
```

The buttons post to `POST quickbooks/connections/<id>/links/<link_id>/confirm` and `/reject`
(`kit.confirm_link`, `kit.reject_link`), which settle the link and go back to the page (303).
Scoped like the company file route: another account's connection, or a link on another
connection, answers 404; one settled already (a second click, another tab) goes back as it is.
`confirm_link` and `reject_link` lock the link, so two at once can't both settle it, and
`confirm_link` makes a link current again whether it was stale, missing or under review.

Until a record's link is settled (current, missing, or replaced by a run), nothing is sent for
it: `Operation.start` and `Request.queue` raise `qubesync.kit.LinkBeingChecked` while it's being
checked (`connection.checking_link(record)`) and `qubesync.kit.LinkNeedsReview` while it waits for
review (`connection.link_under_review(record)`), both `NotReady`, so retry them from a job. A
record with no link goes as before.

QuickBooks answers a query by id with a 500 warning when an id isn't there, naming only the
first missing one, and still returns every id it has (through QuBe Sync: `status: "success"`,
`data`, `warning.code: 500`), so an id the answer leaves out is missing. An answer the kit can't
trust (a row it didn't ask for, an odd shape) settles nothing, and is logged. A check is safe to
run twice: it asks only about links still stale, a delivery is taken once, and a second
`connected` while a check is going reuses it. A link whose check fails (or whose answer can't be
trusted, which fails the check, or whose queue or next batch couldn't be sent) stays stale, and is
asked about again on the connection's next event, by `connection.check_stale_links()`, or when
your app sends one of its records: before raising `LinkBeingChecked`, the kit queues the kind's
check again if its last one ended, or its queue never reached QuBe Sync, more than
`LinkCheck.RETRY_AFTER` (5 minutes) ago. A check QuBe Sync took but never answered (its webhook
lost) is failed (`error` `{"error_type": "no_answer"}`), under its lock, and queued again the same
way once `LinkCheck.NO_ANSWER_AFTER` (an hour) has passed with no word, counted from the later of
the check's last change and the connection's (its last event), so time it was stalled or set up
again doesn't count; nothing is revived while it isn't connected. A late answer to a check failed
that way still settles its links and is reported.

It doesn't go on for ever. Counting a kind's checks since the last company file change and since
its last check that answered, once `LinkCheck.MAX_ATTEMPTS` (3) have failed (an error, a timeout,
a discard, an answer it can't trust, or no answer), or QuBe Sync has refused `MAX_ATTEMPTS` of its
queues for good (400, 404 or 422, `LinkCheck.LASTING_REFUSALS`; a refused queue is kept as
`failed` with `error` `{"error_type": "refused", "status"}`, counted on its own; 401, 403, 408,
429 and 5xx pass, so they don't count), the kind's links still stale are kept as missing,
reported in `links_checked`, and logged. A later answer from the new file still finds them: a
missing link it has is current again, or held for review. `links_checked` runs inside the
answer's row lock: if it raises, the answer is rolled back and the job's retry settles, reports
and queues the next batch again.

After each batch, `links_checked(qb_kind, found, relinked, review, missing, stale_left)` runs on
your class (it logs by default). `relinked` and `missing` are the links (`link.record` is your
record); `review` is `{"link", "record", "old_name", "new_name"}` for each link held for review;
`stale_left` is 0 once every check is done. When most found ids of a kind are under review, the
new file is a copy that has drifted a long way: warn the customer before they confirm links one
by one. A missing transaction needs your user's review before it's sent again: a RefNumber is
often blank or shared, so no name match finds it, and sending it adds it again. QuBe Sync fails
the connection's waiting requests and cancels its live runs, each with its own webhook: build
that work again from your records after `connection.connected`, never resend it as it was.

#### Work from the old file

A run or plain request made before the connection's `company_file_changed_at` is the old file's
(that time is when the webhook was applied, so it may have run on either file). Its late events
are still applied and your handlers still run, but no sync mark advances, and `connection.link`
(so `link_references` too) writes the link stale, with the id the answer gave, for the link check
to look up on the open file (`connection.holding_links(reason)`, per connection id, in a context
variable). It never displaces a current link (then `link` returns None).

Before such a record is sent again (`Operation.start`, `Request.queue`, `run.retry_start()`,
`row.retry_queue()`), its last run or request, if it hasn't ended here, is settled with QuBe Sync
first (`qubesync.kit._old_file_work`), outside the connection's lock and before the record's link
check, so the old reference and input never go to the new file. While it can't be settled,
`qubesync.kit.OldFileWorkPending` (a `NotReady`) is raised and nothing is sent; retry from a job.
Once it has ended, a new run or request is built with a new reference. A held run reads as
`sending`.

#### The rules, in one place

For porting or reviewing (qube_rails and the other libraries share them). "Old" means: made before
the connection's `company_file_changed_at` and not ended here. "Last send" is the later of
`created_at` and `updated_at`, which each start, queue and retry stamps.

1. **Late events of old work** are applied as usual and your handlers run, but no sync mark
   advances and every `link` on that connection writes the row stale with the id given; a link
   onto an id or record that's current writes nothing (None). Then, if the connection is
   connected, its stale links are checked.
2. **Sending a record whose latest run or request is old** (start, queue or a retry) first settles
   it with QuBe Sync, outside the connection lock and before the record's link check; a retry of an
   ended row, or one whose record is gone, raises `ValueError`.
   - Run, `realtime_required`: ended here `cancelled`.
   - Run without a `qube_run_id`: looked up by reference; not found and last sent over 5 minutes
     ago (`UNCONFIRMED_AFTER`), ended here `cancelled` (`cancel_reason` `status.company_file_changed`);
     not found and sooner, pending.
   - Run QuBe Sync knows: cancelled there (409 or 404: read it). `failed` or `cancelled`: ended
     here so. `completed`: redelivered and pending, until a day after its last send
     (`DELIVERY_WINDOW`), then its run resource is applied as its completed webhook (or it's just
     ended `completed`). Anything else: pending.
   - The kit's own link check: ended here `failed` at once.
   - Request without a `qube_id`: last sent over 5 minutes ago, ended here `failed`
     (`{"error_type": "company_file_changed"}`); sooner, pending.
   - Request QuBe Sync knows: read; `waiting`/`retryable` discarded and read again; 404 ended
     `failed`; `response_received` pending until a day after its last send, then ended so;
     `error`/`timed_out`/`discarded` ended with QuBe Sync's state and error; anything else pending.
   - Pending raises `OldFileWorkPending` and sends nothing. Ending here writes the state under the
     row lock, only if it hasn't ended meanwhile, and keeps the revision.
3. **Sync status**: an old run not ended here reads `sending`; an old run that completed counts
   once the record's link is current; any other old run counts as none.
4. **Link checks give up** on a kind when, among its checks since the change, counted newest first
   and stopping at the first ended one that isn't failed, 3 failed (error, timeout, discard, an
   answer it can't trust, no answer) or 3 queues were refused 400, 404 or 422 (other refusals don't
   count). Its stale links are then kept missing and reported. A later trusted answer settles stale
   and missing links alike (each locked): found under the same name, current; under another, held
   for review with missing cleared.
5. **No answer**: a check QuBe Sync took, unanswered for an hour counted from the later of its own
   and the connection's last change, is failed under its lock (`no_answer`) and queued again when a
   held record is sent while the connection is connected. A late answer to it is still settled and
   reported.
6. **Reports** (`links_checked`) run inside the answer's row lock; the next batch is queued after.

By design: an old-window handler's link onto a current row keeps that row as it is (its
EditSequence too), and a plain request QuickBooks answered whose webhook never came within a day
is ended without its answer (queueing the record again sends it again).

#### QuickBooks ids

Every ListID and TxnID your app learns is kept against its connection and its list family.
QuickBooks gives out ListIDs from one counter per family, so an id is unique only within its
family of one company file: customers, vendors, employees and other names share one, every item
type shares another, each other list (accounts, classes, terms...) has its own
(`qubesync.kit.family_for(qb_kind)`). TxnIDs are kept per transaction type.

```python
connection.link(customer, qb_kind="customer", qb_id=list_id, edit_sequence="171", name="Riverbend Electric")
connection.qb_id_for(customer, qb_kind="customer")      # "80000001-1738310400", or None
connection.find_linked(list_id, qb_kind="customer")     # your Customer, or None
connection.find_linked(entity_ref_list_id)              # any family; raises ValueError if the id is in several
connection.quickbooks_record(list_id, qb_kind="item")   # the row, with qb_kind, edit_sequence and name
```

A link's QuickBooks kind (`"customer"`, `"item_service"`, `"invoice"`...) is its `qb_kind`, the
argument's name and the `qube_quickbooks_records` column's. A record has one id per kind on a
connection; linking it again replaces it. One contact can be linked as a customer and as a
vendor (two QuickBooks names, two ids). An id already linked in that family to another of your
records moves to this one, and that's logged; linked again with another kind of the same family (an item converted from service to non-inventory), the row's
`qb_kind` changes. `qb_id_for` finds an item linked as `item_service` when asked for `item` or
`item_non_inventory`, but never hands out a customer's id as a vendor's. A link takes a row lock
and runs in a savepoint, retried once when another worker links the same record at the same
moment.

### Writing an operation

One class per way your app starts a workflow, listed in `operations` by its `slug`:

```python
# quickbooks_desktop/create_invoice.py
import qubesync.kit


class CreateInvoice(qubesync.kit.Operation):
    workflow = "add_transaction"
    slug = "create_invoice"

    # Optional: your record, by the id its run keeps. Leave it out and the run finds the record
    # by its type; write it to load what the input reads.
    @classmethod
    def find_record(cls, id):
        return Invoice.objects.select_related("customer").filter(pk=id).first()

    # The run's input, from the record. without_nils leaves out a field your record doesn't
    # have yet rather than sending it as null.
    def input(self):
        customer = self.record.customer
        return self.without_nils({
            "operation": "invoice.create",
            "params": {
                # Its ListID on this connection when it's linked, otherwise its name.
                "customer_ref": self.quickbooks_ref(customer, qb_kind="customer", name=customer and customer.name),
                "ref_number": self.record.number,
                "invoice_line_add": [
                    {"item_ref": self.quickbooks_ref(line.item, qb_kind="item", name=line.item.name), "amount": float(line.total)}
                    for line in self.record.lines.all()
                ],
            },
        })

    # How the run ended: event.outcome says which, event.output holds the result. Keep the
    # QuickBooks ids it carries on the connection.
    def ended(self, event):
        lines = list(self.record.lines.all())

        # The records the add named, found or made, by the input's path (output.refs, or a
        # "records" notification's data.records): linked, so the next run refers to them by id.
        # A cancelled ending can carry some too.
        def record_for(path, entry):
            if path == "customer_ref":
                return self.record.customer
            match = re.match(r"\Ainvoice_line_add\.(\d+)\.item_ref\Z", path)
            return lines[int(match.group(1))].item if match else None

        self.link_references(event, record_for)
        if event.outcome != "added":
            return
        txn = (event.output or {}).get("record") or {}
        self.connection.link(self.record, qb_kind="invoice", qb_id=txn["txn_id"],
                             edit_sequence=txn.get("edit_sequence"), name=txn.get("ref_number"))
        self.record.status = "sent"
        self.record.save()

    # A run that failed, or that your app cancelled.
    def failed(self, event):
        self.record.status = "failed"
        self.record.save()

    # What a running workflow sends along (a sync's pages): taken once per delivery_id.
    def notification(self, event):
        self.log_event(event)
```

```python
run = CreateInvoice.start(invoice, connection)
```

`start` takes a connection QuBe Sync has made (it raises `qubesync.kit.NotConnected` for one with
no `qube_id`). It writes the run's row first, with a new reference, its input and state
`starting`, since a webhook can come before it returns; starts the run with that reference as the
idempotency key and `QUBE_WEBHOOK_URL/runs/<run id>` as its webhook URL; keeps QuBe Sync's
`qube_run_id`, `state`, `run_url` and `cancel_url`; and returns the row.

One run at a time per record, operation and connection: while the record's latest run of that
operation on that connection hasn't ended, `start` starts nothing new and returns that run
(`run.reused` is `True`), first sending its start again, with the same reference and stored
input, when QuBe Sync hasn't confirmed it (no `qube_run_id`, still `starting`). The reference is
the idempotency key, so a double click gets the same run back from QuBe Sync, never a second
invoice. A new reference is made only once the last run has ended. The check and the new row
(its input worked out before it's written) happen under a lock on the connection's row
(`SELECT ... FOR UPDATE`), so two starts at once find the same row.

A start can fail two ways, and they're handled differently:

- **Refused** (QuBe Sync answered 4xx: bad input, a workflow that isn't published) or an input
  that raised: nothing was started. The row is marked `failed`, with the refusal as its `error`
  (`{code: "refused", message, detail}`: a sentence from QuBe Sync's answer, and its status), and
  the error raised; start again. A 409 is the exception: the idempotency key is in use by another
  call still in flight (the other click of a double click), whose start may land, so the row
  stays `starting`.
- **Standard connection**: workflows run only on realtime connections. On one the kit knows is
  standard (`connection.standard()`), `start` raises `qubesync.kit.RealtimeRequired` before
  writing a run or calling QuBe Sync. A start QuBe Sync refuses for that (422, code
  `realtime_required`) keeps its row, as state `realtime_required` with `error`
  `{code, detail}` (QuBe Sync stored nothing), and raises `RealtimeRequired` with QuBe Sync's
  message saying how to upgrade it. Once the connection is upgraded (`connection.refresh_type()`,
  or its next event), `run.retry_start()` or starting again sends it with the same reference.
- **No answer** (a timeout, a 5xx, a dropped connection): the run may have started. The row stays
  `starting`, with its reference and input, and the error is raised. Send it again with
  `run.retry_start()` (or `CreateInvoice.retry_start(run)`), never with a new `start`: a new
  reference would start a second run, and a second invoice.

`retry_start()` resends the same reference as the `Idempotency-Key`, with the same workflow, input
and webhook URL. QuBe Sync answers a repeat of a start it took with the run that start made (201,
`Idempotent-Replayed: true`) and starts nothing; a start it never took starts now. It returns a
run that already has its `qube_run_id` as it is, and refuses (`ValueError`) one that `failed`.

For a record whose link is being checked after a company file change, `start` raises
`qubesync.kit.LinkBeingChecked` (or `LinkNeedsReview`) before anything is written ([A different
company file](#a-different-company-file)).

A `Run` keeps `operation`, `record`, `connection`, `reference`, `revision`, `state`, `outcome`,
`error`, `cancel_reason`, `ended_at`, `headline` (the last event's sentence for a person: show it,
never parse it), and the open `question` and its `links`.
`Run.latest_for(record, "create_invoice")` is a record's newest. Each event is applied under the
run row's lock: one whose reference isn't the run's, or whose `connection_id` isn't its
connection's, is skipped and logged; a notification is taken once; anything else only when its
revision is newer than the last applied. Handlers see `self.record`, `self.run` and
`self.connection`. A handler you don't write logs.

### Plain requests

A workflow is the default: it finds or makes the records an invoice names, checks QuickBooks
before resending after a lost answer, and asks your user when something needs a choice. Use a
plain request (one v2 operation, `Client.queue`) for a one-off query, or a write your app
settles itself: you handle each answer, error and lost answer.

```python
# quickbooks_desktop/find_customer.py
import qubesync.kit


class FindCustomer(qubesync.kit.Request):
    operation = "customer.query"  # a v2 operation id
    slug = "find_customer"

    def params(self):
        return {"full_name": self.record.name}

    # Each answered page: event.response_json["data"], event.page.
    def answered(self, event):
        found = ((event.response_json or {}).get("data") or [None])[0]
        if found:
            self.connection.link(self.record, qb_kind="customer", qb_id=found["list_id"], name=found["full_name"])

    # Every page 1..N is in. Optional.
    def done(self):
        pass

    # error or discarded: show event.error["user_message"]. Never one QuickBooks may have applied.
    def failed(self, event):
        pass

    # QuBe Sync keeps trying (QuickBooks closed, a dialog open). Never resend. Default: logs.
    def retrying(self, event):
        pass

    # QuickBooks may have applied it (event.perhaps_applied): timed_out, or an error whose
    # error_type is outcome_unknown or response_too_large. Default: failed(event). Check
    # QuickBooks before sending a write again; a query can be queued again (page a too-large one).
    def timed_out(self, event):
        pass
```

List it in `operations` with your operations (`"find_customer":
"quickbooks_desktop.find_customer.FindCustomer"`), and queue it:

```python
row = FindCustomer.queue(customer, connection)  # a QueuedRequest
```

`queue` works as `start` does: under the connection row's lock, a request for the same record,
slug and connection that hasn't ended is returned (`row.reused`) rather than queued again, sent
again first, with the same params and `Idempotency-Key`, when QuBe Sync never confirmed it (no
`qube_id`). A new request, with a new key, is made only once the last has ended. The key is the
row's `reference`, saved before the call. A refusal (a 4xx but 409) marks the row `failed` and
raises; a timeout, a 5xx or a 409 leaves it `queued` and raises: queue again, or call
`row.retry_queue()`. `params` that raise mark the row `failed` before anything is sent.
`find_record` works as an operation's.

The request's webhook URL is `QUBE_WEBHOOK_URL/requests/<row id>`. Each delivery is taken once,
by `page_request_id` and `state` (in `qube_request_deliveries`, written in the handler's
transaction), under the row's lock. An event whose `id` isn't the row's `qube_id` is skipped and
logged (request webhooks carry no connection id; before the queue's answer is saved, the first
event's `id` is kept). Pages can come in any order: `done` is called once, when every page from 1
to the one whose `iteration_state` is `done` is in (`not_applicable` is one page). A `retryable`
isn't final, and one that arrives after its page's answer is skipped.

`timed_out(event)` gets every final event QuickBooks may have applied though no answer says so
(`event.perhaps_applied`): state `timed_out`, or state `error` with `error_type`
`outcome_unknown` (the Web Connector reported an error mid-write) or `response_too_large`
(QuickBooks ran it, but its answer was too big to keep). The row's `state` stays what QuBe Sync
sent (`timed_out` or `error`). Look in QuickBooks before sending a write again. A query is safe to
queue again; page a `response_too_large` one (`iterator` and a smaller `max_returned`), or narrow
it. `failed(event)` gets the rest: other errors and `discarded`.

A `QueuedRequest` keeps `operation`, `record`, `connection`, `reference`, `qube_id`, `params`,
`state` (`queued`, `retryable`, `response_received`, `error`, `timed_out`, `discarded`, or
`failed` for a refused queue), `error` (the webhook's), `pages_answered`, `last_page` and
`ended_at` (`ended()`, `done()`). It never keeps a response body: your handler stores what it
needs. A delivery whose handler raises rolls back with it, so the job's retry runs it again.

### Run status

The kit keeps every ending on the run row before your handler runs, under the same lock:
`state`, `outcome`, a failure's `error` (as the event carried it: a sentence, or its code,
message and detail), a cancel's `cancel_reason`, and `ended_at`. `run.ended()`, `run.failed()` and
`run.cancelled()` say which (a run that completed on a `cancelled` outcome counts as cancelled),
and `run.summary_text` says it in a few words for your user: "Added to QuickBooks", "Done",
"Couldn't sync", "Cancelled", "Needs your answer", "Sending to QuickBooks", "Still waiting for
QuickBooks" or "Syncing with QuickBooks" (the words are the `messages` setting's: see [Wording and
translations](#wording-and-translations)). `run.reason_text` says why it failed or was cancelled,
as a sentence (the error's message, or the reason your app gave), and `None` otherwise
(`run.error_message` and `run.error_detail` are a failure's parts).

A start QuBe Sync hasn't confirmed for a minute (`run.unconfirmed()`) reads "Still waiting for
QuickBooks", and the template offers "Try sending again", posting to `qube/runs/<id>/retry_start`.

A run QuBe Sync confirmed that has had no news for 10 minutes, running or waiting on a question
this app never received (`run.looks_stuck()`), may have lost a webhook (the app was down longer
than QuBe Sync's retries). The template then says "No update from QuickBooks for a while."
(`.qube-run-quiet`) and offers "Check for updates" (`.qube-redeliver`), posting to
`qube/runs/<id>/redeliver`, which asks QuBe Sync to send the run's latest event again; it comes
back through the webhook route, and one already applied is skipped by its revision.

While the connection a record waits on is stalled (`status` `stalled`, with its `stall_reason`), a
status waiting on QuickBooks (`sending`) reads "Waiting for QuickBooks" with a warning dot, says why
and what to do (`qubesync/run_status/stall.html`: the Web Connector isn't checking in, or it can't
open QuickBooks), and offers no "Check for updates": the cause is known. A question waiting on your
user isn't affected.

Show the record's status, and its question, on its page:

```django
{% load qubesync %}
{% qube_run_status invoice "create_invoice" %}
{% qube_run_status invoice "create_invoice" connection=connection %}   {# one company file #}
{% qube_question invoice "create_invoice" %}
```

```jinja
{{ qube_run_status(invoice, "create_invoice") }}     {# Flask; connection=... too #}
{{ qube_question(invoice, "create_invoice") }}
{{ qube_run_status(request, invoice, "create_invoice") }}   {# FastAPI, after add_templates #}
```

The status reads the record's [sync status](#sync-status) on `connection`, else on the connection
its latest run went out on, and shows its summary (`.qube-run-summary`, inside
`.qube-run-status.qube-sync-<status>.qube-run-<state>`, with `data-qube-sync-status`) and, for a
failure or a cancel, why (`.qube-run-reason`) and the error's detail (`.qube-run-error-detail`);
nothing before it's sent. Its pieces are `qubesync/run_status/*`: see [Styling](#styling).

An answer, a start retry or a redelivery that can't go through goes back to the page with why,
which whichever template comes first shows once (`.qube-error`): Django keeps it in the session,
Flask in its session (so it needs a `SECRET_KEY`; without one the route answers the message as
text with its status, 409 or 422), and FastAPI in `request.session` with Starlette's
`SessionMiddleware`, else in a `qubesync_error` cookie that lasts 60 seconds and that the error
piece clears with a one-line inline script (with your `csp_nonce`) once it's shown.

The question shows the open question of that record's latest run of that operation, and nothing
when that run isn't asking. Each choice is a form posting to the run's question route with your
CSRF token (Django's; Flask-WTF's `csrf_token()`; a `csrf_token` you pass FastAPI's), and a record
field's box searches through your app, so the API key never reaches the browser. Its search boxes
and rows fields need the behaviour script (`qube_assets` in your layout). Its pieces are
`qubesync/question/*`. `question_context` and `run_status_context` in each adapter give their
context for an `{% include %}`: `question` (a `QuestionView`, or `None`), `prompt` (as QuBe Sync
sent it), `action` and `error`; `run_status` (a `RunStatusView`) with `sync`, `status`, `run`,
`summary`, `state`, `detail`, `retry_action`, `redeliver_action` and `error`.

A field with a fixed list (`enum`) shows as a select. A rows field (`add_transaction`'s one
question for every record QuickBooks doesn't have) shows as a block per record, never a table and
never scrolling sideways: the record's name, its choice (an enum column of up to three options,
such as create or use, as a segmented control), then only the fields its answers so far call for
(each column shown while its `when` holds), stacked, a search per record column (sent with the
row). With two records or more the script shows one at a time ("1 of 3", Back, Next). "Set all
to:" sets that choice on every record, and "Use for the other records too" under a filled search
or select copies it to the other records that ask it and are still empty, and says so. Its inputs
are `data[<field>][<row key>][<column>]`, and its answer `{"records": {row key: {column: value}}}`
(`qubesync.kit.rows_data`; a boolean column true or false).

### Styling

The templates render plain, semantic HTML with `qube-` classes. Make them match your app three
ways, from least to most work; [the storyboard](#the-storyboard) shows every screen at once while
you do.

#### 1. The stylesheet and its variables

```django
{# Django: your base template's <head> (django.contrib.staticfiles serves the files) #}
{% load qubesync %}{% qube_assets stylesheet=True %}
```

```jinja
{{ qube_assets(stylesheet=True) }}            {# Flask, after init_app #}
{{ qube_assets(request, stylesheet=True) }}   {# FastAPI, after add_templates #}
```

`qube_assets` writes the behaviour script's tag (`question.js`, deferred; Django adds
`request.csp_nonce` when django-csp sets one, Flask and FastAPI take `csp_nonce=`) and, with
`stylesheet=True`, the opt-in stylesheet's (`qubesync.css`). Django serves them as static files
(`qubesync/question.js`, `qubesync/qubesync.css`, so `collectstatic` picks them up); Flask and
FastAPI at `GET qube/assets/<name>`. Elsewhere, serve the two files from
`qubesync.kit.STATIC_DIR`. Without `stylesheet=True` nothing of ours styles your page.

Every rule in `qubesync.css` is inside `:where()`, so it has no specificity, and it all sits in
the `components` cascade layer, after declaring `@layer theme, base, components, utilities;`
(Tailwind's order). Your unlayered CSS and your utility classes win (Tailwind v4's utilities
included, so `ui_classes` can change a padding or a background), and a reset in `base` (Tailwind
v4's preflight) doesn't strip it. Tailwind v3's preflight is unlayered and does reset borders,
button backgrounds and paddings: give those pieces classes, or use v4. It has no reset and no
global styles. Theme it with CSS variables on `:root` or any element
around the screens:

```css
:root {
  --qube-accent: #4f46e5;      /* the primary button, focus rings, highlights; default: a calm blue */
  --qube-accent-text: #fff;    /* text on the accent */
  --qube-border: #e5e7eb;      /* hairlines; default: the text colour, faded */
  --qube-control-border: #d1d5db; /* inputs and secondary buttons */
  --qube-radius: 8px;          /* cards; controls take 2px less */
  --qube-gap: 16px;
  --qube-font: inherit;        /* default: the system font stack */
  --qube-font-size: 0.875rem;
  --qube-muted: #6b7280;
  --qube-error: #c2410c;
  --qube-success: #15803d;     /* the status dot once it's in QuickBooks */
  --qube-warning: #d97706;     /* the status dot while it needs an answer or waits on a stalled connection */
  --qube-surface: #fff;        /* cards, inputs, the matches; default: Canvas */
  --qube-max-width: 52rem;     /* the question card */
}
```

Light and dark follow your page's `color-scheme`: with `color-scheme: light dark` (or `dark`) on
your page, the accent and status colours take their dark-mode shades and the surfaces follow
`Canvas`. An app whose dark mode is a class should set `color-scheme: dark` with it, or set the
variables there. Motion is short (transform and opacity only), and with `prefers-reduced-motion:
reduce` the movement goes.

#### 2. Class hooks

The `ui_classes` setting adds your CSS framework's classes beside the `qube-` ones, by piece:

```python
qubesync.kit.configure(ui_classes={  # Tailwind
    "button": "rounded-md bg-indigo-600 px-3 py-2 text-sm font-semibold text-white",
    "input": "rounded-md border border-gray-300 px-3 py-2 text-sm",
})
qubesync.kit.configure(ui_classes={  # Bootstrap
    "button": "btn btn-primary", "button_secondary": "btn btn-outline-secondary", "input": "form-control",
    "select": "form-select", "checkbox": "form-check-input mt-0", "label": "form-label",
    "error": "alert alert-danger", "status": "alert alert-light", "search_result": "list-group-item list-group-item-action",
})
```

| Piece | Where |
| --- | --- |
| `question` | the question's `<section>` |
| `message`, `details` | its sentence, its label/value table |
| `choice` | each choice's `<form>` |
| `button`, `button_secondary`, `button_ghost` | the one primary button (the first offered record's "Use this one", a form choice's submit, or a plain question's first choice; the retry button), the secondary ones (other records, a decline, other exits, later forms, "Check for updates", "Set all to"'s), and cancel (`button_ghost`; without one it takes no host class, keeping the kit's quiet look) |
| `picks`, `pick`, `pick_detail`, `pick_action` | the picks' list, each pick's option row (never `button`), its detail and lines, its "Use this one" |
| `choice_footer`, `choice_divider`, `choice_actions` | the exits' row; the "or" between picks and a form; a form choice's button row |
| `choice_detail`, `choice_description` | a choice's detail (in its button) and description |
| `field`, `label` | a field's wrapper and its label (and the rows field's) |
| `input`, `select`, `checkbox` | text, number and search inputs; selects; checkboxes |
| `search`, `search_results`, `search_result` | a search box's wrapper, its matches' container, each match (made by the script) |
| `rows`, `row`, `row_header`, `row_fields` | a rows field's list of records, each record, its name, its fields |
| `segmented`, `segment` | a record's choice as a segmented control, each option |
| `use_for_all` | the "Use for the other records too" button under a field |
| `status`, `summary`, `reason`, `detail` | the run status, its few words, why, a failure's detail |
| `stall` | why it waits on a stalled connection |
| `error` | a one-shot error |

Values are a string or a list of them. An unknown piece raises when `configure` runs, naming these
(`qubesync.kit.UI_PIECES`). The pieces call `qube_classes(piece, "qube-...")` (Django: `{% qube_classes
"piece" "qube-..." %}`) for their classes.

#### 3. Replacing a piece

Each piece is a small template. Put a file at the same path in a template directory searched
before the package's (Django: `DIRS`, or an app above `qubesync.django` in `INSTALLED_APPS`;
Flask: your app's `templates/`; FastAPI: the `Jinja2Templates` you pass `add_templates`) and yours
renders; everything else stays ours. An override copied from an earlier version must be
updated when the kit's layout changes: one of `qubesync/question/question.html` from 0.4.0 drops
the choices 0.5.0 lays out apart (`question.searches`, `alongside`, `disclosed`). The entry points (`qube_question`, `qube_run_status`,
`qubesync/question.html`, `qubesync/run_status.html`) don't change. Django and Jinja ship the same
pieces at the same paths.

| Template | Reads | Renders |
| --- | --- | --- |
| `qubesync/question/question.html` | `question` | the section: error, message, details, choices by where they show |
| `qubesync/question/message.html`, `details.html` | `question` | the sentence; the label/value rows |
| `qubesync/question/picks.html`, `pick.html` | `question`; `question`, `choice` | the picks' list; one pick, a form posting `choice` (an offered record's "Use this one" its only target; a search's slot, `choice.slot`, hidden until the script fills it) |
| `qubesync/question/choice.html` | `question`, `choice`, `exits`, `detached` | a form or exit choice: a form posting `choice` and `data[...]` with your CSRF token; a form choice ends in its button row, holding `exits` (the joined form's); `detached`, only the form, for a button elsewhere |
| `qubesync/question/submit.html`, `exit_button.html` | `choice`; `exit_choice` | a choice's own submit; an exit's button in a form's row (`form=`) |
| `qubesync/question/inline_search.html` | `question`, `choice` | a search under offered records: its box alone, no submit |
| `qubesync/question/disclosure.html` | `question`, `choice` | a form behind "or <its label>…" after a promoted row (a name clash's rename) |
| `qubesync/question/footer.html` | `question` | the exits' row: cancel at the start, the rest at the end |
| `qubesync/question/field.html` | `field`, `control` | a field's wrapper and label around its control (HTML) |
| `qubesync/question/fields/text.html`, `number.html`, `boolean.html`, `select.html`, `search.html`, `rows.html` | `field` | one field, by `field.type` |
| `qubesync/question/rows/row.html` | `rows`, `row` | one record: its name, its choice, its fields |
| `qubesync/question/rows/cell.html` | `cell` | one field of a record (shown while its `when` holds), or what it already has |
| `qubesync/question/rows/segmented.html` | `field` | a short enum as a segmented control (radios posted as `field.input_name`) |
| `qubesync/run_status/status.html` | `run_status` | the status: summary, the error, detail, buttons (only the error before it's sent) |
| `qubesync/run_status/summary.html`, `detail.html`, `stall.html`, `retry.html`, `redeliver.html` | `run_status` | each part (`stall.html` while its connection is stalled) |
| `qubesync/error.html` | `message` | a one-shot error |

The field pieces build their control and include `field.html` with it (Jinja: `{% set control
%}...{% endset %}`; Django: `{% qube_capture as control %}...{% endqube_capture %}`). The values
they read are view-models, plain Python objects in `qubesync.kit`. Their fields are the contract,
kept stable across versions (qube_rails' names, in snake_case, without its `?`):

- `QuestionView`: `picks`, `searches`, `alongside`, `forms`, `disclosed`, `exits`, `plain`,
  `joined_form` (see below), `form_rows` (each form with `divided` and its `exits`, for a template
  that can't call), `offered_count`, `matches`, `roles`, `divided(choice, n)`,
  `mid_sentence(label)`, `ui_text(key, **values)`, `error_id`, `message`, `details` (each
  `label`, `value`), `choices`, `token`, `action_url`, `search_url`, `error` (QuBe Sync's refusal,
  or `None`), `refused_choice` and `refused_values` (a refused answer's, for this question),
  `prompt` (as QuBe Sync sent it).
- `ChoiceView`: `id`, `role` (QuBe Sync's: `pick`, `search`, `decline`, `cancel`, `answer`, or
  `None`), `label`, `title`, `action`, `detail`, `lines`, `facts` (each `label`, `value`),
  `description`, `fields`, `index`, `action_url`, `cancel` (and `secondary`, the same), `kind`
  (`"pick"`, `"form"` or `"exit"`), `style` (its button's: `"primary"`, `"secondary"`,
  `"ghost"`, or `None` for a pick that's a button whole), `button_piece` (its `ui_classes`
  piece), `form_id`, `label_id`, `rows`, `waits_for_pick`, `refused`, `row` (it says what it is
  as a row), `detail_parts(text=None)`, `line_parts`, `disclose_text`, `data` and `slot` (a
  `PickedView`, the row a search box's pick fills).
- `FieldView`: `name`, `input_name` (post your value under it), `dom_id`, `type` (`text`,
  `number`, `boolean`, `select`, `search` or `rows`), `label`, `required`, `optional` (its label
  says "(optional)"), `options` (a select's, each `value` and `label`), `option_rows`, `value`
  (what it starts with: a column's default, or what a refused answer had) and `text_value`,
  `selected(option)`, `invalid` and `error_id` (in a refused answer: `aria-invalid`, described by
  the refusal), `inline` and `placeholder` (a search box under offered records), `kind` (a
  search's record kind), `search_url`, `search_field`, `row_key`, `when`, `rows` (a `RowsView`),
  `disabled`, `template`, and `labelled`, `cell` (a rows field's) and `segmented` (a cell's enum
  of up to three options).
- `RowsView`: `name`, `label`, `input_name`, `search_url`, `columns` (FieldViews), `rows`,
  `set_all` (the column "Set all to:" sets, or `None`), `ui_text(key, **values)`, `step_text`. `RowView`: `key`, `label`, `detail`,
  `values`, `values_json`, `index`, `header_id`, `cells` (the columns it asks or already has a
  value for), `segmented_cells`, `field_cells`. `CellView`: `column`, `label`, `field` (`None` for
  a value the record already has), `preset` (that value, read-only), `when`, `when_json`,
  `hidden`, `required` (the column's; a hidden field isn't required until shown), `segmented`.
- `RunStatusView`: `status` (`not_sent`, `sending`, `needs_answer`, `in_quickbooks`, `done`,
  `failed`, `cancelled`), `state` (the run's), `summary` (a few words, for the pill), `reason` (why
  it failed or was cancelled, a sentence), `detail`, `quiet_text`, `retry_url` and
  `redeliver_url` (`None` when the button doesn't apply; post to them), `error`, `stall` (the
  stalled connection's reason, such as `"not_checking_in"` or `"quickbooks_unavailable"`, while a
  `sending` status waits on it; else `None`), `stall_text`, `headline` (an ended run's sentence
  for a person, when `reason` doesn't already say why), `with_errors` (an outcome such as
  `pushed_with_errors`), `visible`, `css_class` (with `qube-connection-stalled` then, and
  `qube-run-with-errors`; the element also gets `data-qube-stall="<reason>"`).
  `RunStatusView.from_sync(sync, retry_url_for, redeliver_url_for, error=, connection=)` takes the
  connection the page is about, else the latest run's.

Choices show by the `role` QuBe Sync sends with each (`data-qube-choice-role` on the form),
qube_rails 0.3.0's layout:

- **Offered records, a decline and a search at once.** The offered records (`role: pick`) are
  option rows on a quiet fill, with no heading of their own (the question's message says what
  they are); each ends in a "Use this one" button, the row's only target, described by the
  record's name. Without a decline the first record's is the main action; beside a decline every
  record's button and the decline are secondary. A decline that says what it is as a row (title,
  action, lines: "Riverbend · new customer in QuickBooks · Add as new") is a row among the
  records; any other ("None of these") is a button just under them (`question.alongside`).
- **A search beside offered records** is its box alone under them ("Search QuickBooks…",
  `question.searches`), with no submit: picking a match answers nothing yet. The match shows as
  a row like the offered ones (a slot rendered hidden and empty, `PickedView`), focused, and the
  box empties for another search. A search that finds nothing makes the decline the main action.
  Without offered records a search is a section of its own, its "Use this one" shown once a match
  is picked.
- **A name clash leads with the existing record**: a choice about one record (`title`, `action`,
  `lines`, `facts`) shows as a row, "Use existing" the main action, and adding it under another
  name waits behind "or add it under another name…" (`question.disclosed`, a `<details>`).
  Opened, its submit is the main action; a refusal of its answer opens it.
- **One button row.** A form choice ends in a button row: cancel at the start, as a ghost; the
  submit at the end. With one form, no picks and no exit with a description
  (`question.joined_form`), the exits' buttons join that row, submitting their own hidden forms
  through `form=`, so it works without the script. Otherwise the exits have their own row, laid
  out the same way, stacked with cancel last when they have descriptions.
- **A rows field one record at a time**: with two records or more the script shows "1 of 3",
  Back and Next in the form's button row, and the submit on the last record only. Every record
  stays in the form, so the answer is still one post. It needs the script: it and its submit are
  hidden until the script runs, with a `<noscript>` line saying so. A column's `default` starts
  chosen. "Use for the other records too" fills the others' empty field and says so.
- Without roles (an older QuBe Sync), choices show by their shape: an id ending `:<n>` with no
  fields is a pick (a quiet row, a button whole), a choice with fields a form (the first one's
  submit the one filled button), the rest exits.

A field that isn't required says "(optional)" after its label (not a checkbox), and a select
starts on "Choose…". No submit or Next is disabled: the browser's own validation says what's
missing. A refused answer (422) comes back in the question with what was typed in its simple
fields (text, number, select, checkbox), marked `aria-invalid` and described by the refusal; with
a session it's kept under `qubesync.kit.REFUSAL_KEY` (at most 1,000 characters of values, so it
fits a cookie session); FastAPI without sessions keeps it in a cookie of its own
(`REFUSAL_KEY`), HttpOnly and signed with the webhook secret, shown once per process and gone in a
minute or on the next of the kit's routes. A screen never
shows more than one filled button (a closed disclosure's aside). The form gets
`data-qube-choice-kind`, the button `data-qube-button` (its style).

A field override posts its value as `field.input_name`, so the route reads it as it reads ours: a
checkbox `"true"`, a number as typed, a rows cell `data[<field>][<row key>][<column>]`.

#### The behaviour script

`question.js` is qube_rails 0.3.0's script, unchanged: one set of listeners on `document`, keyed only on
`data-qube-*` attributes, so it works on any markup that carries them, needs no build and no CSP
nonce (it's a file, not an inline script), and loads once however often it's included. Its
contract (the search box, the rows field, a form whose required fields are all searches, the
storyboard's copy buttons) is qube_rails' README's "The behaviour script". A custom combobox can
skip it: `GET <question.action_url>/search?field=<field>&q=<empty, or 2 to 100 characters>[&row=<row key>]`
answers `[{"value", "label", "detail"}]` (at most 20, behind your sign-in); post the picked `value`
under `field.input_name`.

### Wording and translations

Everything the screens say to your users is in `qubesync.kit.MESSAGES` (qube_rails' I18n keys,
English). Nothing names QuBe Sync: to your users it's QuickBooks. To reword or translate a string,
set its key in the `messages` setting (dotted, or nested as in a locale file); a key you don't set
keeps the English:

```python
qubesync.kit.configure(messages={
    "status.running": "Syncing with your accounts",
    "errors": {"unreachable": "Couldn't reach the accounting sync just now. Try again in a minute."},
})
```

| Key | English | Where |
| --- | --- | --- |
| `status.in_quickbooks` | In QuickBooks | the status, linked |
| `status.added` | Added to QuickBooks | the status, an add that completed |
| `status.done`, `status.done_with` | Done; Done: %{outcome} | the status, completed |
| `status.done_with_errors` | Done, but some didn't go through | the status, completed on an outcome such as `pushed_with_errors` |
| `status.realtime_required` | This company file's connection needs an upgrade to realtime before this can sync. | the status, a start refused as `realtime_required` without QuBe Sync's own words |
| `status.cancelling` | Cancelling… | the status, after a cancel is posted, until the run's next event |
| `status.failed` | Couldn't sync | the status, failed (why is `reason_text`, below it) |
| `status.not_started` | it couldn't be sent | a failure's message for a start that never went out |
| `status.cancelled` | Cancelled | the status, cancelled (the reason, if any, below it) |
| `status.cancel_reason` | it was stopped before it finished | `run.cancel_reason_text` with no reason |
| `status.needs_answer` | Needs your answer | the status, asking a question |
| `status.starting` | Sending to QuickBooks | the status, just started |
| `status.unconfirmed` | Still waiting for QuickBooks | the status, a start unconfirmed for a minute |
| `status.running` | Syncing with QuickBooks | the status, running |
| `status.quiet` | No update from QuickBooks for a while. | above the redeliver button |
| `status.check_for_updates` | Check for updates | the redeliver button |
| `status.try_again` | Try sending again | the retry button |
| `status.waiting_for_quickbooks` | Waiting for QuickBooks | the status while its connection is stalled |
| `status.stalled.not_checking_in`, `.quickbooks_unavailable`, `.other` | (a sentence each) | why, by the stall's reason |
| `errors.not_starting` | This was already sent, so there's nothing to try again. | a retry of a start that isn't waiting |
| `errors.not_quiet` | This was updated recently. Check again in a few minutes. | a redeliver of a run that isn't quiet |
| `errors.no_update_yet` | There's no update yet. Check again in a few minutes. | a redeliver with nothing to send (409) |
| `errors.checked_just_now` | That was checked a moment ago. Try again in a minute. | a redeliver asked too soon (429) |
| `errors.unreachable` | Couldn't reach QuickBooks' sync service just now. Try again in a minute. | a redeliver QuBe Sync didn't answer |
| `errors.disconnect_unreachable` | Couldn't reach QuickBooks' sync service just now. Try disconnecting again in a minute. | a disconnect QuBe Sync didn't answer |
| `errors.still_syncing` | Something is still syncing with this company file. Let it finish, or answer its question, then disconnect. | a disconnect while work is going |
| `errors.question_changed` | This question changed after the page loaded, so your answer wasn't sent. The page now shows the latest. | an answer to a changed question |
| `errors.question_moved_on` | This question was already answered or has changed, so your answer wasn't sent. If QuickBooks needs anything else, it will ask here. | an answer QuBe Sync says came too late (409, or a 400) |
| `connection.set_up_again`, `connection.use_different_company_file` | Set up QuickBooks again; Use a different company file | `qube_manage_connection`'s buttons |
| `connection.review_links.intro`, `.renamed`, `.same`, `.not_same` | This company file has these records under other names. …; %{record} “%{old_name}” is “%{new_name}” in QuickBooks now.; Same record; Not the same | `qube_review_links` |
| `status.company_file_changed` | its connection was switched to another company file | an old file's run's cancel reason |
| `errors.answer_refused`, `errors.answer_refused_with` | That answer couldn't be used. Check it and try again.; That answer couldn't be used: %{detail} | an answer QuBe Sync refused (422) |
| `question.set_all` | Set all to: | before a rows field's buttons that set every record's choice |
| `question.use_for_all` (`.one`, `.other`) | Use for the other record too; Use for the other %{count} records too | under a filled field other records ask too (a plain string for the key still works) |
| `question.used_for_all` (`.one`, `.other`) | Also filled in on the other record.; Also filled in on the other %{count} records. | after it's pressed |
| `question.choose`, `question.optional` | Choose…; (optional) | a select's first option; after a label that isn't required |
| `question.needs_script` | Answering this needs JavaScript. … | a rows field without the script |
| `question.step`, `question.back`, `question.next` | %{position} of %{count}; Back; Next | a rows field's steps |
| `question.disclose_choice`, `question.search_quickbooks` | or %{label}…; Search QuickBooks… | a disclosed form's summary; a search box under offered records |
| `question.search_changed` | This question has changed. Reload the page to see the latest. | a search answered 409 |
| `question.or` | or | between picks and a form choice |
| `question.use_pick` | Use this one | at the end of each pick's row |
| `question.pick_a_match` | Pick one of the matches. | a search box with text but no pick, on submit |
| `question.no_matches`, `question.searching`, `question.search_failed` | No matches; Searching…; Search isn't available right now. Try again in a moment. | the search box's matches |

`qubesync.kit.t(key, **values)` looks one up as the templates do (`%{name}` filled from
`values`). A question's own words (its message, details, choices and field labels) are QuBe Sync's
prompt, in English. The route constants (`qubesync.kit.CHANGED`, `NOT_STARTING` and the rest) are
these keys. The setting is one dict for the process: to translate per request, render with your
own pieces, or set the words for your one language.

### The storyboard

`GET qube/storyboard` shows every screen your users can meet, from sample data, in your own
layout, so your CSS and `ui_classes` apply: the run status (not sent, starting, an unconfirmed
start with its retry button, running, waiting on a stalled connection (QuickBooks not checking in,
or closed), waiting for an answer, looking stuck with its redeliver button, in QuickBooks, done,
failed with its detail, cancelled), the one-shot error, and a question of each kind (a near match,
a record search, a pick from a list, a fixed list, number and yes/no fields, a name clash, a lost
answer, a missing customer, records not in QuickBooks yet, and a refused answer). Each screen is a
section with the screen on a flat canvas, a note and its "Override files" (the templates to
replace for it, each with a Copy button); the canvas can be shown as your page is, light or dark.
`GET qube/storyboard/<screen>` shows one.

It's on while the `storyboard` setting is true (by default in development: Django `DEBUG`, Flask
and FastAPI `app.debug`), behind your sign-in. It fills the block `content` of the
`storyboard_layout` setting's template (your base template, which should include `qube_assets
stylesheet=True`), else a page of its own with the stylesheet. FastAPI renders it with the
templates you last passed `add_templates`. It calls nothing: its searches answer from the samples
(`qubesync/kit/storyboard/*.json`, qube_rails' samples, prompts shaped as QuBe Sync sends them),
its forms post to a no-op that comes back with "Storyboard: nothing was sent.", and no row is
written.

### Sync status

Where one of your records stands with QuickBooks, per connection and operation, worked out from
the kit's own rows (the record's runs, its link in `qube_quickbooks_records`) and never stored, so
your tables need no status column:

```python
status = connection.sync_status(invoice, "create_invoice")   # a qubesync.kit.SyncStatus
status.status        # "not_sent", "sending", "needs_answer", "in_quickbooks", "done", "failed" or "cancelled"
status.qb_id         # its QuickBooks id on this connection, when it's linked
status.error         # a failed run's error
status.retry         # whether starting again makes sense (failed or cancelled, and not linked)
status.offer_start   # whether the page offers its start button: not_sent, done, or a retry
                     # (except a realtime_required refusal, whose status block has its own Try again)
status.unconfirmed   # a start QuBe Sync hasn't confirmed: run.retry_start()
status.summary_text  # "In QuickBooks", "Needs your answer", "Couldn't sync", or None
status.run and status.run.reason_text   # why it failed or was cancelled, a sentence, or None
status.run, status.link
```

Show the record's start button from `offer_start`, not from whether it's in QuickBooks, so it's
hidden while a run is sending or waiting on an answer:

```django
{% load qubesync %}{% qube_sync_status invoice "create_invoice" connection=connection as sync %}
{% if sync.offer_start %}<form method="post" action="{% url 'send_invoice' invoice.pk %}">{% csrf_token %}<button>Send to QuickBooks</button></form>{% endif %}
```

Per connection, since an invoice can be in one company file and not another.
`qubesync.kit.SyncStatus.latest(invoice, "create_invoice")` reads it on the connection the latest
run went out on, for a page that doesn't say which (`not_sent` with no run).

When the run and the link disagree, the newest word wins:
1. a latest run that hasn't ended: `sending` (an unconfirmed start too) or `needs_answer`;
2. a latest run that failed or was cancelled after the link was made, or with no link:
   `failed` or `cancelled`;
3. a link: `in_quickbooks`, always with its `qb_id`;
4. a latest run that completed and linked nothing (an operation that doesn't link its record):
   `done`, which a new start may follow;
5. otherwise `not_sent`.

For list pages and filters, the connection narrows a model of yours, or your ORM's query of one
(a Django `QuerySet`; a SQLAlchemy `Query` or `select()`), in one query each: an `EXISTS` on the
kit's tables, by your primary key as text, on indexes the kit's migrations add.

```python
connection.not_in_quickbooks(Invoice.objects.filter(account=account))
connection.in_quickbooks(Invoice)
connection.needing_answer(Invoice, "create_invoice")
connection.sending(Invoice, "create_invoice")   # starting or running
```

### Django

```python
# settings.py
INSTALLED_APPS += ["qubesync.django"]

# urls.py
urlpatterns += [path("", include("qubesync.django.urls"))]
```

```bash
python manage.py migrate qubesync
```

- `quickbooks_desktop/config.py` is imported when the apps are ready (or set `QUBESYNC_CONFIG`
  to another module's dotted path).
- Onboarding, the questions, the start retry and the redelivery are behind `login_required` and
  Django's CSRF middleware. With another sign-in, include `qubesync.django.urls.patterns(sign_in=your_decorator)`:
  `path("", include((qubesync.django.urls.patterns(sign_in=staff_only), "qubesync")))`. The
  routes are named in the `qubesync` namespace (`reverse("qubesync:connections")`).
- The webhook views are `csrf_exempt` and read the raw body from the request's stream, so
  `DATA_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB by default) doesn't cap them.
- Each event is applied in `transaction.atomic` with the row read again under
  `select_for_update`. `record_type` keeps your model's label (`myapp.Invoice`).
- `{% qube_assets stylesheet=True %}` in your base template's `<head>`; the files are the app's
  static files (`django.contrib.staticfiles`). The storyboard is at `qubesync:storyboard` and
  `qubesync:storyboard_screen`.

### Flask

```python
# app.py
import quickbooks_desktop.config  # its qubesync.kit.configure(..., db_session=db.session)
import qubesync.flask
from flask_login import login_required

qubesync.flask.init_app(app, sign_in=login_required)
```

- `qubesync.flask.blueprints(sign_in=None, url_prefix=None)` returns the three blueprints
  (`webhooks`, `connections`, `questions`) to register yourself; `sign_in` goes on all but the
  webhooks.
- With Flask-WTF's `CSRFProtect` set up before the blueprints are registered, the webhooks
  blueprint is exempted; set up after, call `csrf.exempt(bps.webhooks)`. A `MAX_CONTENT_LENGTH`
  under 5 MB refuses large webhooks first.
- `record_type` keeps your model's module and class (`myapp.models.Invoice`), which the kit
  imports to find the row again.
- `init_app` registers `qube_assets(stylesheet=False, csp_nonce=None)` for your layout's
  `<head>`, and `qube_classes` and `qube_t`, which the pieces call (they also come in each
  template's context, so `blueprints()` alone works).

### FastAPI

```python
# main.py
import quickbooks_desktop.config  # its qubesync.kit.configure(..., db_session=Session)
import qubesync.fastapi

app.include_router(qubesync.fastapi.router(dependencies=[Depends(signed_in)]))
# or qube = qubesync.fastapi.routers(), and include qube.webhooks, qube.connections and
# qube.questions where you like
```

- Your sign-in dependency puts the user where `current_account` reads it (`request.state.user`,
  say). FastAPI has no CSRF protection of its own: pass the templates a `csrf_token` for yours.
- `db_session` is a `scoped_session`. The database and the calls to QuBe Sync run on a worker
  thread, which removes its session when the route is done. Answers read a form
  (`python-multipart`, in the extra).
- `add_templates(templates)` registers `qube_assets(request, stylesheet=False, csp_nonce=None)`,
  `qube_classes` and `qube_t` too, and is what the storyboard renders with. The assets are on the
  webhooks router, behind nothing.

### Another framework

`qubesync.kit.receive`, `connect`, `onboarding`, `disconnect`, `answer`, `search`,
`retry_start`, `redeliver`, `storyboard_search` and `storyboard_answer` do each route's work and return a `Reply` (`status`, and `text`, `json` or
`location`); an adapter reads the request, calls one, and writes the response. A `Reply` with an
`error` is a redirect back whose message the adapter keeps for the page (or, when it can't,
answers its `fallback` instead). `qubesync.kit.question_context` and `run_status_context` are the
templates' context, taking that message as `error`; `storyboard_page(key, url_for)` is the
storyboard's, `asset(name)` a static file's path and type, and the pieces need `qube_classes` and
`qube_t` (`qubesync.kit.t`) in their context.

### What isn't ported

qube_rails tells a record's pages to refresh (Turbo 8 page refreshes over Action Cable) when an
event changes its run. Django, Flask and FastAPI have nothing that does that out of the box, so
the kit doesn't: a reload shows the next question or the ending. For the same reason a
connection's stall, resume or company file change doesn't refresh its records' pages.
`qube_assets` doesn't add `data-turbo-track` (a Turbo Drive concern). The wording is one dict for the
process (the `messages` setting), not Rails I18n's per-request locales.

### Storage

Rows go with their run: deleting a run deletes its notifications, and deleting a plain request
its deliveries. Disconnecting a connection deletes its runs and requests. Runs are kept until you
say otherwise. To prune ended ones, set `prune_runs_after` and schedule
`qubesync.kit.prune_runs()` once a day (cron, Celery beat):

```python
qubesync.kit.configure(prune_runs_after=datetime.timedelta(days=90))

@app.task
def prune_qube_runs():
    qubesync.kit.prune_runs()
```

It deletes only ended runs (`Run.prunable(older_than)`: completed, failed or cancelled, by
`ended_at`, or `updated_at` for a run that failed before it started) and ended plain requests
(`QueuedRequest.prunable(older_than)`), with their notifications and deliveries, in batches of
500, never within a day of their end: a webhook for a deleted row answers 404, which QuBe Sync
retries for hours. What a record's page shows stays right: `in_quickbooks` comes from
`qube_quickbooks_records`, which are never pruned, and a sync's next `since` from
`qube_sync_marks` (`connection.last_synced_at(workflow)`, or `self.last_synced_at()` in an
operation: when the connection's last completed run of that workflow started, aware UTC), which
each completed run moves forward, never back. A pruned run's record whose run had failed, or
completed without a link, shows `not_sent` again.

## v1 (legacy)

The `QubeSync` class calls the v1 API (`/api/v1`) and reads `QUBE_API_KEY`, `QUBE_URL` and
`QUBE_WEBHOOK_SECRET` from the environment. It still works, but use the [v2 client](#v2-client)
for new code.

### Quick Start

#### Environment Setup

Set your QubeSync credentials:

```bash
export QUBE_API_KEY="your_api_key_here"
export QUBE_WEBHOOK_SECRET="your_webhook_secret_here"
export QUBE_URL="https://qubesync.com/api/v1"  # Optional, defaults to this
```

#### Basic Usage

```python
from qubesync import QubeSync, RequestBuilder

# 1. Create a connection
connection = QubeSync.create_connection({
    "name": "My Customer Inc.", # optional (will populate from QuickBooks on first sync if blank)
    "redirect_url": "https://your-app.com/qbd-setup/callback"
})

# 2. Build a request using the DSL
request = RequestBuilder(version="16.0")
with request as r:
    with r.QBXML() as qbxml:
        with qbxml.QBXMLMsgsRq(onError='stopOnError') as msgs:
            with msgs.CustomerQueryRq(requestID='customer_123', iterator='Start') as query:
                query.MaxReturned(50)
                query.IncludeRetElement('ListID')
                query.IncludeRetElement('Name')
                query.IncludeRetElement('Email')

# 3. Queue the request
response = QubeSync.queue_request(connection['id'], {
    'request_json': request.as_json(),
    'webhook_url': 'https://your-app.com/webhooks/qb_response'
})

print(f"Request queued with ID: {response['id']}")
```

### API Client Reference

#### Connection Management

```python
from qubesync import QubeSync

# Create a new connection
connection = QubeSync.create_connection({
    "name": "My Customer Inc.", # optional (will populate from QuickBooks on first sync if blank)
    "redirect_url": "https://your-app.com/qbd-setup/callback"
})

# Get connection details
connection = QubeSync.get_connection(connection_id)

# Delete a connection
QubeSync.delete_connection(connection_id)

# Generate QWC file for QuickBooks
qwc_content = QubeSync.get_qwc(connection_id)

# Generate password for QuickBooks connection
password = QubeSync.generate_password(connection_id)
```

#### Request Management

```python
# Queue a request
request_data = {
    'request_json': {...},  # Built using RequestBuilder
    'webhook_url': 'https://your-app.com/webhook'
}
response = QubeSync.queue_request(connection_id, request_data)

# Get request status
request = QubeSync.get_request(request_id)

# Get all requests for a connection
requests = QubeSync.get_requests(connection_id)

# Delete a request
QubeSync.delete_request(request_id)
```

#### Webhook Handling

```python
# Verify and parse webhook payload
def handle_webhook(request):
    signature = request.headers.get('X-Qube-Signature')
    # The raw body, bytes or str, before anything parses it
    body = request.body

    try:
        webhook_data = QubeSync.verify_and_build_webhook(body, signature)
        # Process the verified webhook data in the background
        # to ensure a quick response
        print(f"Received response for request: {webhook_data['id']}")
        return {"status": "success"}
    except (StaleWebhookError, InvalidWebhookSignatureError) as e:
        print(f"Webhook verification failed: {e}")
        return {"status": "error"}, 401
```

The timestamp in `X-Qube-Signature` must be within 300 seconds (5 minutes) of now, either way,
or `verify_and_build_webhook` raises `StaleWebhookError`. Pass `max_age` (in seconds) for
another window. A bad, missing or malformed signature raises `InvalidWebhookSignatureError`.

### RequestBuilder DSL

The RequestBuilder provides an intuitive Python DSL for constructing QBXML requests that get converted to JSON format for the QubeSync API.

#### Context Manager Style (Recommended)

```python
from qubesync import RequestBuilder

request = RequestBuilder(version="16.0")
with request as r:
    with r.QBXML() as qbxml:
        with qbxml.QBXMLMsgsRq(onError='stopOnError') as msgs:
            with msgs.InvoiceQueryRq(requestID='inv_query_123') as query:
                query.MaxReturned(25)
                query.IncludeRetElement('TxnID')
                query.IncludeRetElement('TxnNumber')
                query.IncludeRetElement('CustomerRef')
                query.IncludeRetElement('TxnDate')
                query.IncludeRetElement('DueDate')
                query.IncludeRetElement('BalanceRemaining')

json_data = request.as_json()
```

#### Fluent Chaining Style

```python
from qubesync import FluentRequestBuilder

request = FluentRequestBuilder(version="16.0")
request.QBXML().QBXMLMsgsRq(onError='stopOnError').ItemQueryRq(
    requestID='item_query_456'
).add_children([
    ('MaxReturned', 100),
    ('IncludeRetElement', 'ListID'),
    ('IncludeRetElement', 'Name'),
    ('IncludeRetElement', 'Type'),
    ('IncludeRetElement', 'SalePrice')
])

json_data = request.as_json()
```

#### Ruby-like Style

```python
from qubesync import RequestBuilder

request = RequestBuilder(version="16.0")
qbxml = request.QBXML()
msgs = qbxml.QBXMLMsgsRq(onError='stopOnError')
query = msgs.CustomerQueryRq(requestID='customer_789', iterator='Start')
query.MaxReturned(30)
query.IncludeRetElement('ListID')
query.IncludeRetElement('Name')
query.IncludeRetElement('CompanyName')

json_data = request.as_json()
```

#### Handling Python Reserved Words

Use trailing underscores for Python reserved words:

```python
request = RequestBuilder(version="16.0")
with request as r:
    with r.QBXML() as qbxml:
        with qbxml.QBXMLMsgsRq(onError='stopOnError') as msgs:
            # Use trailing underscore for 'class', 'for', 'if', etc.
            with msgs.CustomQueryRq(class_='invoice', for_='reports') as query:
                query.MaxReturned(100)
```

#### Complex Nested Structures

```python
request = RequestBuilder(version="16.0")
with request as r:
    with r.QBXML() as qbxml:
        with qbxml.QBXMLMsgsRq(onError='stopOnError') as msgs:
            with msgs.InvoiceAddRq(requestID='invoice_add_999') as add_req:
                with add_req.InvoiceAdd() as invoice:
                    with invoice.CustomerRef() as customer_ref:
                        customer_ref.ListID('80000001-1234567890')
                    
                    invoice.TxnDate('2024-01-15')
                    invoice.RefNumber('INV-2024-001')
                    
                    with invoice.InvoiceLineAdd() as line:
                        with line.ItemRef() as item_ref:
                            item_ref.ListID('80000002-1234567890')
                        line.Desc('Professional Services')
                        line.Quantity(10)
                        line.Rate(150.00)
```

### Example Output

The RequestBuilder generates clean JSON that the QubeSync API processes:

```json
{
  "version": "16.0",
  "request": [
    {
      "name": "QBXML",
      "children": [
        {
          "name": "QBXMLMsgsRq",
          "attributes": {"onError": "stopOnError"},
          "children": [
            {
              "name": "CustomerQueryRq",
              "attributes": {"requestID": "customer_123", "iterator": "Start"},
              "children": [
                {"name": "MaxReturned", "text": 50},
                {"name": "IncludeRetElement", "text": "ListID"},
                {"name": "IncludeRetElement", "text": "Name"},
                {"name": "IncludeRetElement", "text": "Email"}
              ]
            }
          ]
        }
      ]
    }
  ]
}
```

### Error Handling

```python
from qubesync import (
    QubeSync, 
    QubeSyncError, 
    ConfigError, 
    StaleWebhookError, 
    InvalidWebhookSignatureError
)

try:
    connection = QubeSync.create_connection({"name": "Test"})
except ConfigError as e:
    print(f"Configuration error: {e}")
except QubeSyncError as e:
    print(f"API error: {e}")

# Webhook verification
try:
    webhook_data = QubeSync.verify_and_build_webhook(body, signature)
except StaleWebhookError:
    print("Webhook is too old")
except InvalidWebhookSignatureError:
    print("Invalid webhook signature")
```

### Available Classes

#### API Client
- `QubeSync` - Main API client for all QubeSync operations
- `QubeSyncError` - Base exception class
- `ConfigError` - Configuration/environment variable errors
- `StaleWebhookError` - Webhook timestamp too old
- `InvalidWebhookSignatureError` - Webhook signature verification failed

#### Request Building
- `RequestBuilder` - Context manager style DSL (recommended)
- `FluentRequestBuilder` - Method chaining style DSL
- `RequestElement` - Individual request element (advanced usage)

## Development

### Running Tests

```bash
# Run all tests
python run_tests.py

# Run with verbose output
python run_tests.py --verbose

# Run specific test file
python run_tests.py tests/test_request_builder.py
```

### Running Examples

```bash
# Run all examples
python examples.py

# Use virtual environment
./bin/python examples.py
```

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Make your changes
4. Run tests (`python run_tests.py`)
5. Commit your changes (`git commit -m 'Add amazing feature'`)
6. Push to the branch (`git push origin feature/amazing-feature`)
7. Open a Pull Request

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Support

- 📧 Email: support@qubesync.com
- 📖 Documentation: [QubeSync Docs](https://docs.qubesync.com)
- 🐛 Issues: [GitHub Issues](https://github.com/qubeintegrations/qube_sync_py/issues)

## Changelog

### v0.1.0
- Initial release
- Complete QubeSync API client
- RequestBuilder DSL with multiple syntax styles
- Comprehensive test suite
- Webhook security verification
- Clean module structure with intuitive imports
