"""The routes' work, without a framework: each adapter (qubesync.django, qubesync.flask,
qubesync.fastapi) reads the request, calls one of these and turns the Reply into its
framework's response. An app on another framework can do the same.

    POST quickbooks/connections                  connect: a connection for the signed-in account
    POST quickbooks/connections/<id>/onboarding  onboarding: one of its connections, through setup again
    POST quickbooks/connections/<id>/company_file  company_file: one of its connections, to another company file
    DELETE quickbooks/connections/<id>           disconnect: one of its connections, deleted
    POST quickbooks/connections/<id>/disconnect  disconnect too, for an HTML form (no DELETE)
    POST webhooks/qube/runs/<id>                 receive("run", ...): a run's webhooks
    POST webhooks/qube/connections/<id>          receive("connection", ...): a connection's
    POST webhooks/qube/requests/<id>             receive("request", ...): a plain request's
    POST qube/questions/runs/<id>                answer: your user's choice, with its fields
    GET  qube/questions/runs/<id>/search         search: a record field's matches, as JSON
    POST qube/runs/<id>/retry_start              retry_start: an unconfirmed start sent again
    POST qube/runs/<id>/redeliver                redeliver: a stuck run's latest event sent again
    GET  qube/assets/<name>                      asset: the behaviour script and the stylesheet
    GET  qube/storyboard[/<screen>]              every screen with sample data (the storyboard setting)
    GET  qube/storyboard/<screen>/search         storyboard_search: matches from the samples
    POST qube/storyboard/<screen>/answer         storyboard_answer: sends nothing

Onboarding, the questions and the retry go behind your sign-in (and CSRF, for the POSTs). The
webhooks go behind nothing: the signature is what proves QuBe Sync sent them.
"""
import json
import logging
import math
import os
import time
from typing import Any, Callable, Dict, Mapping, Optional, Tuple, Union
from urllib.parse import urlparse

from .. import webhooks
from ..v2 import APIError
from ._defaults import client, quick_client
from ._errors import NotReady, RealtimeRequired
from ._messages import MESSAGES, t
from ._job import CONNECTION_KIND, REQUEST_KIND, RUN_KIND, enqueue_in_process
from ._operation import NETWORK_ERRORS
from ._settings import settings
from ._models import ENDED_STATES
from ._store import CONNECTION, QUEUED_REQUEST, QUICKBOOKS_RECORD, RUN, current_store
from ._views import QuestionView, RunStatusView

log = logging.getLogger("qubesync.kit")

__all__ = [
    "Reply",
    "CHANGED",
    "MOVED_ON",
    "NOT_STARTING",
    "NOT_QUIET",
    "REDELIVERY_REFUSED",
    "NO_ANSWER",
    "RUNS_GOING",
    "DISCONNECT_NO_ANSWER",
    "ERROR_KEY",
    "REFUSAL_KEY",
    "back_with_refusal",
    "kept_refusal",
    "question_context_kept",
    "SIGNATURE_HEADER",
    "MAX_WEBHOOK_BODY",
    "receive",
    "connect",
    "onboarding",
    "company_file",
    "confirm_link",
    "reject_link",
    "disconnect",
    "answer",
    "search",
    "retry_start",
    "redeliver",
    "authorized_run",
    "owner_answers",
    "question_context",
    "run_status_context",
    "choice",
    "answer_data",
    "number",
    "rows_data",
    "refusal",
    "back",
    "back_with_error",
    "ASSETS",
    "STATIC_DIR",
    "asset",
    "storyboard_on",
    "storyboard_search",
    "storyboard_answer",
]

# What the page says when a route can't, as message keys (qubesync.kit.t; the messages
# setting rewords them).
CHANGED = "errors.question_changed"
MOVED_ON = "errors.question_moved_on"
NOT_STARTING = "errors.not_starting"
NOT_QUIET = "errors.not_quiet"
REDELIVERY_REFUSED = {409: "errors.no_update_yet", 429: "errors.checked_just_now"}
NO_ANSWER = "errors.unreachable"
RUNS_GOING = "errors.still_syncing"
DISCONNECT_NO_ANSWER = "errors.disconnect_unreachable"

# Where an adapter keeps a Reply's error for the templates to show once (session key, cookie).
ERROR_KEY = "qubesync_error"
# Where it keeps a refused answer (token, choice, message, values), for its question to show with
# what was typed. Only in a session: without one it keeps the message as the error.
REFUSAL_KEY = "qubesync_refusal"
# A refused answer's fields kept for the page to fill again: these types, this many characters.
KEPT_TYPES = ("text", "number", "boolean", "select")
KEPT_CHARACTERS = 1000
# A refusal no page has shown this long after it's kept is dropped, as a flash would be.
REFUSAL_SECONDS = 300

# What to check, by the reason a webhook's signature was refused.
SIGNATURE_HINTS = {
    "mismatch": "it isn't signed with QUBE_WEBHOOK_SECRET (the webhook_secret setting). Set that to this "
    "app's webhook secret, which `qube env --write .env` writes, and restart; QuBe Sync sends it again",
    "stale": "its signature's time is over 5 minutes from this server's clock. Check the clock",
    "missing": "it has no X-Qube-Signature header, so it isn't from QuBe Sync",
    "malformed": "its X-Qube-Signature header isn't t=<seconds>,v1=<hex>, so it isn't from QuBe Sync",
}

# The largest body taken: a pull_changes page can be a few megabytes. Anything larger is
# answered 413 before it's read.
MAX_WEBHOOK_BODY = 5 * 1024 * 1024
SIGNATURE_HEADER = webhooks.HEADER

_MODELS = {RUN_KIND: RUN, CONNECTION_KIND: CONNECTION, REQUEST_KIND: QUEUED_REQUEST}


class Reply(object):
    """What a route answers: a status, and text, JSON or a redirect's location. error is a
    message for the page the redirect goes back to, which the adapter keeps for the templates
    to show once; fallback is the Reply to answer when it can't keep it (no session). refusal,
    for a refused answer, is what its question shows (token, choice, message, values), which an
    adapter with a session keeps in place of error (REFUSAL_KEY)."""

    def __init__(self, status, text=None, json=None, location=None, error=None, fallback=None, refusal=None):
        # type: (int, Optional[str], Any, Optional[str], Optional[str], Optional[Reply], Optional[Dict[str, Any]]) -> None
        self.status = status
        self.text = text
        self.json = json
        self.location = location
        self.error = error
        self.fallback = fallback
        self.refusal = refusal

    def __repr__(self):
        return "<Reply %d%s>" % (self.status, " -> %s" % self.location if self.location else "")


# -- Webhooks --------------------------------------------------------------------------------


def receive(kind, id, body, signature, enqueue=None, path=None):
    # type: (str, Any, Optional[bytes], Optional[str], Optional[Callable[[Dict[str, Any]], Any]], Optional[str]) -> Reply
    """QuBe Sync's webhooks at POST webhooks/qube/runs/<run id>, the URL each run was started
    with (Run.webhook_url), at webhooks/qube/connections/<connection id>, each connection's
    (Connection.webhook_url), and at webhooks/qube/requests/<id>, each plain request's
    (QueuedRequest.webhook_url). It only verifies the delivery, checks the row is
    there and enqueues it, so it answers well inside the 5 seconds QuBe Sync waits: the job
    does the rest.

    body is the raw bytes the signature is over, before anything parses them (None when the
    adapter found it over MAX_WEBHOOK_BODY). enqueue is the adapter's default queue, used when
    the enqueue setting isn't set. path is the request's, for the log."""
    if body is None or len(body) > MAX_WEBHOOK_BODY:
        log.warning("QuBe Sync: refused a webhook: its body is over %d bytes", MAX_WEBHOOK_BODY)
        return Reply(413)
    try:
        webhooks.verify(body, signature, secrets=settings().webhook_secret)
    except webhooks.SignatureError as error:
        # The reason is safe to log; never the secret, the signature or the body.
        log.warning(
            "QuBe Sync: refused a webhook: %s (%s): %s",
            error.reason,
            path or "%s %s" % (kind, id),
            SIGNATURE_HINTS.get(error.reason, ""),
        )
        return Reply(401)
    except ValueError as error:
        # Signed, but not a JSON object: nothing a job could take.
        log.warning("QuBe Sync: refused a webhook: its body isn't a JSON object (%s)", type(error).__name__)
        return Reply(400)

    id = str(id)
    # A row that isn't there (deleted, or a wrong webhook_url): QuBe Sync retries it, and shows
    # it as a failed delivery.
    if current_store().get(_MODELS[kind], id) is None:
        return Reply(404)

    # The signature covers the body, not the URL, so the id is only a pointer: the job checks
    # the event's reference and connection id against the row. The body goes as text, which
    # any queue can carry; the job parses it again. A 200 tells QuBe Sync it's taken and it
    # won't send it again, so a queue that didn't take it answers 503 and QuBe Sync retries.
    text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else str(body)
    if _enqueued({"kind": kind, "id": id, "body": text}, enqueue):
        return Reply(200)
    return Reply(503)


def _enqueued(delivery, default):
    # type: (Dict[str, Any], Optional[Callable[[Dict[str, Any]], Any]]) -> bool
    # False from the enqueue, or an error from it, is a delivery not taken. Logged without the
    # body, or the error's message, which could carry it.
    config = settings()
    enqueue = config.enqueue if config.is_set("enqueue") else (default or enqueue_in_process)
    try:
        result = enqueue(delivery)
    except Exception as error:
        log.error(
            "QuBe Sync: couldn't enqueue a webhook for %s %s (%s); answered 503 so QuBe Sync sends it again",
            delivery["kind"],
            delivery["id"],
            type(error).__name__,
        )
        return False
    if result is False:
        log.error(
            "QuBe Sync: couldn't enqueue a webhook for %s %s: the enqueue returned False; answered 503 "
            "so QuBe Sync sends it again",
            delivery["kind"],
            delivery["id"],
        )
        return False
    return True


# -- Onboarding ------------------------------------------------------------------------------


def connect(request, form, referer=None, host=None, production=True):
    # type: (Any, Mapping[str, Any], Optional[str], Optional[str], bool) -> Reply
    """POST quickbooks/connections, from a "Connect QuickBooks Desktop" button, with an
    optional name: the account's newest never-connected connection back through setup, or a
    new one (none yet, or new=1). type is "realtime" or "standard" (default: the
    connection_type setting); any other answers 422, and only a never-connected connection of
    that type is sent back through setup. With simulated=1, unless production (the production
    setting, else the adapter's guess), a new connection to a simulated company file, and back
    to referer. The README's "Routes" has the details."""
    account = _signed_in_account(request)
    if account is None:
        return Reply(401, text="Sign in to connect QuickBooks Desktop.")
    if str(form.get("simulated") or "") == "1":
        return _connect_simulated(account, form, referer, host, settings().get("production", production))

    type_name = str(form.get("type") or "") or settings().connection_type
    if type_name not in ("realtime", "standard"):
        return Reply(422, text="type is realtime or standard.")

    store = current_store()
    if str(form.get("new") or "") != "1":
        owner_type, owner_id = store.key_for(account)
        waiting = store.first(
            CONNECTION,
            order=["-created_at", "-id"],
            owner_type=owner_type,
            owner_id=owner_id,
            status=("pending", "setup_cancelled"),
            connection_type=type_name,
        )
        if waiting is None:
            waiting = _untyped_never_connected(store, owner_type, owner_id, type_name)
        if waiting is not None:
            return _send_to_setup(waiting)

    made = store.create(
        CONNECTION, owner=account, name=_connection_name(form), status="pending", connection_type=type_name
    )
    return _send_to_setup(made, fresh=True)


# How many never-connected rows of another type Connect asks QuBe Sync about.
UNTYPED_LOOKUPS = 3


def _untyped_never_connected(store, owner_type, owner_id, type_name):
    # type: (Any, str, str, str) -> Any
    # A never-connected row no event has typed (revision None) whose type QuBe Sync says is
    # type_name: a row from before 0.5.0, which the migration labelled realtime. Each lookup is
    # short (the quick client), the first that gets no answer ends them, and one checked isn't
    # asked again (revision 0).
    rows = store.filter(
        CONNECTION,
        order=["-created_at", "-id"],
        limit=UNTYPED_LOOKUPS,
        owner_type=owner_type,
        owner_id=owner_id,
        status=("pending", "setup_cancelled"),
        revision=None,
        connection_type__not=[type_name, "simulated"],
        qube_id__not=None,
    )
    for row in rows:
        try:
            if row.refresh_type(api=quick_client(), remember=True) == type_name:
                return row
        except (APIError,) + NETWORK_ERRORS as error:
            log.warning("QuBe Sync: couldn't read connection %s's type (%s); not reusing it", row.id, type(error).__name__)
            if not isinstance(error, APIError):
                return None  # no more waiting on QuBe Sync for this click
    return None


def _connect_simulated(account, form, referer, host, production):
    # type: (Any, Mapping[str, Any], Optional[str], Optional[str], Any) -> Reply
    if production is not False:
        return Reply(404, text="Not found.")

    made = current_store().create(
        CONNECTION, owner=account, name=_connection_name(form), status="pending", connection_type="simulated"
    )
    created = client().create_connection(webhook_url=made.webhook_url, name=made.name, type="simulated")
    made.qube_id = created["id"]
    made._kit_store.save(made, fields=["qube_id"])
    return Reply(303, location=back(referer, host))


def onboarding(request, connection_id):
    # type: (Any, Any) -> Reply
    """POST quickbooks/connections/<id>/onboarding: sends one of the signed-in account's
    connections back through setup (a new company file, a Web Connector set up again), with
    its webhook URL brought up to date. Another account's connection answers 404."""
    account = _signed_in_account(request)
    if account is None:
        return Reply(401, text="Sign in to connect QuickBooks Desktop.")

    store = current_store()
    owner_type, owner_id = store.key_for(account)
    found = store.get(CONNECTION, connection_id)
    if not _owned(found, owner_type, owner_id):
        return Reply(404, text="Not found.")
    return _send_to_setup(found)


def company_file(request, connection_id):
    # type: (Any, Any) -> Reply
    """POST quickbooks/connections/<id>/company_file: sends the customer to switch one of the
    signed-in account's connections to another company file (its links.company_file, renewed
    as onboarding's is). QuBe Sync then sends connection.company_file_changed. A simulated
    connection, or one QuBe Sync never answered, answers 404, as another account's does."""
    account = _signed_in_account(request)
    if account is None:
        return Reply(401, text="Sign in to connect QuickBooks Desktop.")

    store = current_store()
    owner_type, owner_id = store.key_for(account)
    found = store.get(CONNECTION, connection_id)
    if not _owned(found, owner_type, owner_id) or not found.qube_id or found.simulated():
        return Reply(404, text="Not found.")
    return _send_to_setup(found, link="company_file")


def confirm_link(request, connection_id, link_id, referer=None, host=None):
    # type: (Any, Any, Any, Optional[str], Optional[str]) -> Reply
    """POST quickbooks/connections/<id>/links/<link_id>/confirm, from the review links template:
    one of the signed-in account's connections' links under review is the same record
    (Connection.confirm_link), then back to the page. One settled already (a second click,
    another tab) goes back as it is. Another account's connection, or a link not on it, is 404."""
    return _settle_link(request, connection_id, link_id, "confirm_link", referer, host)


def reject_link(request, connection_id, link_id, referer=None, host=None):
    # type: (Any, Any, Any, Optional[str], Optional[str]) -> Reply
    """POST quickbooks/connections/<id>/links/<link_id>/reject: the link isn't the same record
    (Connection.reject_link)."""
    return _settle_link(request, connection_id, link_id, "reject_link", referer, host)


def _settle_link(request, connection_id, link_id, how, referer, host):
    # type: (Any, Any, Any, str, Optional[str], Optional[str]) -> Reply
    account = _signed_in_account(request)
    if account is None:
        return Reply(401, text="Sign in to connect QuickBooks Desktop.")

    store = current_store()
    owner_type, owner_id = store.key_for(account)
    found = store.get(CONNECTION, connection_id)
    if not _owned(found, owner_type, owner_id):
        return Reply(404, text="Not found.")
    link = store.get(QUICKBOOKS_RECORD, link_id)
    if link is None or str(link.connection_id) != str(found.id):
        return Reply(404, text="Not found.")
    if link.under_review():
        try:
            getattr(found, how)(link)
        except ValueError:
            pass  # settled meanwhile (a second click, another tab)
    return Reply(303, location=back(referer, host))


def disconnect(request, connection_id, referer=None, host=None):
    # type: (Any, Any, Optional[str], Optional[str]) -> Reply
    """DELETE quickbooks/connections/<id> (or POST .../<id>/disconnect, from a form):
    disconnects one of the signed-in account's connections. QuBe Sync deletes its connection
    (already gone counts), then the row goes (Connection.disconnect). Refused while a run or
    request hasn't ended. Another account's connection answers 404. Back to the page, with why
    when it didn't go through."""
    account = _signed_in_account(request)
    if account is None:
        return Reply(401, text="Sign in to disconnect QuickBooks Desktop.")

    store = current_store()
    owner_type, owner_id = store.key_for(account)
    found = store.get(CONNECTION, connection_id)
    if not _owned(found, owner_type, owner_id):
        return Reply(404, text="Not found.")
    if _work_going(store, found):
        return back_with_error(RUNS_GOING, 409, referer, host)

    try:
        _delete_on_qube(found)
    except NETWORK_ERRORS:
        return back_with_error(DISCONNECT_NO_ANSWER, 503, referer, host)
    found.disconnect()
    return Reply(303, location=back(referer, host))


def _work_going(store, connection):
    # type: (Any, Any) -> bool
    # A start refused as realtime_required isn't going: nothing of it is at QuBe Sync. The kit's
    # own link checks don't count either: they go with the connection.
    states = list(ENDED_STATES) + ["realtime_required"]
    if store.exists(RUN, connection_id=connection.id, state__not=states):
        return True
    going = store.values(QUEUED_REQUEST, "operation", connection_id=connection.id, ended_at=None)
    return any(not str(slug).startswith("qubesync.check_links:") for slug in going)


# Already gone there (404) is gone.
def _delete_on_qube(connection):
    # type: (Any) -> None
    if not connection.qube_id:
        return
    try:
        client().delete_connection(connection.qube_id)
    except APIError as error:
        if error.status != 404:
            raise


def _signed_in_account(request):
    # type: (Any) -> Any
    account = settings().current_account(request)
    if account is None:
        log.warning("QuBe Sync: refused a connect: current_account found no signed-in account")
    return account


def _owned(connection, owner_type, owner_id):
    # type: (Any, str, str) -> bool
    return connection is not None and connection.owner_type == owner_type and str(connection.owner_id) == owner_id


def _connection_name(form):
    # type: (Mapping[str, Any]) -> Optional[str]
    name = str(form.get("name") or "").strip()
    return name[:255] or None


def _send_to_setup(connection, fresh=False, link="onboarding"):
    # type: (Any, bool, str) -> Reply
    # fresh: a row this request wrote, which no earlier create can have been made for. Any
    # other row without an id may have an earlier create that landed before its id was saved:
    # that connection, not a second one. link: the connection's link to send them to, else its
    # onboarding.
    if not fresh and not connection.qube_id:
        connection.adopt_qube_connection()
    api = client()
    if connection.qube_id:
        api.update_connection(connection.qube_id, webhook_url=connection.webhook_url)
        made = api.regenerate_onboarding(connection.qube_id)
    else:
        made = api.create_connection(
            webhook_url=connection.webhook_url, name=connection.name, type=connection.connection_type
        )
        connection.qube_id = made["id"]
        connection._kit_store.save(connection, fields=["qube_id"])

    # 303, so the browser follows the POST with a GET.
    links = made.get("links") or {}
    return Reply(303, location=links.get(link) or links["onboarding"])


# -- Questions and the start retry -----------------------------------------------------------


def owner_answers(request, record, run):
    # type: (Any, Any, Any) -> bool
    """The default authorize_question: the signed-in account (current_account) owns the run's
    connection. Compared by type and id, as the connection keeps them, so a None or unsaved
    account never matches."""
    account = settings().current_account(request)
    store = run._kit_store
    if account is None or not store.persisted(account):
        return False

    owner_type, owner_id = store.key_for(account)
    connection = run.connection
    return owner_type == connection.owner_type and owner_id == str(connection.owner_id)


def authorized_run(request, run_id, action):
    # type: (Any, Any, str) -> Union[Reply, Tuple[Any, Any, Any]]
    """(run, operation class, record) for a route that names a run, when the run, its
    operation and its record are there and authorize_question(request, record, run) says
    True; else the Reply that refuses it, logged. Only True lets it through: a truthy record,
    or a forgotten return, doesn't. A refusal answers as a run that doesn't exist does (404),
    so a user can't tell another customer's run is there. The default authorize_question reads
    current_account, which raises NotConfigured while it isn't set, as every unset setting
    does at its first use."""
    config = settings()
    store = current_store()
    found = store.get(RUN, run_id)
    operation = config.operation_class(found.operation) if found is not None else None
    record = _record_for(store, operation, found) if operation is not None else None
    if record is None:
        return Reply(404, text="Not found.")

    if config.authorize_question(request, record, found) is not True:
        log.warning("QuBe Sync: refused %s for run %s: authorize_question said no", action, found.id)
        return Reply(404, text="Not found.")
    return found, operation, record


def _record_for(store, operation, run):
    # type: (Any, Any, Any) -> Any
    try:
        return operation.record_for(run)
    except store.not_found_errors:  # a find_record written with get()
        return None


def answer(request, run_id, form, referer=None, host=None):
    # type: (Any, Any, Mapping[str, Any], Optional[str], Optional[str]) -> Reply
    """POST qube/questions/runs/<id>: posts your user's choice, with what they filled in for
    its fields, to the question's links.decisions, and sends them back to the page (referer,
    when it's this app's: host), with why when it didn't go through. The question is forgotten
    once it's answered, or once QuBe Sync says it was answered or asked again since (a 409, or
    a 400 such as not_awaiting_input): either way the run has moved past it, so it reads as
    running until its next webhook. A cancel reads "Cancelling…" until then."""
    found = authorized_run(request, run_id, "an answer or search")
    if isinstance(found, Reply):
        return found
    run, operation, record = found
    question = run.open_question
    links = run.links or {}
    picked = choice(question, form.get("choice"))
    if picked is None or not links.get("decisions"):
        return back_with_error(CHANGED, 409, referer, host)

    asked = operation(record, run)
    try:
        client().answer(links["decisions"], choice=picked["id"], data=answer_data(picked, form))
    except APIError as error:
        if error.status not in (400, 409, 422):
            raise
        # A field QuBe Sync couldn't take: its errors.detail says which.
        if error.status == 422:
            return back_with_refusal(question, picked, form, refusal(error), referer, host)
        asked.answered(question.get("token"), taken=True)
        return back_with_error(MOVED_ON, 409, referer, host)
    asked.answered(question.get("token"), taken=True, cancelling=_cancel(picked))
    return Reply(303, location=back(referer, host))


def search(request, run_id, args):
    # type: (Any, Any, Mapping[str, Any]) -> Reply
    """GET qube/questions/runs/<id>/search: the matches for a record field, for what your user
    typed: [{value, label, detail}], at most 20, from the question's links.search, which a run
    sets while it asks with one. q of 2 to 100 characters and a field name of at most 100 are
    asked about; anything else has no matches. A rows field's search names its row (row, at
    most 200 characters)."""
    found = authorized_run(request, run_id, "an answer or search")
    if isinstance(found, Reply):
        return Reply(found.status, json=[])
    run = found[0]
    links = run.links or {}
    q = str(args.get("q") or "").strip()
    field = str(args.get("field") or "")
    row = str(args.get("row") or "")  # a rows field's row key, at most 200 characters
    if not links.get("search"):
        return Reply(409, json=[])
    if not _searchable(q, field):
        return Reply(200, json=[])

    try:
        return Reply(200, json=client().search(links["search"], field=field, q=q, row=row if 0 < len(row) <= 200 else None))
    except APIError as error:
        if not 400 <= error.status < 500:
            raise
        return Reply(error.status, json=[])  # the question has changed (409), say


# What a search is asked about: q of 2 to 100 characters, a field name of 1 to 100. Empty
# browses (the list's first records, as a box is focused); one letter isn't a search.
def _searchable(q, field):
    # type: (str, str) -> bool
    return (q == "" or 2 <= len(q) <= 100) and 1 <= len(field) <= 100


def _cancel(picked):
    # type: (Dict[str, Any]) -> bool
    return picked.get("role") == "cancel" if "role" in picked else picked.get("id") == "cancel"


def retry_start(request, run_id, referer=None, host=None):
    # type: (Any, Any, Optional[str], Optional[str]) -> Reply
    """POST qube/runs/<id>/retry_start, from the run status template's "Try sending again"
    button: sends a start QuBe Sync never confirmed (a run still "starting", or one refused as
    realtime_required once the connection is upgraded) again, with the
    same reference as its Idempotency-Key (Run.retry_start), so a start that did land answers
    with its run rather than making another. authorize_question decides who may, as for
    answering the run's questions."""
    found = authorized_run(request, run_id, "a start retry")
    if isinstance(found, Reply):
        return found
    run = found[0]
    if run.state not in ("starting", "realtime_required"):
        return back_with_error(NOT_STARTING, 409, referer, host)

    try:
        run.retry_start()
    except (APIError, RealtimeRequired, NotReady) + NETWORK_ERRORS as error:
        # Refused (the run is now failed), still standard, no answer again (still unconfirmed),
        # or a run from before a company file change still being settled: the status says which.
        log.warning("QuBe Sync: run %s's start retry didn't go through (%s)", run.id, type(error).__name__)
    return Reply(303, location=back(referer, host))


def redeliver(request, run_id, referer=None, host=None):
    # type: (Any, Any, Optional[str], Optional[str]) -> Reply
    """POST qube/runs/<id>/redeliver, from the run status template's "Check for updates"
    button on a run that looks stuck (Run.looks_stuck): QuBe Sync sends the run's latest
    event again, through the webhook route. Back to the page, with why when it can't."""
    found = authorized_run(request, run_id, "a redelivery")
    if isinstance(found, Reply):
        return found
    run = found[0]
    if not run.looks_stuck():
        return back_with_error(NOT_QUIET, 409, referer, host)

    try:
        client().redeliver_run(run.connection.qube_id, run.qube_run_id)
    except APIError as error:
        if error.status not in REDELIVERY_REFUSED:
            raise
        return back_with_error(REDELIVERY_REFUSED[error.status], error.status, referer, host)
    except NETWORK_ERRORS:
        return back_with_error(NO_ANSWER, 503, referer, host)
    return Reply(303, location=back(referer, host))


def back_with_error(message, status, referer=None, host=None):
    # type: (str, int, Optional[str], Optional[str]) -> Reply
    """Back to the page with message (a message key, such as CHANGED, or the sentence itself)
    for the templates to show once, or, where the adapter can't keep it, as text with status."""
    if message in MESSAGES:
        message = t(message)
    return Reply(303, location=back(referer, host), error=message, fallback=Reply(status, text=message))


# -- The templates' context ------------------------------------------------------------------


def kept_refusal(kept):
    # type: (Any) -> Optional[Dict[str, Any]]
    """A refusal as an adapter kept it, or None once it's over REFUSAL_SECONDS old."""
    if not isinstance(kept, dict):
        return None
    at = kept.get("at")
    if isinstance(at, (int, float)) and time.time() - at > REFUSAL_SECONDS:
        return None
    return kept


def question_context_kept(record, operation, action_for, error=None, session=None):
    # type: (Any, str, Callable[[Any], str], Optional[str], Any) -> Dict[str, Any]
    """question_context with the refusal a session keeps (REFUSAL_KEY), taken only by the question
    it was for, so a page's other questions leave it alone; a stale one is dropped."""
    kept = session.get(REFUSAL_KEY) if session is not None else None
    refusal = kept_refusal(kept)
    if kept is not None and refusal is None:
        session.pop(REFUSAL_KEY, None)
    values = question_context(record, operation, action_for, error=error, refusal=refusal)
    question = values["question"]
    if refusal is not None and question is not None and question.refused_choice is not None:
        session.pop(REFUSAL_KEY, None)
    return values


def question_context(record, operation, action_for, error=None, refusal=None):
    # type: (Any, str, Callable[[Any], str], Optional[str], Optional[Dict[str, Any]]) -> Dict[str, Any]
    """What the question template (qubesync/question.html) reads: question, a QuestionView of
    the open question of record's latest run of operation (a slug), or None when it isn't
    asking; prompt (as QuBe Sync sent it), run, action (action_for(run), its question route)
    and error (a message to show once). refusal is what a refused answer left (REFUSAL_KEY),
    shown only on the question it was for. Raises ValueError for a slug none of your operations
    has."""
    _check_operation(operation)
    run = current_store().model(RUN).latest_for(record, operation)
    question = QuestionView.from_run(run, action_for, error=error, refusal=refusal if isinstance(refusal, dict) else None)
    if question is None:
        return {"question": None, "prompt": None, "run": run, "action": None, "error": error}
    return {"question": question, "prompt": question.prompt, "run": run, "action": question.action_url, "error": error}


def run_status_context(record, operation, retry_action_for, redeliver_action_for=None, connection=None, error=None):
    # type: (Any, str, Callable[[Any], str], Optional[Callable[[Any], str]], Any, Optional[str]) -> Dict[str, Any]
    """What the run status template (qubesync/run_status.html) reads: run_status, a
    RunStatusView of the record's SyncStatus on connection (else on the latest run's), and its
    parts as before: sync, status, run, summary, state, detail, retry_action, redeliver_action
    and error (a message to show once). Raises ValueError for a slug none of your operations
    has."""
    from ._sync_status import SyncStatus

    _check_operation(operation)
    if connection is not None:
        sync = connection.sync_status(record, operation)
    else:
        sync = SyncStatus.latest(record, operation)
    view = RunStatusView.from_sync(sync, retry_action_for, redeliver_action_for, error=error, connection=connection)
    return {
        "run_status": view,
        "sync": sync,
        "status": sync.status,
        "run": sync.run,
        "summary": view.summary,
        "state": view.state,
        "detail": view.detail,
        "retry_action": view.retry_url,
        "redeliver_action": view.redeliver_url,
        "error": error,
    }


def _check_operation(operation):
    # type: (str) -> None
    if settings().operation_class(operation) is None:
        raise ValueError("QuBe Sync: no operation has the slug %r (the operations setting)" % (operation,))


# -- The answer's parts ----------------------------------------------------------------------


def choice(question, choice_id):
    # type: (Optional[Dict[str, Any]], Any) -> Optional[Dict[str, Any]]
    """The choice your user picked, while the question still offers it."""
    for offered in (question or {}).get("choices") or []:
        if offered.get("id") == choice_id:
            return offered
    return None


def answer_data(picked, form):
    # type: (Dict[str, Any], Mapping[str, Any]) -> Dict[str, Any]
    """The choice's own fields from the form (data[<name>]), each as its type: a checkbox True
    or False, a number as a number (or as typed, for QuBe Sync's 422 to name), and a blank one
    left out. A rows field is {row key: {column: value}} from data[<name>][<row key>][<column>]."""
    data = {}  # type: Dict[str, Any]
    for field in picked.get("fields") or []:
        name = field["name"]
        if field.get("type") == "rows":
            data[name] = rows_data(field, form)
            continue
        text = str(form.get("data[%s]" % name) or "").strip()
        if field.get("type") == "boolean":
            data[name] = text == "true"
        elif text:
            data[name] = number(text) if field.get("type") == "number" else text
    return data


def rows_data(field, form):
    # type: (Dict[str, Any], Mapping[str, Any]) -> Dict[str, Dict[str, Any]]
    """A rows field's answer: each row's filled columns of those it asks, by row key. QuBe Sync
    drops a column the row's other answers say doesn't apply, and names a required one left out."""
    columns = field.get("columns") or []
    rows = {}  # type: Dict[str, Dict[str, Any]]
    for row in field.get("rows") or []:
        values = {}  # type: Dict[str, Any]
        for column in columns:
            if column["name"] not in (row.get("columns") or []):
                continue
            text = str(form.get("data[%s][%s][%s]" % (field["name"], row["key"], column["name"])) or "").strip()
            # A checkbox, as a choice's: true or false (QuBe Sync drops one whose "when" doesn't hold).
            if column.get("type") == "boolean":
                values[column["name"]] = text == "true"
                continue
            if text:
                values[column["name"]] = number(text) if column.get("type") == "number" else text
        rows[row["key"]] = values
    return rows


def number(text):
    # type: (str) -> Any
    """text as an int or a float, or as it is when it isn't a finite number."""
    try:
        return int(text)
    except ValueError:
        pass
    try:
        parsed = float(text)
    except ValueError:
        return text
    return parsed if math.isfinite(parsed) else text


def refusal(error):
    # type: (APIError) -> str
    """What QuBe Sync said was wrong with an answer, in words (its errors.detail)."""
    try:
        detail = json.loads(error.body)["errors"]["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    if detail:
        return t("errors.answer_refused_with", detail=detail)
    return t("errors.answer_refused")


def back_with_refusal(question, picked, form, message, referer=None, host=None):
    # type: (Dict[str, Any], Dict[str, Any], Mapping[str, Any], str, Optional[str], Optional[str]) -> Reply
    """Back to the question with why it was refused and what was typed in its own simple fields
    (not a search's pick or a rows field), when that fits a cookie session (KEPT_CHARACTERS)."""
    from ._views import FieldView

    values = {}  # type: Dict[str, str]
    for field in picked.get("fields") or []:
        if not isinstance(field, dict) or FieldView.type_of(field) not in KEPT_TYPES:
            continue
        name = str(field.get("name") or "")
        text = form.get("data[%s]" % name)
        if isinstance(text, str) and text:
            values[name] = text
    if sum(len(name) + len(text) for name, text in values.items()) > KEPT_CHARACTERS:
        values = {}
    kept = {
        "token": str(question.get("token") or ""),
        "choice": str(picked.get("id") or ""),
        "message": message,
        "values": values,
        "at": int(time.time()),
    }
    reply = back_with_error(message, 422, referer, host)
    reply.refusal = kept
    return reply


def back(referer, host):
    # type: (Optional[str], Optional[str]) -> str
    """The page the request came from, when it's this app's; else /."""
    if not referer:
        return "/"
    if _local_path(referer):
        return referer
    if host and urlparse(referer).netloc == host:
        return referer
    return "/"


# A path on this app ("/invoices/1"), not one a browser takes as another host
# ("//evil.example", "/\\evil.example").
def _local_path(referer):
    # type: (str) -> bool
    return referer.startswith("/") and not referer.startswith(("//", "/\\"))


# -- The assets and the storyboard -----------------------------------------------------------

# The behaviour script and the opt-in stylesheet: one copy, in the Django app's static
# directory (qubesync/question.js, qubesync/qubesync.css), served by each adapter.
STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "django", "static", "qubesync")
ASSETS = {"question.js": "text/javascript; charset=utf-8", "qubesync.css": "text/css; charset=utf-8"}


def asset(name):
    # type: (str) -> Optional[Tuple[str, str]]
    """(path, content type) for one of ASSETS, or None: nothing else is served."""
    if name not in ASSETS:
        return None
    return os.path.join(STATIC_DIR, name), ASSETS[name]


def storyboard_on(development):
    # type: (bool) -> bool
    """The storyboard setting, else development (the adapter's guess)."""
    return settings().get("storyboard", development) is True


def storyboard_search(key, args):
    # type: (str, Mapping[str, Any]) -> Reply
    """GET qube/storyboard/<screen>/search: the sample's matches, as the search route answers."""
    from ._storyboard import find, matches

    screen = find(key)
    if screen is None:
        return Reply(404, json=[])
    return Reply(200, json=matches(screen, args.get("field"), args.get("q"), args.get("row")))


def storyboard_answer(key, screen_url):
    # type: (str, str) -> Reply
    """POST qube/storyboard/<screen>/answer: sends nothing, and goes back to the screen, which
    says so."""
    from ._storyboard import find

    if find(key) is None:
        return Reply(404, text="Not found.")
    return Reply(303, location="%s?sent=0" % screen_url)
