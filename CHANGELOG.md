# Changelog

All notable changes to the QubeSync Python library will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.6.1] - 2026-12-14

### Added

- Kit: `SyncStatus.offer_start`, whether a record's page offers its start button: `not_sent`,
  `done`, or a failed or cancelled run of a record that isn't linked, except one refused as
  `realtime_required` (its status block offers "Try again"). Never while sending, waiting on an
  answer, or in QuickBooks.

## [0.6.0] - 2026-12-09

### Changed

- Kit: a link's QuickBooks record kind is `qb_kind` everywhere the kit names it, as qube_rails
  names it: `connection.link(record, qb_kind=..., qb_id=...)`, `qb_id_for(record, qb_kind=...)`,
  `find_linked(qb_id, qb_kind=...)`, `quickbooks_record(qb_id, qb_kind=...)`,
  `Operation.quickbooks_ref(record, qb_kind=..., name=...)`, `family_for(qb_kind)`, the
  `ConnectionEvents.links_checked(qb_kind, found, relinked, review, missing, stale_left)` hook,
  a link row's `.qb_kind`, and a `LinkCheck.for_kind(...)` class's `qb_kind`. There is no
  `kind=` alias. What QuBe Sync sends keeps its names: a `records` notification entry's `kind`,
  an `adds` entry's `kind`, question fields' `kind`, and a delivery's `kind` (run, connection,
  request).
- Kit: the `qube_quickbooks_records.kind` column is renamed `qb_kind`. Rename it before this
  version serves any traffic. Django: `python manage.py migrate qubesync`
  (`0005_rename_kind_to_qb_kind`). SQLAlchemy: Alembic's autogenerate would drop the column and
  add a new one, losing every link, so write the revision by hand
  (`batch_op.alter_column("kind", new_column_name="qb_kind")` in a
  `batch_alter_table("qube_quickbooks_records")`), or run
  `ALTER TABLE qube_quickbooks_records RENAME COLUMN kind TO qb_kind;` (PostgreSQL, MySQL 8,
  SQLite 3.25+). The unique index on it follows the column.

## [0.5.0] - 2026-11-28

For QuBe Sync's new workflow webhook shape, and the request webhook additions below. One read
changes: `WorkflowRunEvent.error` returns a `WorkflowRunError` instead of the body's raw value.
It's a minor version because, before 1.0, a change to what a reader returns goes in the minor
number. Code that compared it with a str (`event.error == "text"`), called str methods on it or
concatenated it stops working; use `event.error.message` (or `str(event.error)`).

The integration kit catches up with qube_rails 0.3.1: its 0.2.1 behaviour, the
company-file change with its 0.3.1 follow-ups, and the question screen's redesign.
Migrate before this version serves any traffic: Django `python manage.py migrate qubesync`
(`0004_connection_type_and_company_file`); SQLAlchemy, autogenerate an Alembic revision and
upgrade. It adds `qube_connections.connection_type`, `company_file_changed_at` and
`company_file_revision`, `qube_runs.headline`, and `qube_quickbooks_records.stale_since`,
`missing_since`, `review_since` and `review_name`, and every link read filters on them, so
without the migration every sync fails.

### Changed

- `WorkflowRunEvent.error` returns a `qubesync.webhooks.WorkflowRunError`, a frozen dataclass
  with `code`, `type`, `message`, `quickbooks_message` and `hint`, or None when there's none.
  QuBe Sync now sends `error` as an object; a str from an older server reads as one with only
  `message`, without raising. `event.error["message"]` keeps working (a field by name; any
  other key gives None). `str(error)` is the message, `error.to_dict()` (and
  `dataclasses.asdict(error)`) gives the five keys, and `event.get("error")` is the raw value.
  The integration kit still stores the raw value on its run row.
- The integration kit hands a request QuickBooks may have applied to `Request.timed_out(event)`,
  not `failed(event)`: routing follows `event.perhaps_applied`, so an `error` whose `error_type`
  is `outcome_unknown` or `response_too_large` goes there as a `timed_out` does. Check
  QuickBooks before sending a write again; a query can be queued again (page a too-large one).
  `failed` never gets one of those. The hook keeps its name, and its default still calls
  `failed`.
- Kit: a start QuBe Sync refuses as `realtime_required` (422) keeps its run, as state
  `realtime_required` with `error` `{code, detail}`, rather than failing it, and still raises
  `RealtimeRequired`. It isn't ended: its sync status is `failed`, the run status shows the
  detail and "Try sending again", and `run.retry_start()` (or starting again) sends it with the
  same Idempotency-Key once the connection is upgraded. `Operation.start` on a standard
  connection raises `RealtimeRequired` before writing a run or calling QuBe Sync.
- Kit: a start refused with another 4xx keeps why on the failed run: `error` is
  `{code: "refused", message, detail}`, the message a sentence from the answer's body and the
  detail its status, so the run status shows it.
- Kit: `Operation.link_references` reads what QuBe Sync sends now: a `records` notification
  (`data.records`, each with `paths`, `action`, `kind`, `sent` and `record`) or an ending's
  `output.refs` (`{path: {list_id, type}}`). fn gets the path and an entry (`list_id`, `type`,
  and from a notification `kind`, `action`, `full_name`, `edit_sequence`, `sent`).
  `output.references` is no longer read: QuBe Sync doesn't send it.
- Kit: after a 409 (or a 400 such as `not_awaiting_input`) for an answer, the run reads as
  running rather than "Needs your answer" with no question, and the message is the new
  `errors.question_moved_on`. A cancel posted reads "Cancelling…" (`status.cancelling`, state
  `cancelling`, the kit's own) until the run's next event; a quiet one offers redelivery.
- Kit: a run's `run_url` is read from the start answer's `links.self`, falling back to
  `links.run`, and `cancel_url` is cleared when the run ends.
- Kit: `Run.error_detail` is the error's `hint`, else its `detail`.
- Kit: a rows field's boolean columns answer `true` or `false`, not the text `"true"`, and the
  search route passes an empty `q` through (the list's first records).
- Kit, the question screen as qube_rails 0.3.0 draws it (both template sets, the view-models,
  `question.js` and `qubesync.css`, with qube_rails' markup classes, so one stylesheet fits):
  - choices laid out by the `role` QuBe Sync sends (`ChoiceView.role`, `data-qube-choice-role`):
    offered records, a decline and a search at once. The offered records are option rows on a
    quiet fill, each "Use this one" the row's only target (`.qube-pick` is a `div` holding the
    submit, described by the record's name); without a decline the first is the main action,
    beside one every record's button and the decline are secondary. A decline that says what it
    is as a row (`title`, `action`, `lines`) is a row among them, any other a button just under
    them (`QuestionView.alongside`, `.qube-choice-alongside`). A search beside them is its box
    alone (`QuestionView.searches`, `question/inline_search.html`, "Search QuickBooks…"); its
    pick shows as a row of its own (`PickedView`, `ChoiceView.slot`, `data`). Without roles
    (an older QuBe Sync) choices show by their shape, as before.
  - a name clash leads with the existing record's row (`title`, `action`, `lines`, `facts`:
    `FactView`, `.qube-pick-line`, `.qube-pick-facts`), "Use existing" the main action, adding
    it under another name behind "or add it under another name…" (`QuestionView.disclosed`,
    `question/disclosure.html`), opened by a refusal of its answer.
  - one button row (`.qube-choice-actions`, new piece `choice_actions`): cancel at the start as
    a ghost, the submit at the end; with one form and no picks the exits join it through `form=`
    (`QuestionView.joined_form`, `question/submit.html`, `question/exit_button.html`). The exits'
    own row puts cancel at the start too. A ghost button with no `button_ghost` piece takes no
    host class (it took `button_secondary`'s).
  - a rows field of two records or more shows one at a time ("1 of 3", Back, Next in the button
    row; `question.step`, `.back`, `.next`), needs the script (hidden until it runs, a
    `<noscript>` line, `question.needs_script`), starts a column at its `default`, shows no
    heading for a blank label, and "Use for the other record(s) too" says what it did
    (`question.use_for_all` and `question.used_for_all`, each `.one` and `.other`; a plain
    string for the key still works).
  - a field that isn't required says "(optional)" (`question.optional`), a select starts on
    "Choose…" (`question.choose`), no submit or Next is disabled, and a search answered 409 says
    the question changed (`question.search_changed`).
  - a refused answer (422) comes back in the question with what was typed in its text, number,
    select and checkbox fields, marked `aria-invalid` and described by the refusal
    (`Reply.refusal`, `qubesync.kit.REFUSAL_KEY` in a session, at most 1,000 characters of
    values; FastAPI without sessions keeps it in its own signed, HttpOnly cookie), shown only on
    the question it
    was for (`QuestionView.refused_choice`, `refused_values`, `error_id`; `FieldView.value`,
    `invalid`, `error_id`). `question_context` takes `refusal=`; `take_refusal` in the Django
    and Flask adapters.
  - the stylesheet sits in the `components` cascade layer after declaring `@layer theme, base,
    components, utilities;`, so Tailwind v4 utilities and unlayered app CSS win.
  - the run status shows a one-shot error under its summary, inside the status block.
  - the storyboard: samples carry roles and QuBe Sync's current wording, the refusal screen keeps
    what was typed, a rows field's search returns only the row's kind, and the "nothing was sent"
    notice shows under the question answered.
  **An override of `question/question.html` copied from 0.4.0 must be updated:** it renders only
  `question.picks`, `question.forms` and `question.exits`, which no longer hold the search under
  offered records (`question.searches`), the decline beside them (`question.alongside`) or the
  form behind a name clash's disclosure (`question.disclosed`), so it drops them (no search box
  on a near match, no "None of these" on a fixed list, no rename form on a name clash). Copy the
  new piece and redo your changes on it. An override of `pick.html` must render `choice.data`
  and hide `choice.slot`; an override of `choice.html` or `footer.html` copied from 0.4.0 keeps
  the old button layout. Styles keyed on `button.qube-pick` for an offered record need
  `.qube-pick`.
- Kit, work from before a company file change (qube_rails 0.3.1; README, "The rules, in one
  place"): a run or plain request made before the connection's `company_file_changed_at` is the
  old file's. Its late events are still applied and your handlers run, but no sync mark advances,
  and `Connection.link` (so `link_references`) writes its link stale, with the id the answer gave,
  for the link check to look up on the open file (`Connection.holding_links`, per connection id,
  in a context variable); it never displaces a current link (then `link` returns None). A
  completed old run counts for `SyncStatus` once its record's link is current; one not ended here
  reads `sending`.
- Kit: `Operation.start`, `Request.queue`, `Run.retry_start()` and `QueuedRequest.retry_queue()`
  no longer reuse or resend such a run or request: it's settled with QuBe Sync first
  (`qubesync.kit._old_file_work`, outside the connection's lock, before the record's link check):
  cancelled there (a request read, and discarded while it waits) and ended here with the state
  QuBe Sync answers; one QuBe Sync completed holds the record (its ending is redelivered) for up to
  a day after its last send, then the run QuBe Sync returns is applied as its ending; one QuBe Sync
  never acknowledged is ended here 5 minutes after its last send (a run `cancelled` with
  `cancel_reason` from the new key `status.company_file_changed`, a request `failed` with `error`
  `{"error_type": "company_file_changed"}`); one refused as `realtime_required` at once. Otherwise
  the new `qubesync.kit.OldFileWorkPending` (a `NotReady`) is raised and nothing is sent. Each
  start and queue stamps `updated_at` (its last send). The retry route logs `NotReady`.
  `Connection.before_company_file_change(row)` is new. Writing a column without moving the last
  send reads the row again afterwards (`Store.refresh`), so a SQLAlchemy session that expires on
  commit has nothing left to write. A link check from before the switch is
  ended at once, so `connected` queues the open file's.
- Kit, link checks that keep failing or never answer: one QuBe Sync took but never answered for
  `LinkCheck.NO_ANSWER_AFTER` (an hour, counted from the later of its own and the connection's
  last change) is failed (`no_answer`) under its lock and queued again when a held record is
  sent; a late answer to it still settles and reports. An answer it can't trust fails the check.
  After `LinkCheck.MAX_ATTEMPTS` (3) failed checks, or 3 queues refused 400, 404 or 422
  (`LinkCheck.LASTING_REFUSALS`), since the change and the kind's last check that answered, its
  stale links are kept as missing and reported; a later answer that has them makes them current
  or holds them for review (`confirm_link` now clears `missing_since` and `stale_since` too).
  `links_checked` runs inside the answer's row lock, so one that raises rolls the answer back for
  the job's retry. A queue QuBe Sync refuses keeps `error` `{"error_type": "refused", "status"}`.
- Kit: `{% qube_review_links connection %}` (Flask `qube_review_links(connection)`, FastAPI
  `qube_review_links(request, connection)`, template `qubesync/review_links.html`,
  `ReviewLinksView`) lists a connection's links under review (the oldest
  `Connection.REVIEW_LINKS_SHOWN`, 100) with "Same record" / "Not the same", posting to the new
  `POST quickbooks/connections/<id>/links/<link_id>/confirm` and `/reject` (`kit.confirm_link`,
  `kit.reject_link`): scoped like `company_file`, a settled link goes back unchanged, and
  `confirm_link` / `reject_link` lock the link. New keys `connection.review_links.intro`,
  `.renamed`, `.same`, `.not_same`.
- Kit: `qube_manage_connection` shows "Set up QuickBooks again" for any connection QuBe Sync has
  made (`Connection.set_up_again()`), pending or setup cancelled too.
- Kit: Disconnect isn't held up by the kit's own link checks.
- Kit: Connect asks QuBe Sync the type of up to three never-connected rows no event has typed
  (`revision` None, labelled `realtime` by the migration) and reuses one whose type matches; each
  lookup is quick (`qubesync.kit.quick_client`, short timeouts, no retries), the first with no
  answer ends them, and a row it read keeps `revision` 0 so it isn't asked again
  (`Connection.refresh_type(api=, remember=)`).
- Kit: Disconnect counts a run kept as `realtime_required` as not going, as qube_rails does, so
  such a connection can be disconnected.
- Kit: Django's migration `0004` keeps `DEFAULT 'realtime'` on `qube_connections.connection_type`
  in PostgreSQL and MySQL (as the SQLAlchemy model and Rails do), so code from before it can still
  insert a connection between the migrate and the deploy. SQLite can't alter a default.
- Kit: the Django templates force autoescaping, as the Jinja set does, whatever the engine's
  `autoescape` option.
- Kit: a refusal kept in a session is taken only by the question it was for, so a page's other
  questions leave it alone, and is dropped after 5 minutes unshown (`kept_refusal`,
  `question_context_kept`). FastAPI without sessions keeps it in a cookie of its own, HttpOnly and
  signed with the webhook secret (a tampered one is ignored), shown once per process and deleted
  by the next of the kit's routes or after a minute.
- Kit: the link check and `confirm_link` / `reject_link` write only the columns they change, and
  the check reads each link under its row lock, so a run linking the same id at once isn't
  reverted.
- Kit: Connect (`POST quickbooks/connections`) takes `type=realtime` or `type=standard` (else the
  `connection_type` setting; any other answers 422), keeps it on the row, and sends back through
  setup only a never-connected connection of that type.

### Added

- `ConnectionEvent.company_file_changed` for QuBe Sync's `connection.company_file_changed`
  event: the customer switched the connection to another company file. Every ListID and TxnID
  stored for the connection belongs to the old file: set them aside, check them on the new file
  once it's connected (a renamed or copied file keeps most), keep those found under the same
  name and ask your customer about those found under another; the connection isn't connected
  until `connection.connected` arrives again. A v2 connection's `links["company_file"]` is the
  page to switch from (None for a simulated connection); `regenerate_onboarding` renews it with
  `links["onboarding"]`. `ConnectionEvent.connected`, `.setup_cancelled`, `.stalled` and
  `.resumed` say which of the others it is. The vendored test vectors have the new event, and
  the workflow vectors' bodies as QuBe Sync now sends them (each prompt choice has a `role`).
- Kit, a connection switched to another company file: `connection.company_file_changed` sets the
  connection back to `pending`, clears `stall_reason`, marks its `qube_quickbooks_records` rows
  stale (`stale_since`, ids kept), deletes its sync marks and sets `company_file_changed_at` and
  `company_file_revision`, under the row's lock with the revision check. One that comes after a
  later event still forgets the file when it's newer than `company_file_revision` and runs the
  hook, leaving `status` and `revision` alone; a redelivery does nothing. Then the new
  `ConnectionEvents.company_file_changed(event)` hook runs (it logs by default).
- Kit: a stale link is never used: `qb_id_for`, `find_linked`, `quickbooks_record`,
  `in_quickbooks`, `not_in_quickbooks` and `SyncStatus` read current links only
  (`QuickbooksRecord.stale()`, `.missing()`, `.under_review()`, `.current()`;
  `Connection.stale_links()`, `.missing_links()`, `.review_links()`). `link` makes the row it
  writes current. `SyncStatus` ignores a run made before `company_file_changed_at`.
- Kit: `qubesync.kit.LinkCheck`: on the next `connection.connected` it queues a plain request
  per kind with stale links (`<kind>.query` by up to 50 ListIDs or TxnIDs, as
  `OPERATIONS[...].id_param` says; a kind with neither is kept as missing at once, and
  reported). An id found with the same name (case and spacing ignored), or kept without a name,
  is current again with the answer's EditSequence; one found under another name is held for
  review (`review_since`, `review_name`, unused): `Connection.confirm_link(link)` makes it
  current with QuickBooks' name, `reject_link(link)` makes it missing (`link_under_review`). One
  the answer leaves out is kept as missing (`missing_since`, unused): QuickBooks' 500 warning
  still returns every id it has. An answer with rows it didn't ask for or an odd shape, or to a
  check queued before the last company file change, settles nothing. After each batch the new
  `ConnectionEvents.links_checked(kind, found, relinked, review, missing, stale_left)` runs (it
  logs by default). `Connection.check_stale_links()` starts the checks again by hand.
- Kit: `Operation.start` and `Request.queue` raise `qubesync.kit.LinkBeingChecked` for a record
  whose link is still stale on the connection (`Connection.checking_link(record)`), first
  queuing its kind's check again when the last one ended (or never got an answer) over
  `LinkCheck.RETRY_AFTER` (5 minutes) ago, and `qubesync.kit.LinkNeedsReview` for one under
  review (both `NotReady`).
- Kit: `POST quickbooks/connections/<id>/company_file` (`kit.company_file`; Django
  `qubesync:connection_company_file`, Flask `qubesync_connections.connection_company_file`,
  FastAPI `qubesync_connection_company_file`): renews the connection's links and redirects to
  its `links.company_file`. 404 for a simulated connection.
- Kit: `{% qube_manage_connection connection %}` (Flask `qube_manage_connection(connection)`,
  FastAPI `qube_manage_connection(request, connection)`, template
  `qubesync/manage_connection.html`, `ManageConnectionView`): "Set up QuickBooks again" and,
  unless it's simulated, "Use a different company file", while the connection is connected or
  stalled. New messages `connection.set_up_again` and `connection.use_different_company_file`;
  `Connection.set_up()`, `.simulated()`, `.standard()`, `.company_file_switchable()`.
- Kit: `qube_connections.connection_type` (`realtime`, `standard` or `simulated`), set when
  Connect makes the connection, adopted with its QuBe Sync connection, and kept up to date by
  its events; `Connection.refresh_type()` reads it from QuBe Sync after an upgrade.
- Kit: `qube_runs.headline`, every event's sentence for a person, shown for an ended run whose
  reason doesn't already say it (`.qube-run-headline`). `Run.with_errors()`: an outcome such as
  `pushed_with_errors` reads "Done, but some didn't go through" (`status.done_with_errors`) and
  adds `.qube-run-with-errors`. `Run.realtime_required()`.
- `qubesync.operations.OPERATIONS` entries carry `id_param`: the id list a query looks records
  up by (`"list_id"` or `"txn_id"`), None for a query with neither (company, preferences,
  reports) and for every other action. Generated by `scripts/generate_operations.py` from each
  query's params.
- `WorkflowRunEvent.headline` and `NotificationEvent.headline`: one plain sentence saying what
  happened, for a person. Never parse it.
- `WorkflowRunEvent.workflow_id`.
- The vendored webhook test vectors are QuBe Sync's new ones: `error` an object, `headline` on
  every workflow event, `summary.changes` in place of `summary.side_effects`, `links` only while
  they work, and no `prompt.options`. The library passes `output`, `summary` and `prompt` through
  as they come, so `push_records`' `pushed` / `pushed_with_errors` outcomes and their `items` and
  `counts` need no change here; `output.outcome` is gone, so read `event.outcome`.
- `RequestEvent.perhaps_applied`: true for a `timed_out` request and for an `error` with
  `error_type` `outcome_unknown` (QuBe Sync's type for a write the Web Connector reported an
  error on mid-request) or `response_too_large` (QuickBooks ran it, but its answer was too big
  to keep), as listed in `RequestEvent.PERHAPS_APPLIED_ERROR_TYPES`. QuickBooks may have applied
  any of them, so look before sending a write again. A query is safe to resend; page a
  `response_too_large` one (`iterator`, a smaller `max_returned`) or narrow it.
  `RequestEvent.error_type` reads `error["error_type"]`.
- A request webhook whose body would be over 1 MB comes with `response_xml` None,
  `response_xml_omitted` true and `links.self` (a `/api/v2/...` URL for a request queued with
  the v2 API, `/api/v1/...` for a v1 one). `RequestEvent.response_xml`, `.response_xml_omitted`,
  `.links` and `.self_link` read them, and `Client.response_xml_for(event)` returns the event's
  `response_xml`, fetching it from `links.self` when it was omitted.
- `Client.get_request(link)` takes a request's URL (such as `links.self`), as `get_run` does.
  `get_request(connection_id, id)` works as before.

## [0.4.0] - 2026-10-27

Adds the integration kit (`qubesync.kit`, with Django, Flask and FastAPI adapters), typed
workflow starts, simulated connections and resending a run's latest event. Nothing existing
changes: the 0.3.0 client and the v1 `QubeSync` class work as they did.

### Added

**Client**
- Typed workflow starts: `qubesync workflows [--drafts] [--check] [--output qube_workflows.py]`
  (a console script, and `python -m qubesync workflows`) fetches your app's workflow input types
  with `QUBE_API_KEY` (and `QUBE_BASE_URL`, with or without `/api/v2`) and writes one module to
  check in: per workflow a namespace (`add_transaction`) with a start method and an input builder
  per branch of its input (`invoice`, `invoice_input`), or `start` and `input`, and a TypedDict
  per input (`AddTransactionInvoiceInput`, `AddTransactionInput`) whose operation bodies are the
  operations' params TypedDicts. A field the workflow sets itself (`set_by_workflow`) is optional
  in that body. `--check` exits 1 when the module is out of date (naming the workflows that
  changed) or the key is refused, and 0 with a warning when QuBe Sync can't be reached. The
  renderer is `qubesync.workflow_types`.
- `Client.workflow_types(include_drafts=False, etag=None)`: `GET /workflows/types`, returning
  `qubesync.v2.NOT_MODIFIED` on a 304.
- `Client.create_connection(webhook_url=, name=None, type=None)`: `type="simulated"` makes a
  connection to a simulated QuickBooks company file, connected as soon as it's made, for trying
  an integration without QuickBooks Desktop.
- `Client.redeliver_run(connection_id, run_id)`: `POST .../workflow-runs/{run_id}/redeliver` has
  QuBe Sync send the run's latest event to your webhook again, for when your endpoint was down
  longer than QuBe Sync's retries. It returns `{run_id, event, revision, webhook_url}`, raises
  `APIError` 409 (`nothing_to_redeliver`) or 429, and isn't retried.
- `Client.search(..., row=None)`: `row` names the row of a question's rows field, for a search
  whose kind depends on that row (the missing-records question's per-record search).
- `qubesync.operations.DIGEST`: the sha256 of the QuickBooks operations manifest this version
  was generated from. `qubesync workflows` warns when QuBe Sync's operations differ from it.

**Integration kit**
- `qubesync.kit`: the Python port of the qube_rails engine, holding the code QuBe Sync's
  integration kit used to generate into every app, so your app keeps only its own operations,
  connection events and configuration. It imports no framework and no ORM.
- Tables of its own: `qube_connections` (an account can have several, one per company file),
  `qube_runs`, `qube_quickbooks_records` and `qube_notifications`. Django gets them as
  `qubesync.django.models` with migrations (`0002_sync_status_indexes` adds the sync status
  indexes); Flask and FastAPI as SQLAlchemy models in `qubesync.kit.sqlalchemy` (its own
  `metadata`, for your Alembic). JSON is kept as text, the same on PostgreSQL, MySQL and SQLite.
  Your own tables need no QuBe Sync columns.
- `Connection`: `owned_by(owner)`, `link(record, kind=, qb_id=, edit_sequence=None, name=None)`,
  `qb_id_for(record, kind=)`, `find_linked(qb_id, kind=None)`, `quickbooks_record(qb_id,
  kind=None)`, `connected()`, `not_checking_in()`, `webhook_url`, `owner`, and
  `adopt_qube_connection()` for a connection whose QuBe Sync id was never saved. QuickBooks ids
  are kept per connection and list family (`family_for`).
- `Run`: `latest_for(record, operation)`, `retry_start()`, `looks_stuck()`, `summary_text`,
  `error_message`, `error_detail`, `open_question`, `ended()`, `failed()`, `cancelled()`,
  `unconfirmed()`, `record`, `webhook_url`. Every ending is kept on the run.
- `Operation`: `start(record, connection)`, `retry_start(run)`, `find_record`, `input` (typed as
  returning a `Mapping`, so it can return a generated input TypedDict), the handlers
  (`question`, `ended`, `failed`, `notification`), `quickbooks_ref`, `link_references(event,
  fn)`, `answered(token)`, `without_nils`, `log_event`. A start returns the record's run that
  hasn't ended on that connection (`run.reused`) rather than starting another, so a double click
  can't add an invoice twice; an unconfirmed one is sent again with the same reference (the
  Idempotency-Key) and input. No answer leaves a run `starting`; only a 4xx or an input that
  raised marks it failed. Events are checked against the run's reference and connection and
  applied by revision under the run row's lock.
- Onboarding makes realtime connections (the `connection_type` setting, `"realtime"` by default,
  or `"standard"`), since workflows run only on realtime connections. A start QuBe Sync refuses
  as `realtime_required` marks the run failed and raises `qubesync.kit.RealtimeRequired`, whose
  message says how to upgrade.
- `qubesync.kit.MissingReference`, raised from `input` when a reference QuickBooks requires has
  no link and no name, so the start fails before anything is sent.
- `ConnectionEvents`: `connected`, `setup_cancelled`, `stalled` and `resumed`, with
  `connection` and `owner`; an event before the row has its QuBe Sync id adopts the connection
  or raises `NotReady` for a retry.
- `configure(**settings)`: `operations`, `connection_events`, `current_account`,
  `authorize_question` (default: the signed-in account owns the run's connection), `enqueue`,
  `job_attempts` (10), `dedupe` (default `DatabaseDedupe`, the `qube_notifications` table in the
  handler's transaction, or `CacheDedupe`), `db_session` (SQLAlchemy), `api_key`, `base_url`,
  `webhook_secret`, `webhook_url`, `client` and `production`. An unset one raises `NotConfigured`
  naming `quickbooks_desktop/config.py`; `repr` hides the secrets.
- The job, `run(kind, id, body)`, and the default queue: a worker thread that retries a delivery
  whose work raised, after a growing wait, `job_attempts` times.
- Sync status, derived and never stored: `connection.sync_status(record, operation)` returns a
  `qubesync.kit.SyncStatus` (`not_sent`, `sending`, `needs_answer`, `in_quickbooks`, `done`,
  `failed` or `cancelled`, with `qb_id`, `error`, `retry`, `unconfirmed`, `summary_text`, `run`
  and `link`), `SyncStatus.latest(record, operation)`, and the connection's
  `in_quickbooks(query)`, `not_in_quickbooks(query)`, `needing_answer(query, operation)` and
  `sending(query, operation)`, each one `EXISTS` query.
- The routes, in each adapter: `POST quickbooks/connections` (Connect: reuses the account's
  never-connected connection unless `new=1`; with `simulated=1`, outside production, makes a
  simulated connection and redirects back), `POST quickbooks/connections/<id>/onboarding`,
  `POST webhooks/qube/runs/<id>` and `POST webhooks/qube/connections/<id>` (401, 404, 413, 200,
  or 503 when the enqueue fails), `POST qube/questions/runs/<id>` and `GET .../search` (404 when
  refused), `POST qube/runs/<id>/retry_start` and `POST qube/runs/<id>/redeliver`. An answer,
  retry or redelivery that can't go through goes back to the page with why, shown once
  (`.qube-error`); an answer to a question that changed since the page showed it isn't sent.
  A refused webhook's log line names its path and what to check (the webhook secret, the clock,
  or a sender that isn't QuBe Sync).
- An answer QuBe Sync took puts the run back to `running` at once (`Operation.answered(token,
  taken=True)`), rather than waiting for the Web Connector's next poll.
- Disconnect: `DELETE quickbooks/connections/<id>`, and `POST .../<id>/disconnect` for an HTML
  form (`qubesync.kit.disconnect`). QuBe Sync deletes its connection first, then
  `connection.disconnect()` deletes the row with its runs, requests, links and sync marks, after
  `ConnectionEvents.disconnected()`, where your app deletes its own rows that point at it. It's
  refused while a run or request hasn't ended. `{% qube_error %}` (Django) and the `qube_error`
  Jinja global show a route's message on a page without the run status or question.
- Plain v2 requests: `qubesync.kit.Request` (`operation`, `slug`, `params()`, and the handlers
  `answered`, `done`, `failed`, `retrying`, `timed_out`). `Request.queue(record, connection)`
  returns a `QueuedRequest` (one at a time per record, slug and connection; its reference is the
  Idempotency-Key; `retry_queue()`), and their webhooks arrive at
  `POST webhooks/qube/requests/<id>`. Each delivery is taken once by `page_request_id:state`,
  and `done` fires once every page is in.
- Opt-in pruning: the `prune_runs_after` setting (a day or more) and `qubesync.kit.prune_runs()`
  delete ended runs and requests, never within a day of their end; links stay. Sync marks
  (`qube_sync_marks`, `connection.last_synced_at(workflow)`, `Operation.last_synced_at()`) keep
  when each connection's last completed run of a workflow started, so a sync's next `since`
  outlives pruned runs. Django's migration `0003_sync_marks_and_requests` adds these tables;
  with SQLAlchemy, autogenerate an Alembic revision.
- The templates: the question, and the run status, which reads the sync status. The status is a
  few words for a pill ("Sending to QuickBooks", "Needs your answer", "Couldn't sync"...) with
  why below it, "Try sending again" for an unconfirmed start, "Check for updates" for a run that
  looks stuck, and "Waiting for QuickBooks", with why and what to do, while the connection is
  stalled. `qube_sync_status` (a Django tag, and a Flask and FastAPI Jinja global) lets a page
  show its start button only while it makes sense, and `redirect_back` with
  `qubesync.kit.NETWORK_ERRORS` lets your own views, such as a start button's, go back with a
  message the page shows once.
- Styling: the question and run status templates render small pieces (`qubesync/question/*`,
  `qubesync/run_status/*`, `qubesync/error.html`, the same paths in Django and Jinja), each from
  a view-model (`QuestionView`, `ChoiceView`, `FieldView`, `RowsView`, `RowView`, `CellView`,
  `RunStatusView`); your app replaces a piece by putting its own at that path. The `ui_classes`
  setting adds your CSS framework's classes by piece. `{% qube_assets %}` / `qube_assets()`
  writes the behaviour script (`qubesync/question.js`) and, opt-in, the stylesheet
  (`qubesync/qubesync.css`, themed by `--qube-*` variables) into your layout.
- A question's choices show by kind: suggested records as option rows ending "Use this one", a
  form per section with the one filled button, and the exits in a footer. A rows field (the
  missing-records question) is a block per record: its choice as a segmented control, only the
  fields that choice needs, and "Set all to" and "Use for all N". It never scrolls sideways. A
  fixed list shows as a select.
- Wording: everything the screens say comes from `qubesync.kit.MESSAGES` (English, never naming
  QuBe Sync), reworded by the `messages` setting and read with `qubesync.kit.t`.
- The storyboard: `GET qube/storyboard` and `qube/storyboard/<screen>` show every screen from
  sample data in your layout, with each screen's override files. Its searches answer from the
  samples and nothing is sent. On by default in development, behind your app's sign-in.
- `qubesync.django` (extra `django`): an installed app with the models and migrations,
  `qubesync.django.urls`, the templates and `{% load qubesync %}` (`{% qube_question %}`,
  `{% qube_run_status %}`, `{% qube_sync_status %}`).
- `qubesync.flask` (extra `flask`): `blueprints()` / `init_app()`, the Jinja templates and
  globals.
- `qubesync.fastapi` (extra `fastapi`): `routers()` / `router()`, `add_templates`,
  `question_html` and `run_status_html`.

### Changed
- The operation docstrings now say a QuickBooks `list_id` is unique within a list family, not
  across the company file: customers, vendors, employees and other names share one sequence,
  every item type shares another, and each other list has its own. Key stored ids by connection
  and record kind, never by `list_id` alone.

## [0.3.0] - 2026-10-25

### Added
- `qubesync.Client`, a client for the v2 API (`/api/v2`): `Client(api_key, base_url=..., open_timeout=5,
  read_timeout=30, max_retries=2)`. It never reads the environment. Methods for connections
  (`create_connection`, `get_connection`, `list_connections`, `update_connection`,
  `delete_connection`, `regenerate_onboarding`, `set_password`, `get_qwc`), workflow runs
  (`start_run`, `get_run`, `list_runs`, `cancel_run`, `run_events`), questions (`answer`,
  `search`), queued requests (`queue_qbxml`, `get_request`, `request_pages`,
  `list_requests`, `iter_requests`, `discard_request`) and `request` for anything else. Each
  returns the response's `data` as plain dicts and lists.
- A method per QuickBooks operation, on its entity: `client.customer.create(connection_id, params,
  webhook_url=..., idempotency_key=None)`, `client.invoice.query(...)`, `client.txn_void.execute(...)`
  (`class` is `client.class_`): 261 operations on 124 entities. Each entity's module
  (`qubesync.operations.<entity>`) is imported on first use. Params are `TypedDict`s with every
  field's description; nested types more than one entity uses are in `qubesync.operations._types`.
  The package ships `py.typed`.
- The methods are generated by `python scripts/generate_operations.py [--check]` from
  `tests/fixtures/operations.json`, a copy of https://qubesync.com/libraries/operations.json; CI
  fails when the generated files are stale or the copy differs from the served one.
- `queue(operation_id, connection_id, params=None, *, webhook_url, idempotency_key=None,
  method=None, path=None)` queues by operation id; an id this version doesn't know needs `method`
  and `path`.
- Query strings repeat a list's key (`ref_number=A&ref_number=B`) and bracket nested dicts
  (`name_range[from]=A`, `filter[list_id][]=a`), as the API reads them.
- Links from webhooks and runs are accepted only on the client's own scheme, host and port;
  anything else raises `ValueError` before a request is made.
- Retries (0.5 s, then 1 s; `Retry-After` honoured up to 30 s) on a failed connection, a
  timeout, 429, 502, 503 and 504, for GET, PUT, DELETE and any request with an
  Idempotency-Key. `start_run` sends `reference` as the key; `queue` and `queue_qbxml` send the
  given `idempotency_key` or a UUID reused on that call's retries.
- `total_timeout=60`: every call returns or raises within it, retries and their waits included.
  Each attempt's timeouts are cut to the time left, and a retry whose wait would leave under a
  second isn't made (a `Retry-After` is never shortened).
- `on_retry=`: called before each retry's wait with `attempt`, `max_retries`, `delay`,
  `elapsed`, `method`, `url` (no query string), `status` and `error`; never the key, headers or
  body. An exception it raises stops the call.
- `answer` is retried when its decisions URL has a `prompt_token`; a retry after a lost answer
  may raise a 409 with code `prompt_changed`.
- A retried DELETE that gets a 404 after an earlier attempt's answer was lost (a read timeout,
  a reset or closed connection, a 502 or 504) returns `None`, as a 204 would.
- `qubesync.APIError(QubeSyncError)` for any non-2xx answer: `status`, `errors`, `code`,
  `message`, `body`, `request_id`. The API key never appears in an error or `repr(client)`.

### Changed
- The README leads with the v2 client; the `QubeSync` class (v1) is documented under
  "v1 (legacy)" and is unchanged.
- Releases publish through PyPI trusted publishing, from `release.yml`'s OIDC token; no API
  token is stored.

## [0.2.0] - 2026-10-23

### Added
- `qubesync.webhooks`: `verify(raw_body, header, secrets, tolerance=300, now=None)` checks a
  delivery's `X-QUBE-Signature` and returns a typed event (`request`, `workflow_run`,
  `notification`, `connection`, `name_index` or `unknown`) with `dedupe_key`, `revision`,
  `reference` and `newer_than(rev)` where they apply. `parse(raw_body)` builds the event
  without verifying. Standard library only, and it never reads the environment.
- `SignatureError(QubeSyncError)`, whose `reason` is `missing`, `malformed`, `stale` or
  `mismatch`. Its message never holds the secret, the signatures or the body.
- Tests drive every case of the server's test vectors (`tests/fixtures/test_vectors.json`).

### Changed
- `QubeSyncError` lives in `qubesync.errors` (still importable from `qubesync` and
  `qubesync.client`).

`QubeSync.verify_and_build_webhook` is unchanged and still works.

## [0.1.2] - 2026-10-22

Security fixes for webhook verification. Upgrading needs no code change.

### Fixed
- `verify_and_build_webhook` no longer prints the timestamp and signatures of every webhook.
- The timestamp must be within 300 seconds of now, either way. It was 500 seconds old, and any
  timestamp in the future passed. `max_age` (seconds) still sets the window.
- A malformed header (a part without `=`, a non-numeric `t`, a blank `v1`) raises
  `InvalidWebhookSignatureError` instead of `ValueError`, and a non-ASCII signature no longer
  raises `TypeError`.

### Changed
- `verify_and_build_webhook` and `sign_payload` take the raw body as `bytes` or `str`.
- `requires-python = ">=3.8"`.
- Tests run against a delivery signed by the QuBe Sync server (`tests/fixtures/webhook_vectors.json`).

## [0.1.0] - 2025-09-12

### Added
- **Complete QubeSync API client** with full CRUD operations for connections and requests
- **RequestBuilder DSL** with multiple syntax styles:
  - Context manager style (recommended Python approach)
  - Fluent chaining style (method chaining)
  - Ruby-like style (direct method calls)
- **Webhook security verification** with HMAC signature validation
- **Comprehensive test suite** with 59 tests covering all functionality
- **Clean module structure** with intuitive imports (`from qubesync import ...`)
- **Multiple request building patterns** for different developer preferences
- **Python reserved word handling** with trailing underscore convention
- **Complex nested structure support** for advanced QBXML requests
- **Error handling** with specific exception classes for different error types
- **Environment variable configuration** for API keys and secrets
- **Request queuing and management** with full lifecycle support
- **QWC file generation** for QuickBooks connection setup
- **Password generation** for QuickBooks connections

### Features
- 🔌 Full QubeSync API integration
- 🏗️ Intuitive DSL for building QBXML requests in JSON format
- 🔒 Built-in webhook security with signature verification
- 🚀 Multiple syntax styles to match developer preferences
- ✅ Comprehensive test coverage with pytest
- 📦 Clean, professional module structure
- 🔧 Easy configuration via environment variables

### API Client Capabilities
- Connection management (create, read, delete)
- Request queuing and management
- Webhook payload verification
- QWC file generation for QuickBooks
- Password generation for connections
- Comprehensive error handling

### RequestBuilder Features
- Context manager syntax for Pythonic code
- Fluent chaining syntax
- Automatic handling of Python reserved words
- Support for complex nested structures
- Clean JSON output compatible with QubeSync API
- Multiple element types (text, attributes, children)

### Technical Details
- **Python Support**: 3.8, 3.9, 3.10, 3.11, 3.12, 3.13
- **Dependencies**: requests
- **Package Structure**: Clean module organization under `src/qubesync/`
- **Testing**: pytest with comprehensive coverage
- **Distribution**: Ready for PyPI with proper `pyproject.toml`

### Documentation
- Comprehensive README with examples
- Getting Started guide
- RequestBuilder-specific documentation
- Inline code documentation with examples
- Complete API reference

[0.1.0]: https://github.com/qubeintegrations/qube_sync_py/releases/tag/v0.1.0
