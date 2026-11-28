"""Work from the old company file: a record's last run or plain request, made before its
connection last switched company file (company_file_changed_at) and not ended here, settled with
QuBe Sync before the record is sent again, so the old file's ids and input never go out twice.

Known at QuBe Sync (a qube id, or found by its reference): cancelled there (a request discarded)
and ended here once QuBe Sync says it failed or was cancelled. One QuBe Sync ran to the end waits
for its own webhook (its links come in stale, for LinkCheck). Never known: ended here once
UNCONFIRMED_AFTER has passed since its last send. Otherwise OldFileWorkPending. Called outside the
connection's lock: it calls QuBe Sync. README, "The rules, in one place".
"""
import datetime
import json
import logging
from typing import Any, Dict, Optional

from .. import webhooks
from ..v2 import APIError
from ._defaults import client
from ._errors import OldFileWorkPending
from ._messages import t
from ._settings import settings
from ._store import CONNECTION, RUN

log = logging.getLogger("qubesync.kit")

__all__ = ["UNCONFIRMED_AFTER", "DELIVERY_WINDOW", "old", "settle_run", "settle_request", "check_held_links"]

# Seconds after its last send by which a start or queue QuBe Sync never acknowledged can't still
# land (the client gives up after 60).
UNCONFIRMED_AFTER = 5 * 60
# Seconds a request QuickBooks answered waits for its webhook (QuBe Sync retries for ~8 hours)
# before it's ended here without it.
DELIVERY_WINDOW = 24 * 60 * 60
REASON = "The connection was switched to another company file."
RUN_ENDED = ("completed", "failed", "cancelled")
REQUEST_ENDED = ("response_received", "error", "timed_out", "discarded")
REQUEST_WAITING = ("waiting", "retryable")
LINK_CHECK_PREFIX = "qubesync.check_links:"


def _network_errors():
    # type: () -> Any
    from ._operation import NETWORK_ERRORS

    return NETWORK_ERRORS


def old(row, connection):
    # type: (Any, Any) -> bool
    """row is the old file's and hasn't ended here."""
    return row is not None and not row.ended() and connection.before_company_file_change(row)


def settle_run(run, connection):
    # type: (Any, Any) -> None
    """Ends run here once QuBe Sync confirms it's over, or raises OldFileWorkPending."""
    if not old(run, connection):
        return
    if run.realtime_required():
        _end_run(run, "cancelled")  # QuBe Sync stored nothing
        return
    try:
        remote = None if run.qube_run_id else _find_by_reference(run, connection)
        if not run.qube_run_id and remote is None:
            if _older_than(run, _last_sent(run), UNCONFIRMED_AFTER):
                _end_run(run, "cancelled")
                return
            _pending(run, "its start may still reach QuBe Sync")
        if run.cancel_url:
            remote = _cancel_run(run, connection, run.cancel_url)
        else:
            remote = remote or _read_run(run, connection)
        if remote is not None and remote.get("state") not in RUN_ENDED and not run.cancel_url:
            links = remote.get("links") if isinstance(remote.get("links"), dict) else {}
            if links.get("cancel"):
                remote = _cancel_run(run, connection, links["cancel"])
        if remote is None:
            _end_run(run, "cancelled")  # QuBe Sync no longer has it
            return
        if remote.get("state") == "completed":
            _await_ending(run, connection, remote)
            return
        if remote.get("state") in RUN_ENDED:
            _end_run(run, remote["state"])
            return
        _pending(run, "QuBe Sync hasn't ended it yet")
    except (APIError,) + tuple(_network_errors()) as error:
        _pending(run, "QuBe Sync didn't answer (%s)" % type(error).__name__)


def settle_request(row, connection):
    # type: (Any, Any) -> None
    """Ends row here once QuBe Sync confirms it's over (or discards it), or raises
    OldFileWorkPending."""
    if not old(row, connection):
        return
    # An old file's link check: its answer settles nothing anyway, so the new file's goes at once.
    if str(row.operation).startswith(LINK_CHECK_PREFIX):
        _end_row(row, "failed", None)
        return
    if not row.qube_id:
        if _older_than(row, _last_sent(row), UNCONFIRMED_AFTER):
            _end_row(row, "failed", None)
            return
        _pending(row, "its queue may still reach QuBe Sync")
    try:
        remote = _request_at_qube(row, connection)
        if remote is not None and remote.get("state") in REQUEST_WAITING:
            client().discard_request(connection.qube_id, row.qube_id)
            remote = _request_at_qube(row, connection)
        if remote is None:
            _end_row(row, "failed", None)  # QuBe Sync no longer has it
            return
        state = remote.get("state")
        if state == "response_received" and not _older_than(row, _last_sent(row), DELIVERY_WINDOW):
            _pending(row, "QuickBooks answered it; its webhook brings the answer")
        if state in REQUEST_ENDED:
            _end_row(row, state, remote.get("error"))
            return
        _pending(row, "QuickBooks has it (%s)" % state)
    except (APIError,) + tuple(_network_errors()) as error:
        _pending(row, "QuBe Sync didn't answer (%s)" % type(error).__name__)


def check_held_links(connection):
    # type: (Any) -> None
    """After an old file's event wrote links stale: checked at once when the connection is
    connected."""
    from ._link_check import LinkCheck
    from ._store import QUICKBOOKS_RECORD

    store = connection._kit_store
    fresh = store.get(CONNECTION, connection.id)
    if fresh is None:
        return
    try:
        if fresh.connected() and store.exists(QUICKBOOKS_RECORD, connection_id=fresh.id, stale_since__not=None):
            LinkCheck.start(fresh)
    except (APIError, OldFileWorkPending) + tuple(_network_errors()) as error:
        log.warning("QuBe Sync: connection %s: couldn't check the links an old run wrote (%s)", fresh.id, type(error).__name__)


# A run QuBe Sync completed: its ending webhook is asked for again, and the record waits for it,
# since the run may have added it to the file the connection opens now. After DELIVERY_WINDOW from
# its last send, the run QuBe Sync returns stands in for the ending.
def _await_ending(run, connection, remote):
    # type: (Any, Any, Dict[str, Any]) -> None
    if _older_than(run, _last_sent(run), DELIVERY_WINDOW):
        _apply_ending(run, connection, remote)
        return
    try:
        client().redeliver_run(connection.qube_id, run.qube_run_id)
    except APIError as error:
        if error.status not in (409, 429):
            raise
    _pending(run, "QuBe Sync completed it; waiting for its ending")


# The run as QuBe Sync returns it, applied as its completed webhook would be (links stale, by the
# operation's own handler), or the run just ended here when that can't be done.
def _apply_ending(run, connection, remote):
    # type: (Any, Any, Dict[str, Any]) -> None
    store = run._kit_store
    operation = settings().operation_class(run.operation)
    record = None
    if operation is not None:
        try:
            record = operation.record_for(run)
        except store.not_found_errors:
            record = None
    if record is None or remote.get("reference") != run.reference:
        log.warning("QuBe Sync: run %s's ending never came; ended here as completed, no links", run.id)
        _end_run(run, "completed")
        return
    keys = ("reference", "workflow", "revision", "outcome", "headline", "output", "summary", "error")
    body = {key: remote[key] for key in keys if key in remote}
    body.update(
        {"event": "workflow_run.completed", "run_id": remote.get("id"), "run_state": "completed", "connection_id": connection.qube_id}
    )
    log.warning("QuBe Sync: run %s's ending never came; applying the run QuBe Sync returns", run.id)
    operation(record, run).handle(webhooks.parse(json.dumps(body)))
    _end_run(run, "completed")  # in case its revision was applied already


def _last_sent(row):
    # type: (Any) -> Any
    store = row._kit_store
    times = [store.utc(value) for value in (row.created_at, row.updated_at) if value is not None]
    return max(times) if times else None


def _older_than(row, moment, seconds):
    # type: (Any, Any, int) -> bool
    store = row._kit_store
    return moment is not None and moment < store.utc(store.now()) - datetime.timedelta(seconds=seconds)


def _find_by_reference(run, connection):
    # type: (Any, Any) -> Optional[Dict[str, Any]]
    listed = client().list_runs(connection.qube_id, reference=run.reference) or []
    found = next((made for made in listed if isinstance(made, dict) and made.get("reference") == run.reference), None)
    if found is None:
        return None
    links = found.get("links") if isinstance(found.get("links"), dict) else {}
    _columns(run, RUN, qube_run_id=found.get("id"), run_url=links.get("self"), cancel_url=links.get("cancel"))
    return found


# None when QuBe Sync no longer has it.
def _read_run(run, connection):
    # type: (Any, Any) -> Optional[Dict[str, Any]]
    try:
        return client().get_run(connection.qube_id, run.qube_run_id)
    except APIError as error:
        if error.status != 404:
            raise
        return None


# Its answer once cancelled; one already over (409) or gone (404) is read again.
def _cancel_run(run, connection, url):
    # type: (Any, Any, str) -> Optional[Dict[str, Any]]
    try:
        return client().cancel_run(url, reason=REASON)
    except APIError as error:
        if error.status not in (404, 409):
            raise
        return _read_run(run, connection)


def _request_at_qube(row, connection):
    # type: (Any, Any) -> Optional[Dict[str, Any]]
    try:
        return client().get_request(connection.qube_id, row.qube_id)
    except APIError as error:
        if error.status != 404:
            raise
        return None


# Columns only, keeping updated_at: the time of its last send. The row is read again rather than
# set, so a session that expired it on commit has nothing more to write.
def _columns(row, model, **values):
    # type: (Any, str, **Any) -> None
    store = row._kit_store
    store.update_all(model, dict(values, updated_at=row.updated_at), id=row.id)
    store.refresh(row)


# Under its lock, and only if nothing ended it meanwhile. The revision stays, so its webhooks still
# apply (with links held).
def _end_run(run, state):
    # type: (Any, str) -> None
    store = run._kit_store
    with store.locked(run) as locked:
        if locked.ended():
            return
        state = state if state in RUN_ENDED else "cancelled"
        locked.state = state
        locked.ended_at = store.now()
        locked.cancel_url = None
        locked.question = None
        locked.links = None
        if state == "cancelled":
            locked.cancel_reason = t("status.company_file_changed")
        store.save(locked, fields=["state", "ended_at", "cancel_url", "question", "links", "cancel_reason"])
        log.warning("QuBe Sync: run %s, from before its connection's company file changed, ended as %s", locked.id, state)


def _end_row(row, state, error):
    # type: (Any, str, Any) -> None
    store = row._kit_store
    with store.locked(row) as locked:
        if locked.ended():
            return
        locked.state = state
        locked.ended_at = store.now()
        locked.error = error or {"error_type": "company_file_changed"}
        store.save(locked, fields=["state", "ended_at", "error"])
        log.warning("QuBe Sync: request %s, from before its connection's company file changed, ended as %s", locked.id, state)


def _pending(row, why):
    # type: (Any, str) -> None
    what = "request" if hasattr(row, "pages_answered") else "run"
    raise OldFileWorkPending(
        "QuBe Sync: %s %s is from before its connection's company file changed and isn't over yet: %s; try again "
        "shortly" % (what, row.id, why)
    )


def pending(row, why):
    # type: (Any, str) -> None
    """Raises OldFileWorkPending for row."""
    _pending(row, why)

