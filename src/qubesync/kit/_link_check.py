"""LinkCheck: a connection's stale links (the old company file's) checked on the file it opens now.

The README's "A different company file" says what it does and what your app decides.
"""
import datetime
import logging
import re
from typing import Any, Dict, List, Optional

from ..v2 import APIError
from ._request import Request
from ._settings import settings
from ._store import QUEUED_REQUEST, QUICKBOOKS_RECORD

log = logging.getLogger("qubesync.kit")

__all__ = ["LinkCheck"]


def _network_errors():
    # type: () -> Any
    from ._operation import NETWORK_ERRORS

    return NETWORK_ERRORS


class LinkCheck(Request):
    """Checks a connection's stale links (the old company file's, after
    connection.company_file_changed) against the file it opens now, once it's connected: a plain
    request per kind, querying up to BATCH of its ids (ListID or TxnID). An id found there with
    the same name is kept (current again, with the answer's EditSequence); one found under
    another name waits for the app's review (Connection.confirm_link / reject_link); one not
    found is kept as missing. A kind that can't be looked up by id is kept as missing when the
    check starts. All are checked again on the next company file change.

    Its record is the connection, and its slug "qubesync.check_links:<kind>", so it needs no
    entry in the operations setting. The stale rows are its state: a check queued again (a
    second connected, a retried webhook) asks only about what is still stale.
    """

    SLUG_PREFIX = "qubesync.check_links:"
    BATCH = 50
    # Seconds after a check ended (or a queue got no answer) before a held record queues it again.
    RETRY_AFTER = 5 * 60

    # Which id each kind's query takes, for a kind qubesync.operations doesn't know. A kind in
    # neither is never queried: it's kept as missing.
    TXN_KINDS = frozenset(
        """
        ar_refund_credit_card bill bill_payment_check bill_payment_credit_card build_assembly charge check
        credit_card_charge credit_card_credit credit_memo deposit estimate inventory_adjustment invoice
        item_receipt journal_entry paycheck payroll_liability_adjustment payroll_liability_check
        payroll_prior_payment payroll_year_to_date_adjustment purchase_order receive_payment sales_order
        sales_receipt sales_tax_payment_check time_tracking transaction transfer transfer_inventory
        vehicle_mileage vendor_credit
        """.split()
    )
    LIST_KINDS = frozenset(
        """
        account billing_rate class currency customer customer_msg customer_type date_driven_terms employee
        entity inventory_site item item_discount item_fixed_asset item_group item_inventory
        item_inventory_assembly item_non_inventory item_other_charge item_payment item_sales_tax
        item_sales_tax_group item_service item_sites item_subtotal job_type lead other_name payment_method
        payroll_item payroll_item_non_wage payroll_item_wage price_level sales_rep sales_tax_code
        ship_method standard_terms terms to_do unit_of_measure_set vehicle vendor vendor_type
        workers_comp_code
        """.split()
    )

    kind = ""  # set on each kind's class
    _kinds = {}  # type: Dict[str, Any]

    @staticmethod
    def id_param(kind):
        # type: (Any) -> Optional[str]
        """"list_id" or "txn_id": what kind's query looks records up by, from
        qubesync.operations when it knows the query, else the lists above; None for a kind that
        can't be looked up by id."""
        from ..operations import OPERATIONS

        kind = str(kind)
        entry = OPERATIONS.get("%s.query" % kind)
        if entry is not None:
            return entry.id_param
        if kind in LinkCheck.TXN_KINDS:
            return "txn_id"
        return "list_id" if kind in LinkCheck.LIST_KINDS else None

    @classmethod
    def start(cls, connection):
        # type: (Any) -> List[Any]
        """Queues a check for each kind with stale links, when the connection is connected; a
        kind whose check is still going keeps it. A kind with no id to query is settled as
        missing at once. Returns the requests."""
        if not (connection.connected() and connection.qube_id):
            return []
        store = connection._kit_store
        kinds = store.values(QUICKBOOKS_RECORD, "kind", connection_id=connection.id, stale_since__not=None)
        queued = []
        for kind in kinds:
            if LinkCheck.id_param(kind) is None:
                LinkCheck._settle_unqueryable(connection, kind)
                continue
            try:
                row = LinkCheck.for_kind(kind).queue(connection, connection)
            except APIError as error:
                if not 400 <= error.status < 500:
                    raise
                log.warning(
                    "QuBe Sync: connection %s: couldn't check its %s links (%s)", connection.id, kind, error.status
                )
                continue
            if row is not None:
                queued.append(row)
        return queued

    @classmethod
    def revive(cls, connection, kinds):
        # type: (Any, List[str]) -> None
        """From Connection.wait_for_link_check, for a held record's stale kinds: queues a kind's
        check again when its last one ended (or its queue got no answer) more than RETRY_AFTER
        ago, or it has none. Errors are logged: the caller still raises LinkBeingChecked."""
        if not (connection.connected() and connection.qube_id):
            return
        store = connection._kit_store
        for kind in kinds:
            if LinkCheck.id_param(kind) is None:
                LinkCheck._settle_unqueryable(connection, kind)
                continue
            check = LinkCheck.for_kind(kind)
            try:
                last = store.model(QUEUED_REQUEST).latest_for(connection, check.slug)
                if last is not None and not LinkCheck._dormant(store, last):
                    continue
                if last is not None and not last.ended():
                    last.updated_at = store.now()  # the back-off counts from this try
                    store.save(last, fields=["updated_at"])
                check.queue(connection, connection)
            except (APIError,) + tuple(_network_errors()) as error:
                log.warning(
                    "QuBe Sync: connection %s: couldn't queue its %s link check again (%s)",
                    connection.id,
                    kind,
                    type(error).__name__,
                )

    @staticmethod
    def _dormant(store, row):
        # type: (Any, Any) -> bool
        if row.ended():
            since = row.ended_at
        else:
            since = row.updated_at if not row.qube_id else None
        if since is None:
            return False
        return store.utc(since) < store.utc(store.now()) - datetime.timedelta(seconds=LinkCheck.RETRY_AFTER)

    @staticmethod
    def _settle_unqueryable(connection, kind):
        # type: (Any, str) -> None
        # Links of a kind no query can look up: kept as missing, and reported like a checked batch.
        store = connection._kit_store
        with store.atomic():
            rows = store.filter(
                QUICKBOOKS_RECORD, lock=True, connection_id=connection.id, kind=kind, stale_since__not=None
            )
            now = store.now()
            for link in rows:
                link.stale_since = None
                link.missing_since = now
                store.save(link, fields=["stale_since", "missing_since"])
        if rows:
            LinkCheck._report(connection, kind, {"relinked": [], "review": [], "missing": rows})

    @staticmethod
    def _report(connection, kind, result):
        # type: (Any, str, Dict[str, List[Any]]) -> None
        found = len(result["relinked"]) + len(result["review"])
        log.info(
            "QuBe Sync: connection %s: %s links checked: %d found (%d to review), %d missing",
            connection.id,
            kind,
            found,
            len(result["review"]),
            len(result["missing"]),
        )
        stale_left = connection._kit_store.count(QUICKBOOKS_RECORD, connection_id=connection.id, stale_since__not=None)
        settings().connection_events_class()(connection).links_checked(
            kind=kind,
            found=found,
            relinked=result["relinked"],
            review=result["review"],
            missing=result["missing"],
            stale_left=stale_left,
        )

    @classmethod
    def for_kind(cls, kind):
        # type: (Any) -> Any
        """The check for one kind, as its own class (Request keys a request by record and slug)."""
        kind = str(kind)
        if not re.match(r"\A[a-z0-9_]+\Z", kind):
            raise ValueError("QuBe Sync: no kind %r to check" % kind)
        found = LinkCheck._kinds.get(kind)
        if found is None:
            found = type(
                "LinkCheck(%s)" % kind,
                (LinkCheck,),
                {"kind": kind, "slug": LinkCheck.SLUG_PREFIX + kind, "operation": "%s.query" % kind},
            )
            LinkCheck._kinds[kind] = found
        return found

    @classmethod
    def for_slug(cls, slug):
        # type: (str) -> Any
        return cls.for_kind(str(slug)[len(cls.SLUG_PREFIX):])

    @classmethod
    def queue(cls, record, connection):
        # type: (Any, Any) -> Any
        """The kind's check on connection (record is the connection too), or None when it's not
        connected, has no stale links of the kind, or the kind has no id to query."""
        if not cls.kind:
            raise TypeError("QuBe Sync: queue a kind's check, LinkCheck.for_kind(kind).queue(connection, connection)")
        if not (connection.connected() and cls._kind_links_exist(connection)):
            return None
        if cls._id_key() is None:
            return None
        return super(LinkCheck, cls).queue(connection, connection)

    @classmethod
    def _kind_filters(cls, connection):
        # type: (Any) -> Dict[str, Any]
        return {"connection_id": connection.id, "kind": cls.kind, "stale_since__not": None}

    @classmethod
    def _kind_links_exist(cls, connection):
        # type: (Any) -> bool
        return connection._kit_store.exists(QUICKBOOKS_RECORD, **cls._kind_filters(connection))

    @classmethod
    def _id_key(cls):
        # type: () -> Optional[str]
        return LinkCheck.id_param(cls.kind)

    def __init__(self, record, queued_request):
        # type: (Any, Any) -> None
        super().__init__(record, queued_request)
        self._settled = None  # type: Optional[Dict[str, List[Any]]]
        self._next = False

    def params(self):
        # type: () -> Dict[str, Any]
        """The ids asked about: up to BATCH of the kind's stale links."""
        connection = self.connection
        rows = connection._kit_store.filter(
            QUICKBOOKS_RECORD, order=["id"], limit=self.BATCH, **self._kind_filters(connection)
        )
        return {self._id_key(): [row.qb_id for row in rows]}

    def answered(self, event):
        # type: (Any) -> None
        """The answer settles each id it asked about that's still stale."""
        self._settled = self._settle(event)

    def done(self):
        # type: () -> None
        """Every page is in (one: a query by id isn't paged): the app hears, and the next batch goes."""
        result = self._settled
        if result is None:
            # An answer from the old file: ask the new one.
            self._next = self._from_old_file()
            return
        self._next = True
        LinkCheck._report(self.connection, self.kind, result)

    def failed(self, event):
        # type: (Any) -> None
        """The links stay stale, unused: a held record queues the check again after RETRY_AFTER."""
        self.log_event(event)

    def handle(self, event):
        # type: (Any) -> None
        super().handle(event)
        if not self._next:
            return
        # Outside the row's lock. One that can't be queued now is queued again by revive.
        connection = self.connection
        try:
            type(self).queue(connection, connection)
        except (APIError,) + tuple(_network_errors()) as error:
            log.warning(
                "QuBe Sync: connection %s: couldn't queue its next %s link check (%s)",
                connection.id,
                self.kind,
                type(error).__name__,
            )

    # None when the answer isn't one it can trust (an error, rows it didn't ask for, an odd
    # shape, or an answer from a file the connection has switched from): nothing is settled.
    def _settle(self, event):
        # type: (Any) -> Optional[Dict[str, List[Any]]]
        connection = self.connection
        if self._from_old_file():
            log.warning(
                "QuBe Sync: connection %s: %s link check %s was queued before its company file changed; nothing settled",
                connection.id,
                self.kind,
                self.queued_request.id,
            )
            return None

        key = self._id_key()
        asked = [str(qb_id) for qb_id in ((self.queued_request.params or {}).get(key) or [])]
        found = self._found_rows(event, key, asked)
        if found is None:
            return None

        # A missing id makes QuickBooks warn 500, naming only the first one, but every id it has
        # still comes back: one not in the answer isn't in the file.
        store = connection._kit_store
        result = {"relinked": [], "review": [], "missing": []}  # type: Dict[str, List[Any]]
        now = store.now()
        for qb_id in asked:
            # Under its row lock, so a run linking it at the same moment isn't reverted.
            link = store.first(QUICKBOOKS_RECORD, lock=True, qb_id=qb_id, **self._kind_filters(connection))
            if link is None:
                continue  # settled already: a redelivery, or linked again by a run since
            record = found.get(qb_id)
            if record is not None:
                self._keep(store, link, record, result)
            else:
                link.stale_since = None
                link.missing_since = now
                store.save(link, fields=["stale_since", "missing_since"])
                result["missing"].append(link)
        return result

    def _from_old_file(self):
        # type: () -> bool
        connection = self.connection
        store = connection._kit_store
        changed_at = store.utc(connection.company_file_changed_at)
        return changed_at is not None and store.utc(self.queued_request.created_at) < changed_at

    def _found_rows(self, event, key, asked):
        # type: (Any, str, List[str]) -> Optional[Dict[str, Dict[str, Any]]]
        answer = event.response_json
        data = answer.get("data") if isinstance(answer, dict) and answer.get("status") == "success" else None
        if not (
            isinstance(data, list) and all(isinstance(row, dict) and str(row.get(key)) in asked for row in data)
        ):
            log.warning(
                "QuBe Sync: connection %s: %s link check answered unexpectedly; nothing settled, its links stay stale",
                self.connection.id,
                self.kind,
            )
            return None
        return {str(row.get(key)): row for row in data}

    # An id is stamped with its record's creation time, so finding it only says the files share
    # an origin. The same name (or no name kept) keeps it; another name may be a repurposed record.
    def _keep(self, store, link, record, result):
        # type: (Any, Any, Dict[str, Any], Dict[str, List[Any]]) -> None
        if self._id_key() == "txn_id":
            theirs = record.get("ref_number")
        else:
            theirs = record.get("full_name") or record.get("name")
        link.stale_since = None
        if record.get("edit_sequence"):
            link.edit_sequence = str(record["edit_sequence"])
        if link.name is None or _normal(link.name) == _normal(theirs):
            link.missing_since = None
            store.save(link, fields=["stale_since", "missing_since", "edit_sequence"])
            result["relinked"].append(link)
        else:
            link.review_since = store.now()
            link.review_name = "" if theirs is None else str(theirs)
            store.save(link, fields=["stale_since", "review_since", "review_name", "edit_sequence"])
            result["review"].append(
                {"link": link, "record": link.record, "old_name": link.name, "new_name": link.review_name}
            )


def _normal(name):
    # type: (Any) -> str
    return re.sub(" +", " ", ("" if name is None else str(name)).strip()).lower()
