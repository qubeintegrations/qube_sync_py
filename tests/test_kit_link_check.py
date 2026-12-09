"""A connection's links after a company file change (qubesync.kit.LinkCheck): stale and unused,
then checked against the new file once it's connected again. On Django's ORM and on SQLAlchemy,
as qube_rails' spec/qube_rails/link_check_spec.rb."""
import datetime
import json
import logging

import pytest

import qubesync.kit as kit
from kit_support import QUBE_ID, api_error, clock, kit_reset, timeout, vector_body  # noqa: F401
from kit_worlds import ConnectionEvents, CreateInvoice, FindCustomer, make_world
from qubesync.operations import OPERATIONS

RIVERBEND_ID = "80000024-1760999990"
NORTHWIND_ID = "80000025-1760999991"
INVOICE_ID = "1A-1760999990"
RIVERBEND_FOUND = {"list_id": RIVERBEND_ID, "full_name": "Riverbend Electric", "edit_sequence": "777"}


@pytest.fixture(params=["django", "sqlalchemy"])
def world(request, kit_reset):
    return make_world(request.param)


@pytest.fixture
def client():
    queued = []

    def queue(operation_id, connection_id, params=None, **kwargs):
        queued.append(operation_id)
        return {"id": "check-q-%d" % len(queued), "state": "queued"}

    fake = kit.settings().client
    fake.returns["queue"] = queue
    return fake


class Setup(object):
    """The Rails spec's before block: three links on the old file, then the switch."""

    def __init__(self, world, client):
        self.world = world
        self.client = client
        self.account = world.account()
        self.connection = world.connection(self.account, status="pending", qube_id=QUBE_ID)
        self.riverbend = world.customer(self.account, name="Riverbend Electric")
        self.northwind = world.customer(self.account, name="Northwind Builders")
        self.invoice = world.invoice(self.account, number="1001")
        self.event("connection.connected")  # revision 1; no stale links yet, so nothing queued
        self.connection.link(self.riverbend, qb_kind="customer", qb_id=RIVERBEND_ID, edit_sequence="100", name="Riverbend Electric")
        self.connection.link(self.northwind, qb_kind="customer", qb_id=NORTHWIND_ID, edit_sequence="200", name="Northwind Builders")
        self.connection.link(self.invoice, qb_kind="invoice", qb_id=INVOICE_ID, edit_sequence="300", name="1001")
        self.event("connection.company_file_changed")  # revision 5
        del ConnectionEvents.calls[:]

    def event(self, name, changes=None):
        kit.run("connection", str(self.connection.id), vector_body(name, changes))
        self.connection = self.world.reload(self.connection)
        return self.connection

    def checks(self, qb_kind):
        return self.world.all(self.world.QueuedRequest, operation="qubesync.check_links:%s" % qb_kind)

    def answer(self, row, data, warning=False, page_request_id=None):
        answer = {"status": "success", "data": data}
        if warning:
            answer["warning"] = {"code": 500, "message": "could not be found"}
        body = vector_body(
            "request: an answer",
            {
                "id": row.qube_id,
                "page_request_id": page_request_id or "pr-%s" % row.id,
                "page": 1,
                "iteration_state": "not_applicable",
                "state": "response_received",
                "response_json": answer,
            },
        )
        kit.run("request", str(row.id), body)

    def refuse(self, row):
        kit.run("request", str(row.id), vector_body("request: QuickBooks refused it", {"id": row.qube_id}))

    def link(self, qb_id):
        return self.world.all(self.world.QuickbooksRecord, qb_id=qb_id)[0]

    def stale(self, qb_kind=None):
        rows = [row for row in self.world.all(self.world.QuickbooksRecord, connection_id=self.connection.id) if row.stale()]
        return [row for row in rows if qb_kind is None or row.qb_kind == qb_kind]

    def missing(self, qb_kind=None):
        rows = [row for row in self.world.all(self.world.QuickbooksRecord, connection_id=self.connection.id) if row.missing()]
        return [row for row in rows if qb_kind is None or row.qb_kind == qb_kind]

    def back_date(self, row, seconds):
        moment = self.world.Run._kit_store.now() - datetime.timedelta(seconds=seconds)
        fields = {"updated_at": moment}
        if row.ended_at is not None:
            fields["ended_at"] = moment
        return self.world.update(row, **fields)


@pytest.fixture
def s(world, client):
    return Setup(world, client)


def queued_ops(client):
    return [call[1][0] for call in client.called("queue")]


class TestStart:
    def test_queues_nothing_while_its_set_up_again_then_a_check_per_kind_by_list_id_and_txn_id_on_connected(self, s, client):
        assert client.called("queue") == []
        assert s.connection.status == "pending"
        assert s.connection.company_file_revision == 5

        s.event("connection.connected", {"revision": 6})

        assert sorted(queued_ops(client)) == ["customer.query", "invoice.query"]
        (customers,) = s.checks("customer")
        assert (customers.record, customers.qube_id, customers.state) == (s.connection, "check-q-1", "queued")
        assert customers.params == {"list_id": [RIVERBEND_ID, NORTHWIND_ID]}
        assert s.checks("invoice")[0].params == {"txn_id": [INVOICE_ID]}
        assert customers.webhook_url.endswith("/requests/%s" % customers.id)

    def test_queues_nothing_with_nothing_stale_and_nothing_again_while_a_check_is_going(self, s, world, client):
        other = world.connection(s.account, qube_id="conn-q-2")
        kit.run("connection", str(other.id), vector_body("connection.connected", {"connection": {"id": "conn-q-2"}, "revision": 9}))
        assert client.called("queue") == []

        s.event("connection.connected", {"revision": 6})
        s.event("connection.connected", {"revision": 6})  # retried
        s.event("connection.resumed", {"revision": 7})

        assert queued_ops(client).count("customer.query") == 1
        assert len(s.checks("customer")) == 1

    def test_runs_the_apps_hook_and_forgets_the_files_sync_marks(self, world, client):
        account = world.account()
        connection = world.connection(account, qube_id=QUBE_ID)
        from qubesync.kit._models import advance_sync_mark

        advance_sync_mark(connection, "pull_changes", world.Run._kit_store.now())
        assert connection.last_synced_at("pull_changes") is not None
        kit.run("connection", str(connection.id), vector_body("connection.company_file_changed"))

        connection = world.reload(connection)
        assert ConnectionEvents.calls == [("company_file_changed", connection.id, "pending")]
        assert connection.last_synced_at("pull_changes") is None
        assert (connection.status, connection.revision, connection.company_file_revision) == ("pending", 5, 5)
        assert connection.company_file_changed_at is not None

    def test_a_late_change_still_forgets_the_file_and_runs_the_hook_keeping_status_and_revision(self, s, world):
        s.event("connection.connected", {"revision": 6})
        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND, {"list_id": NORTHWIND_ID, "full_name": "Northwind Builders"}])
        s.answer(s.checks("invoice")[0], [{"txn_id": INVOICE_ID, "ref_number": "1001"}])
        assert s.stale() == []
        s.event("connection.resumed", {"revision": 7})
        del ConnectionEvents.calls[:]
        queued = len(s.client.called("queue"))

        s.event("connection.company_file_changed", {"revision": 6, "delivery_id": "late"})  # came late

        assert (s.connection.status, s.connection.revision, s.connection.company_file_revision) == ("connected", 7, 6)
        assert len(s.stale()) == 3
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") is None
        assert [call[0] for call in ConnectionEvents.calls] == ["company_file_changed"]
        assert len(s.client.called("queue")) == queued + 2  # connected already: checked at once

        s.connection.link(s.invoice, qb_kind="invoice", qb_id="9Z-1761000500")  # learned on the new file
        s.event("connection.company_file_changed", {"revision": 6, "delivery_id": "redelivered"})
        s.event("connection.company_file_changed", {"revision": 4, "delivery_id": "older"})
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") == "9Z-1761000500"
        assert (s.connection.status, s.connection.revision, s.connection.company_file_revision) == ("connected", 7, 6)
        assert len(ConnectionEvents.calls) == 1


class TestAnAnswer:
    @pytest.fixture(autouse=True)
    def connected(self, s):
        s.event("connection.connected", {"revision": 6})
        del ConnectionEvents.calls[:]

    def test_keeps_an_id_found_with_the_same_name_ignoring_case_and_spacing_with_its_new_edit_sequence(self, s):
        s.answer(s.checks("customer")[0], [
            dict(RIVERBEND_FOUND, full_name=" riverbend  ELECTRIC"),
            {"list_id": NORTHWIND_ID, "full_name": "Northwind Builders", "edit_sequence": "888"},
        ])

        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        found = s.connection.quickbooks_record(NORTHWIND_ID, qb_kind="customer")
        assert (found.edit_sequence, found.name) == ("888", "Northwind Builders")
        assert ConnectionEvents.calls == [("links_checked", "customer", 2, [RIVERBEND_ID, NORTHWIND_ID], [], [], 1)]

    def test_holds_an_id_found_under_another_name_for_review(self, s, world):
        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND, {"list_id": NORTHWIND_ID, "full_name": "Northwind Ltd", "edit_sequence": "888"}])

        link = s.link(NORTHWIND_ID)
        assert (link.review_name, link.name) == ("Northwind Ltd", "Northwind Builders")
        assert link.under_review()
        assert s.connection.qb_id_for(s.northwind, qb_kind="customer") is None
        assert s.connection.find_linked(NORTHWIND_ID, qb_kind="customer") is None
        assert [c.id for c in _all(world, s.connection.in_quickbooks(world.Customer))] == [s.riverbend.id]
        assert ConnectionEvents.calls == [
            ("links_checked", "customer", 2, [RIVERBEND_ID], [(s.northwind.id, "Northwind Builders", "Northwind Ltd")], [], 1)
        ]
        with pytest.raises(kit.LinkNeedsReview, match="confirm_link or reject_link"):
            FindCustomer.queue(s.northwind, s.connection)

    def test_confirms_a_link_under_review_or_rejects_it(self, s):
        s.answer(s.checks("customer")[0], [
            dict(RIVERBEND_FOUND, full_name="Riverbend Electric Co"),
            {"list_id": NORTHWIND_ID, "full_name": "Northwind Ltd", "edit_sequence": "888"},
        ])
        riverbend_link, northwind_link = sorted(_all(s.world, s.connection.review_links()), key=lambda r: r.qb_id)

        s.connection.confirm_link(riverbend_link)
        found = s.connection.quickbooks_record(RIVERBEND_ID, qb_kind="customer")
        assert (found.name, found.edit_sequence, found.review_name) == ("Riverbend Electric Co", "777", None)
        assert s.connection.link_under_review(s.riverbend) is False

        s.connection.reject_link(northwind_link.id)
        assert s.world.reload(northwind_link).missing()
        assert s.connection.qb_id_for(s.northwind, qb_kind="customer") is None
        assert s.connection.link_under_review(s.northwind) is False

        with pytest.raises(ValueError, match="isn't under review"):
            s.connection.confirm_link(northwind_link)

    def test_keeps_an_id_found_when_kept_without_a_name_and_checks_a_review_link_again_on_the_next_switch(self, s):
        s.world.update(s.link(RIVERBEND_ID), name=None)
        s.answer(s.checks("customer")[0], [dict(RIVERBEND_FOUND, full_name="Anything"), {"list_id": NORTHWIND_ID, "full_name": "Northwind Ltd"}])
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert s.link(NORTHWIND_ID).under_review()

        s.event("connection.company_file_changed", {"revision": 7})
        link = s.link(NORTHWIND_ID)
        assert (link.review_since, link.review_name) == (None, None)
        assert link.stale()

    def test_keeps_a_transaction_quickbooks_doesnt_have_as_missing_and_checks_it_again_on_the_next_switch(self, s, world):
        s.answer(s.checks("invoice")[0], [], warning=True)

        link = s.link(INVOICE_ID)
        assert link.missing() and not link.stale()
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") is None
        assert _all(world, s.connection.in_quickbooks(world.Invoice)) == []
        assert s.connection.checking_link(s.invoice) is False
        assert ConnectionEvents.calls == [("links_checked", "invoice", 0, [], [], [s.invoice.id], 2)]

        s.event("connection.company_file_changed", {"revision": 7})
        link = s.link(INVOICE_ID)
        assert link.missing_since is None and link.stale()

    def test_gives_a_customer_who_switches_back_to_the_old_file_their_links_back(self, s):
        s.answer(s.checks("customer")[0], [], warning=True)
        assert len(s.missing("customer")) == 2

        s.event("connection.company_file_changed", {"revision": 7})
        s.event("connection.connected", {"revision": 8})
        s.answer(s.checks("customer")[-1], [RIVERBEND_FOUND, {"list_id": NORTHWIND_ID, "full_name": "Northwind Builders"}])

        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert s.connection.qb_id_for(s.northwind, qb_kind="customer") == NORTHWIND_ID
        assert s.missing("customer") == []

    # QuickBooks, 2026-11-27: a 500 warning names only the first missing id, and every id it has
    # still comes back.
    def test_keeps_the_ids_a_500_answer_returns_and_calls_the_rest_missing_in_one_request(self, s):
        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND], warning=True)

        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert s.link(NORTHWIND_ID).missing()
        assert len(s.checks("customer")) == 1  # nothing stale left of the kind

    def test_calls_every_id_missing_when_a_500_answer_returns_none_of_them(self, s):
        s.answer(s.checks("customer")[0], [], warning=True)

        assert s.stale("customer") == []
        assert sorted(row.qb_id for row in s.missing("customer")) == [RIVERBEND_ID, NORTHWIND_ID]

    def test_settles_nothing_from_an_answer_with_a_row_it_didnt_ask_for_or_an_odd_shape(self, s, caplog):
        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.answer(s.checks("customer")[0], [RIVERBEND_FOUND, {"list_id": "8000FFFF-1", "full_name": "Who"}])
            s.answer(s.checks("customer")[0], {"list_id": RIVERBEND_ID}, page_request_id="pr-odd")

        assert len(s.stale("customer")) == 2
        assert s.missing() == []
        assert ConnectionEvents.calls == []
        assert len(s.checks("customer")) == 1
        assert "customer link check answered unexpectedly; nothing settled" in caplog.text

    def test_never_reverts_a_link_a_run_wrote_while_the_answer_was_settled(self, s, world, monkeypatch):
        if world.name != "django":
            pytest.skip("SQLAlchemy's session writes only the columns it changed")
        keep = kit.LinkCheck._keep
        acme = world.customer(s.account, name="Acme")

        def racing(self, store, link, record, result):
            # A run links another of the app's records to this id at the same moment.
            if link.qb_id == RIVERBEND_ID:
                world.QuickbooksRecord._base_manager.filter(pk=link.pk).update(record_id=str(acme.id), name="Raced")
            keep(self, store, link, record, result)

        monkeypatch.setattr(kit.LinkCheck, "_keep", racing)
        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND, {"list_id": NORTHWIND_ID, "full_name": "Northwind Builders"}])

        row = s.link(RIVERBEND_ID)
        assert (row.record_id, row.name) == (str(acme.id), "Raced")

    def test_is_safe_to_deliver_twice_and_leaves_a_link_a_run_linked_since_alone(self, s):
        row = s.checks("customer")[0]
        s.connection.link(s.northwind, qb_kind="customer", qb_id="80000099-1761000500", name="Northwind Builders")
        s.answer(row, [RIVERBEND_FOUND])
        s.answer(row, [RIVERBEND_FOUND])

        assert s.connection.qb_id_for(s.northwind, qb_kind="customer") == "80000099-1761000500"
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert len(ConnectionEvents.calls) == 1

    def test_queues_the_next_batch_when_a_kind_has_more_than_one(self, s, world, monkeypatch):
        monkeypatch.setattr(kit.LinkCheck, "BATCH", 1)
        for row in s.checks("customer") + s.checks("invoice"):
            world.destroy(row)
        s.connection.check_stale_links()
        assert s.checks("customer")[0].params == {"list_id": [RIVERBEND_ID]}

        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND])

        assert s.checks("customer")[-1].params == {"list_id": [NORTHWIND_ID]}

    def test_settles_nothing_from_an_answer_to_a_check_queued_before_the_file_changed_again(self, s, world, caplog):
        row = world.update(s.checks("customer")[0], created_at=world.Run._kit_store.now() - datetime.timedelta(seconds=5))
        s.event("connection.company_file_changed", {"revision": 7})
        s.event("connection.connected", {"revision": 8})
        # The old one is ended, not reused, and the new file is asked at once.
        assert len(s.checks("customer")) == 2
        row = world.reload(row)
        assert (row.state, row.error) == ("failed", {"error_type": "company_file_changed"})
        assert s.client.called("get_request") == []  # ended at once, without asking QuBe Sync

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.answer(row, [RIVERBEND_FOUND])
        assert len(s.stale("customer")) == 2
        assert "links_checked" not in [call[0] for call in ConnectionEvents.calls]
        assert "was queued before its company file changed; nothing settled" in caplog.text

        assert len(s.checks("customer")) == 2
        s.answer(s.checks("customer")[-1], [RIVERBEND_FOUND])
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID

    def test_queues_a_failed_check_again_when_a_held_record_is_sent_once_retry_after_has_passed(self, s, world):
        s.connection = world.update(s.connection, connection_type="realtime")
        row = s.checks("invoice")[0]
        s.refuse(row)

        with pytest.raises(kit.LinkBeingChecked):
            CreateInvoice.start(s.invoice, s.connection)
        assert len(s.checks("invoice")) == 1  # too soon

        s.back_date(world.reload(row), kit.LinkCheck.RETRY_AFTER + 1)
        for _ in range(2):
            with pytest.raises(kit.LinkBeingChecked):
                CreateInvoice.start(s.invoice, s.connection)
        assert len(s.checks("invoice")) == 2  # the second found it going
        last = s.checks("invoice")[-1]
        assert (last.state, last.params) == ("queued", {"txn_id": [INVOICE_ID]})

    def test_still_holds_the_record_when_the_check_cant_be_queued_again_and_sends_that_queue_again_later(self, s, world, client, caplog):
        row = s.checks("invoice")[0]
        s.refuse(row)
        s.back_date(world.reload(row), kit.LinkCheck.RETRY_AFTER + 1)
        answer = client.returns.pop("queue")
        client.raises["queue"] = timeout()

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            with pytest.raises(kit.LinkBeingChecked):
                s.connection.wait_for_link_check(s.invoice, "it")
        assert "couldn't queue its invoice link check again" in caplog.text
        last = s.checks("invoice")[-1]
        assert (last.qube_id, last.state) == (None, "queued")
        tries = len(client.called("queue"))

        with pytest.raises(kit.LinkBeingChecked):  # too soon after that try
            s.connection.wait_for_link_check(s.invoice, "it")
        assert len(client.called("queue")) == tries

        del client.raises["queue"]
        client.returns["queue"] = answer
        s.back_date(last, kit.LinkCheck.RETRY_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):  # that queue, sent again
            s.connection.wait_for_link_check(s.invoice, "it")
        assert len(s.checks("invoice")) == 2
        assert s.checks("invoice")[-1].qube_id is not None

    def test_counts_the_back_off_from_a_queue_that_got_no_answer(self, s, world, client):
        s.refuse(s.checks("invoice")[0])
        answer = client.returns.pop("queue")
        client.raises["queue"] = timeout()
        s.back_date(world.reload(s.checks("invoice")[0]), kit.LinkCheck.RETRY_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")  # a new row, unconfirmed
        unsent = s.back_date(s.checks("invoice")[-1], kit.LinkCheck.RETRY_AFTER + 1)
        before = s.world.Run._kit_store.utc(unsent.updated_at)
        tries = len(client.called("queue"))

        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")  # sent again, still no answer
        assert len(client.called("queue")) == tries + 1
        assert s.world.Run._kit_store.utc(world.reload(unsent).updated_at) > before
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")  # that try just now: the back-off counts from it
        assert len(client.called("queue")) == tries + 1
        client.returns["queue"] = answer
        del client.raises["queue"]

    def test_keeps_the_answer_when_the_next_batch_cant_be_queued_and_a_held_record_queues_it_later(self, s, world, client, monkeypatch, caplog):
        monkeypatch.setattr(kit.LinkCheck, "BATCH", 1)
        for row in s.checks("customer") + s.checks("invoice"):
            world.destroy(row)
        s.connection.check_stale_links()
        answer = client.returns.pop("queue")
        client.raises["queue"] = timeout()

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.answer(s.checks("customer")[0], [RIVERBEND_FOUND])
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert "couldn't queue its next customer link check" in caplog.text

        del client.raises["queue"]
        client.returns["queue"] = answer
        s.back_date(s.checks("customer")[-1], kit.LinkCheck.RETRY_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.northwind, "it")
        last = s.checks("customer")[-1]
        assert last.qube_id is not None
        assert last.params == {"list_id": [NORTHWIND_ID]}

    def test_leaves_the_links_stale_unused_when_the_check_fails(self, s):
        s.refuse(s.checks("invoice")[0])

        assert len(s.stale("invoice")) == 1
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") is None

    def test_holds_a_start_or_a_request_for_a_record_whose_link_waits_and_lets_one_with_no_link_go(self, s, world):
        s.connection = world.update(s.connection, connection_type="realtime")
        with pytest.raises(kit.LinkBeingChecked, match="%s's link" % s.invoice.id):
            CreateInvoice.start(s.invoice, s.connection)
        with pytest.raises(kit.NotReady):
            FindCustomer.queue(s.riverbend, s.connection)
        assert world.count(world.Run) == 0

        s.answer(s.checks("invoice")[0], [], warning=True)  # settled: missing
        assert CreateInvoice.start(s.invoice, s.connection).state == "running"

        other = world.invoice(s.account, number="1002")
        assert s.connection.checking_link(other) is False


def test_keeps_a_kind_it_cant_look_up_by_id_as_missing_when_the_check_starts_and_never_queries_it(s, world, client):
    acme = world.customer(s.account, name="Acme")
    s.connection.link(s.account, qb_kind="company", qb_id="C1")
    s.connection.link(acme, qb_kind="payment", qb_id="P1")  # a kind the app named itself
    world.Run._kit_store.update_all("quickbooks_record", {"stale_since": world.Run._kit_store.now()}, connection_id=s.connection.id)
    s.connection = world.update(s.connection, status="connected")

    assert kit.LinkCheck.id_param("company") is None
    assert kit.LinkCheck.id_param("made_up") is None
    s.connection.check_stale_links()

    assert s.checks("company") == [] and s.checks("payment") == []
    assert s.stale("company") == [] and s.stale("payment") == []
    assert len(s.missing("company") + s.missing("payment")) == 2
    assert s.connection.checking_link(acme) is False
    assert ConnectionEvents.calls == [
        ("links_checked", "company", 0, [], [], [s.account.id], 4),
        ("links_checked", "payment", 0, [], [], [acme.id], 3),
    ]
    assert len(s.checks("customer")) == 1


def test_takes_which_id_each_kinds_query_uses_from_the_operations_and_its_own_lists_agree():
    def kinds(param):
        return sorted(op[: -len(".query")] for op, entry in OPERATIONS.items() if op.endswith(".query") and entry.id_param == param)

    assert sorted(kit.LinkCheck.TXN_KINDS) == kinds("txn_id")
    assert sorted(kit.LinkCheck.LIST_KINDS) == kinds("list_id")
    assert kit.LinkCheck.id_param("invoice") == "txn_id"
    assert kit.LinkCheck.id_param("item_service") == "list_id"


def test_never_sends_a_stale_links_id_and_a_run_linking_it_on_the_new_file_makes_it_current(s, world):
    run = world.run(s.invoice, s.connection)
    operation = CreateInvoice(s.invoice, run)

    assert operation.quickbooks_ref(s.riverbend, qb_kind="customer", name="Riverbend Electric") == {"full_name": "Riverbend Electric"}

    s.connection.link(s.riverbend, qb_kind="customer", qb_id=RIVERBEND_ID, name="Riverbend Electric")
    assert operation.quickbooks_ref(s.riverbend, qb_kind="customer") == {"list_id": RIVERBEND_ID}
    assert len(s.stale("customer")) == 1


def test_a_stale_link_and_a_run_from_the_old_file_read_as_not_sent(s, world):
    old = world.run(s.invoice, s.connection, state="completed", outcome="added")
    world.update(old, created_at=world.Run._kit_store.now() - datetime.timedelta(seconds=60))

    status = s.connection.sync_status(s.invoice, "create_invoice")
    assert (status.status, status.link, status.run) == ("not_sent", None, None)


def test_leaves_the_accounts_other_connections_alone(world, client):
    account = world.account()
    connection = world.connection(account, qube_id=QUBE_ID)
    other = world.connection(account, qube_id="conn-q-2")
    invoice = world.invoice(account)
    connection.link(invoice, qb_kind="invoice", qb_id="1A-1760999990", name="1001")
    other.link(invoice, qb_kind="invoice", qb_id="2B-1760999990")
    from qubesync.kit._models import advance_sync_mark

    advance_sync_mark(other, "sync_customer", world.Run._kit_store.now())
    kit.run("connection", str(connection.id), vector_body("connection.company_file_changed"))

    other = world.reload(other)
    assert other.qb_id_for(invoice, qb_kind="invoice") == "2B-1760999990"
    assert _all(world, other.stale_links()) == []
    assert other.last_synced_at("sync_customer") is not None
    assert other.status == "connected"


def test_leaves_another_connections_links_alone_through_a_check(world, client):
    s = Setup(world, client)
    other = world.connection(s.account, qube_id="conn-q-2")
    other.link(s.riverbend, qb_kind="customer", qb_id=RIVERBEND_ID, name="Riverbend Electric")
    s.event("connection.connected", {"revision": 6})
    s.answer(s.checks("invoice")[0], [], warning=True)

    assert other.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
    assert _all(world, other.stale_links()) == []
    assert _all(world, other.missing_links()) == []


def _all(world, query):
    if world.name == "sqlalchemy":
        world.Session().commit()
        if hasattr(query, "all"):
            return query.all()
        return list(world.Session().scalars(query))
    return list(query)


class TestBoundedChecks:
    """qube_rails 0.3.1's link_check_spec additions: checks that fail, never answer, or are refused."""

    @pytest.fixture(autouse=True)
    def connected(self, s):
        s.event("connection.connected", {"revision": 6})
        del ConnectionEvents.calls[:]

    def checks_called(self, s, qb_kind):
        return [c for c in ConnectionEvents.calls if c[0] == "links_checked" and c[1] == qb_kind]

    def test_ends_an_old_files_check_at_once_on_the_next_switch_though_its_webhook_was_lost(self, s, world, clock):
        row = s.checks("customer")[0]
        clock.travel(1)
        s.event("connection.company_file_changed", {"revision": 7})
        s.event("connection.connected", {"revision": 8})

        assert world.reload(row).state == "failed"
        assert len(s.checks("customer")) == 2
        assert s.checks("customer")[-1].state == "queued"

    def test_locks_each_link_it_settles(self, s, world, monkeypatch):
        store = world.Run._kit_store
        locked = []
        first = type(store).first

        def spy(self, model_name, order=None, lock=False, **filters):
            if lock and model_name == "quickbooks_record":
                locked.append(filters.get("qb_id"))
            return first(self, model_name, order=order, lock=lock, **filters)

        monkeypatch.setattr(type(store), "first", spy)
        s.answer(s.checks("customer")[0], [RIVERBEND_FOUND])

        assert RIVERBEND_ID in locked

    def test_keeps_a_kinds_links_as_missing_once_max_attempts_checks_since_the_change_have_failed(self, s, caplog):
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS - 1):
            s.refuse(s.checks("invoice")[-1])
            assert len(s.stale("invoice")) == 1
            s.connection.check_stale_links()  # the next event, or a held record, asks again
        assert len(s.checks("invoice")) == kit.LinkCheck.MAX_ATTEMPTS
        assert self.checks_called(s, "invoice") == []

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.refuse(s.checks("invoice")[-1])

        assert s.stale("invoice") == []
        assert [r.qb_id for r in s.missing("invoice")] == [INVOICE_ID]
        assert self.checks_called(s, "invoice") != []
        assert "gave up on its invoice link check after %d" % kit.LinkCheck.MAX_ATTEMPTS in caplog.text
        s.connection.check_stale_links()
        assert len(s.checks("invoice")) == kit.LinkCheck.MAX_ATTEMPTS

    def test_counts_an_answer_it_cant_trust_as_a_failed_check(self, s):
        s.answer(s.checks("customer")[0], {"list_id": RIVERBEND_ID})

        row = s.checks("customer")[0]
        assert row.state == "failed" and row.ended_at is not None

    def test_counts_only_checks_since_the_last_company_file_change(self, s, clock):
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS - 1):
            s.refuse(s.checks("invoice")[-1])
            s.connection.check_stale_links()
        clock.travel(1)
        s.event("connection.company_file_changed", {"revision": 7})
        s.event("connection.connected", {"revision": 8})
        s.refuse(s.checks("invoice")[-1])

        assert len(s.stale("invoice")) == 1

    def test_queues_again_a_check_that_got_no_answer_for_no_answer_after_when_a_held_record_is_sent(self, s, world, clock):
        row = s.checks("invoice")[0]

        clock.travel(kit.LinkCheck.RETRY_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")
        assert len(s.checks("invoice")) == 1  # it may still be waiting for the Web Connector

        clock.travel(kit.LinkCheck.NO_ANSWER_AFTER)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")
        row = world.reload(row)
        assert (row.state, row.error) == ("failed", {"error_type": "no_answer"})
        assert len(s.checks("invoice")) == 2
        assert s.checks("invoice")[-1].state == "queued" and s.checks("invoice")[-1].qube_id is not None

    def test_counts_failures_since_the_kinds_last_check_that_answered(self, s, world, monkeypatch, caplog):
        monkeypatch.setattr(kit.LinkCheck, "BATCH", 1)
        for row in s.checks("customer") + s.checks("invoice"):
            world.destroy(row)
        s.connection.check_stale_links()
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS - 1):
            s.refuse(s.checks("customer")[-1])
            s.connection.check_stale_links()
        s.answer(s.checks("customer")[-1], [RIVERBEND_FOUND])  # batch 1 answers; batch 2 goes

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.refuse(s.checks("customer")[-1])

        assert len([r for r in s.stale("customer") if r.qb_id == NORTHWIND_ID]) == 1
        assert "gave up" not in caplog.text

    def test_never_counts_a_refused_queue_as_a_failed_check_but_gives_up_after_max_attempts_refusals(self, s, caplog):
        s.client.raises["queue"] = api_error(422, "no")
        s.refuse(s.checks("invoice")[0])  # one failed check
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS - 1):
            s.connection.check_stale_links()
        assert s.checks("invoice")[-1].error == {"error_type": "refused", "status": 422}
        assert len(s.stale("invoice")) == 1  # 1 failure, 2 refusals

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            s.connection.check_stale_links()

        assert len(s.missing("invoice")) == 1
        assert "gave up on its invoice link check after %d refused queues" % kit.LinkCheck.MAX_ATTEMPTS in caplog.text

    def test_reports_a_late_answer_to_a_check_failed_for_no_answer_and_settles_it(self, s, world, clock):
        row = s.checks("customer")[0]
        clock.travel(kit.LinkCheck.NO_ANSWER_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.riverbend, "it")
        assert world.reload(row).state == "failed"

        s.answer(world.reload(row), [RIVERBEND_FOUND, {"list_id": NORTHWIND_ID, "full_name": "Northwind Builders"}])

        assert s.stale("customer") == []
        assert len(self.checks_called(s, "customer")) == 1

    def give_up_by_no_answer(self, s, record, clock):
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS):
            clock.travel(kit.LinkCheck.NO_ANSWER_AFTER + 1)
            try:
                s.connection.wait_for_link_check(record, "it")
            except kit.LinkBeingChecked:
                pass

    def test_finds_links_it_gave_up_on_when_a_later_answer_from_the_new_file_has_them(self, s, world, clock):
        first = s.checks("customer")[0]
        self.give_up_by_no_answer(s, s.riverbend, clock)
        assert len(s.missing("customer")) == 2

        s.answer(world.reload(first), [RIVERBEND_FOUND])  # a late answer to the first try

        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert [r.qb_id for r in s.missing("customer")] == [NORTHWIND_ID]

    def test_gives_up_on_a_kind_once_max_attempts_checks_in_a_row_got_no_answer(self, s, clock):
        for _ in range(kit.LinkCheck.MAX_ATTEMPTS - 1):
            clock.travel(kit.LinkCheck.NO_ANSWER_AFTER + 1)
            with pytest.raises(kit.LinkBeingChecked):
                s.connection.wait_for_link_check(s.invoice, "it")
        # The last no-answer is the third failed try: its links are kept as missing, and the record goes.
        clock.travel(kit.LinkCheck.NO_ANSWER_AFTER + 1)
        s.connection.wait_for_link_check(s.invoice, "it")

        assert {r.state for r in s.checks("invoice")} == {"failed"}
        assert len(s.missing("invoice")) == 1

    def test_holds_a_link_given_up_on_and_found_under_another_name_for_review(self, s, world, clock):
        first = s.checks("customer")[0]
        self.give_up_by_no_answer(s, s.riverbend, clock)

        s.answer(world.reload(first), [dict(RIVERBEND_FOUND, full_name="Riverbend Plumbing")])
        link = [r for r in _all(world, s.connection.review_links()) if r.qb_id == RIVERBEND_ID][0]
        assert (link.missing_since, link.review_name) == (None, "Riverbend Plumbing")

        s.connection.confirm_link(link)
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID

    @pytest.mark.parametrize("status", [401, 403, 408, 429])
    def test_doesnt_give_up_on_queues_refused_for_a_passing_reason(self, s, status, caplog):
        s.client.raises["queue"] = api_error(status, "later")
        s.refuse(s.checks("invoice")[0])
        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            for _ in range(kit.LinkCheck.MAX_ATTEMPTS + 1):
                s.connection.check_stale_links()

        assert len([r for r in s.checks("invoice") if r.state == "failed"]) == kit.LinkCheck.MAX_ATTEMPTS + 1
        assert len(s.stale("invoice")) == 1
        assert "gave up" not in caplog.text

    def test_reports_again_and_queues_the_next_batch_when_the_job_retries_an_answer_whose_links_checked_raised(self, s, world, monkeypatch):
        monkeypatch.setattr(kit.LinkCheck, "BATCH", 1)
        for row in s.checks("customer") + s.checks("invoice"):
            world.destroy(row)
        s.connection.check_stale_links()
        row = s.checks("customer")[0]
        calls = []

        def links_checked(self, **kwargs):
            calls.append(kwargs["qb_kind"])
            if len(calls) == 1:
                raise RuntimeError("mailer down")

        monkeypatch.setattr(ConnectionEvents, "links_checked", links_checked)
        with pytest.raises(RuntimeError, match="mailer down"):
            s.answer(row, [RIVERBEND_FOUND])
        assert len(s.stale("customer")) == 2  # rolled back
        s.answer(world.reload(row), [RIVERBEND_FOUND])  # the job's retry

        assert len(calls) == 2
        assert s.connection.qb_id_for(s.riverbend, qb_kind="customer") == RIVERBEND_ID
        assert len(s.checks("customer")) == 2

    def test_doesnt_count_time_the_connection_was_stalled_as_no_answer(self, s, world, clock):
        row = s.checks("invoice")[0]
        clock.travel(2 * kit.LinkCheck.NO_ANSWER_AFTER)
        s.event("connection.stalled", {"revision": 7})
        s.event("connection.resumed", {"revision": 8})
        clock.travel(kit.LinkCheck.RETRY_AFTER + 1)
        with pytest.raises(kit.LinkBeingChecked):
            s.connection.wait_for_link_check(s.invoice, "it")

        assert world.reload(row).state == "queued"
        assert len(s.checks("invoice")) == 1


def test_revives_nothing_while_the_connection_isnt_connected(world, client, clock):
    s = Setup(world, client)
    s.event("connection.connected", {"revision": 6})
    s.event("connection.stalled", {"revision": 7})
    queued = len(client.called("queue"))
    clock.travel(kit.LinkCheck.NO_ANSWER_AFTER * 2)

    with pytest.raises(kit.LinkBeingChecked):
        s.connection.wait_for_link_check(s.invoice, "it")

    assert len(client.called("queue")) == queued
    assert {r.state for r in s.checks("invoice")} == {"queued"}
