"""Work from before a connection switched company file (company_file_changed_at) is the old
file's: its late events keep their links stale and no sync mark, and before the record is sent
again it's settled with QuBe Sync (cancelled there, ended here once QuBe Sync says so), never
ended on our say-so. On Django's ORM and on SQLAlchemy, as qube_rails 0.3.1's
spec/qube_rails/old_company_file_work_spec.rb."""
import json
import logging

import pytest

import qubesync.kit as kit
from kit_support import QUBE_ID, api_error, clock, kit_reset, run_body, timeout, vector_body  # noqa: F401
from kit_worlds import CreateInvoice, FindCustomer, make_world
from qubesync import webhooks
from qubesync.kit import _old_file_work as old_file_work

REALTIME = {"connection": {"id": QUBE_ID, "type": "realtime"}}
CANCEL_URL = "https://qube.example/api/v2/connections/%s/workflow-runs/run-q-old/cancel" % QUBE_ID


@pytest.fixture(params=["django", "sqlalchemy"])
def world(request, kit_reset):
    return make_world(request.param)


@pytest.fixture
def client():
    return kit.settings().client


class Setup(object):
    def __init__(self, world, client, clock):
        self.world, self.client, self.clock = world, client, clock
        self.account = world.account()
        self.connection = world.connection(self.account)
        self.invoice = world.invoice(self.account)
        self.customer = world.customer(self.account, name="Riverbend Electric")

    def event(self, name, changes=None):
        body = dict(json.loads(vector_body(name)), **REALTIME)
        body.update(changes or {})
        kit.run("connection", str(self.connection.id), json.dumps(body))
        self.connection = self.world.reload(self.connection)
        return self.connection

    def switch_file(self):
        self.clock.travel(1)
        self.event("connection.company_file_changed", {"revision": 5})
        self.event("connection.connected", {"revision": 6})

    def run(self, record=None, **fields):
        return self.world.run(record or self.invoice, self.connection, **fields)

    def completed(self, run, **changes):
        body = {"revision": 4, "workflow": "add_transaction", "output": {"record": {"txn_id": "T-OLD", "ref_number": "1001"}}}
        body.update(changes)
        return run_body("workflow_run.completed", run, body)

    def deliver(self, run, body):
        kit.run("run", str(run.id), body)
        return self.world.reload(run)

    def answer(self, row, data):
        body = vector_body("request: an answer", {
            "id": row.qube_id, "page_request_id": "pr-%s" % row.id, "page": 1, "iteration_state": "not_applicable",
            "state": "response_received", "response_json": {"status": "success", "data": data},
        })
        kit.run("request", str(row.id), body)

    def links(self, **filters):
        return self.world.all(self.world.QuickbooksRecord, connection_id=self.connection.id, **filters)

    def stale(self, qb_id):
        return [row for row in self.links(qb_id=qb_id) if row.stale()]

    def queued(self, operation):
        return [call for call in self.client.called("queue") if call[1][0] == operation]

    def started(self):
        return self.client.called("start_run")


@pytest.fixture
def s(world, client, clock):
    client.returns["queue"] = lambda operation_id, *a, **k: {"id": "check-q-%d" % len(client.called("queue")), "state": "queued"}
    return Setup(world, client, clock)


def run_answer(state, id="run-q-old", reference=None):
    return {"id": id, "state": state, "reference": reference, "links": {"cancel": CANCEL_URL} if state == "running" else {}}


class TestALateRunEvent:
    def test_keeps_the_runs_ending_and_its_link_stale_checks_it_and_keeps_no_sync_mark(self, s, world, caplog):
        run = s.run()
        s.switch_file()

        with caplog.at_level(logging.WARNING, logger="qubesync.kit"):
            run = s.deliver(run, s.completed(run))

        assert (run.state, run.revision) == ("completed", 4)
        assert world.reload(s.invoice).status == "sent"  # the handler still ran
        assert world.count(world.SyncMark, connection_id=s.connection.id) == 0
        assert len(s.stale("T-OLD")) == 1
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") is None
        assert len(s.queued("invoice.query")) == 1
        assert "was started before its connection's company file changed" in caplog.text

    def test_counts_the_run_once_its_link_checks_out_on_the_open_file(self, s, world):
        run = s.run()
        s.switch_file()
        s.deliver(run, s.completed(run))
        check = [r for r in world.all(world.QueuedRequest) if r.operation == "qubesync.check_links:invoice"][0]

        s.answer(check, [{"txn_id": "T-OLD", "ref_number": "1001", "edit_sequence": "9"}])

        status = s.connection.sync_status(s.invoice, "create_invoice")
        assert (status.status, status.qb_id, status.run.id) == ("in_quickbooks", "T-OLD", run.id)

    def test_never_lets_a_held_link_displace_a_current_one(self, s):
        run = s.run()
        s.switch_file()
        s.connection.link(s.invoice, qb_kind="invoice", qb_id="T-NEWER", name="1001")  # a newer run's

        s.deliver(run, s.completed(run))

        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") == "T-NEWER"
        assert s.links(qb_id="T-OLD") == []

    def test_leaves_a_stale_link_stale_rather_than_making_the_old_files_id_current(self, s, clock):
        s.connection.link(s.invoice, qb_kind="invoice", qb_id="T-OLD", name="1001")
        run = s.run()
        clock.travel(1)
        s.event("connection.company_file_changed", {"revision": 5})  # stays pending: no check yet

        s.deliver(run, s.completed(run))

        assert len(s.stale("T-OLD")) == 1
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") is None

    def test_keeps_links_stale_through_link_references_and_another_copy_of_the_connection(self, s, world, monkeypatch):
        customer = s.customer

        def ended(self, event):
            self.link_references(event, lambda path, entry: customer)
            world.find(world.Connection, self.connection.id).link(customer, qb_kind="customer", qb_id="80-ELSEWHERE")

        monkeypatch.setattr(CreateInvoice, "ended", ended)
        run = s.run()
        s.switch_file()
        body = s.completed(run, output={"refs": {"customer_ref": {"list_id": "80-OLD", "type": "customer"}}})

        run = s.deliver(run, body)

        assert run.state == "completed"
        rows = [r for r in s.links() if r.qb_id in ("80-OLD", "80-ELSEWHERE")]
        assert len(rows) == 1 and rows[0].stale()  # one customer link, stale
        assert [r for r in rows if r.current()] == []

    def test_advances_the_mark_and_links_as_before_for_a_run_started_on_the_new_file(self, s, world):
        s.switch_file()
        run = s.run()
        s.deliver(run, s.completed(run))

        store = world.Run._kit_store
        assert s.connection.last_synced_at("add_transaction") == store.utc(run.created_at)
        assert s.connection.qb_id_for(s.invoice, qb_kind="invoice") == "T-OLD"


class TestALateRequestAnswer:
    def test_runs_the_handler_with_links_written_stale(self, s, world, monkeypatch):
        row = world.request(s.customer, s.connection, qube_id="req-q-1")
        s.switch_file()
        linked = []

        def answered(self, event):
            linked.append(self.connection.link(self.record, qb_kind="customer", qb_id="80-OLD"))

        monkeypatch.setattr(FindCustomer, "answered", answered)
        FindCustomer(s.customer, row).handle(webhooks.parse(vector_body("request: an answer", {"id": "req-q-1"})))

        assert [link.stale() for link in linked] == [True]
        assert s.connection.qb_id_for(s.customer, qb_kind="customer") is None


class TestStartingARecordWhoseLastRunIsOld:
    def test_cancels_a_confirmed_run_at_quickbooks_sync_ends_it_once_it_says_so_then_starts_anew(self, s, world, client):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.returns["cancel_run"] = run_answer("cancelled")
        client.returns["start_run"] = {"id": "run-q-new", "state": "running"}

        run = CreateInvoice.start(s.invoice, s.connection)

        assert len(client.called("cancel_run")) == 1
        assert len(s.started()) == 1
        assert (run.qube_run_id, run.reused) == ("run-q-new", False)
        old = world.reload(old)
        assert (old.state, old.revision, old.cancel_reason) == ("cancelled", 0, kit.t("status.company_file_changed"))

    def test_starts_nothing_while_quickbooks_sync_cant_confirm_the_old_run_ended(self, s, world, client):
        s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = timeout()

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)
        del client.raises["cancel_run"]
        client.returns["cancel_run"] = run_answer("running")
        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)

        assert s.started() == []
        assert [r.state for r in world.all(world.Run)] == ["running"]

    def test_takes_a_failed_ending_quickbooks_sync_reports_for_a_run_already_ended_there(self, s, world, client):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(409, {"code": "already_finished"})
        client.returns["get_run"] = run_answer("failed")

        CreateInvoice.start(s.invoice, s.connection)

        assert world.reload(old).state == "failed"

    def test_starts_nothing_after_a_run_quickbooks_sync_completed_and_asks_for_its_ending(self, s, world, client):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(409, {"code": "already_finished"})
        client.returns["get_run"] = run_answer("completed")

        with pytest.raises(kit.OldFileWorkPending, match="waiting for its ending"):
            CreateInvoice.start(s.invoice, s.connection)
        assert len(client.called("redeliver_run")) == 1
        assert s.started() == []

        s.deliver(old, s.completed(old, output={"record": {"txn_id": "T-NEW", "ref_number": "1001"}}))
        with pytest.raises(kit.LinkBeingChecked):
            CreateInvoice.start(s.invoice, s.connection)
        assert s.started() == []

    def test_reads_as_sending_while_held_and_after_the_delivery_window_applies_the_run_quickbooks_sync_returns(self, s, world, client, clock):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(409, {})
        client.returns["get_run"] = dict(
            run_answer("completed", reference=old.reference), revision=9, workflow="add_transaction", outcome="added",
            output={"record": {"txn_id": "T-NEW", "ref_number": "1001"}},
        )

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)
        assert s.connection.sync_status(s.invoice, "create_invoice").status == "sending"

        clock.travel(old_file_work.DELIVERY_WINDOW + 1)
        with pytest.raises(kit.LinkBeingChecked):
            CreateInvoice.start(s.invoice, s.connection)

        old = world.reload(old)
        assert (old.state, old.revision, old.outcome) == ("completed", 9, "added")
        assert world.reload(s.invoice).status == "sent"  # the operation's own handler ran
        assert len(s.stale("T-NEW")) == 1
        assert len(s.queued("invoice.query")) == 1
        assert s.started() == []

    def test_just_ends_a_held_run_after_the_window_when_its_operation_cant_take_the_ending(self, s, world, client, clock):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(409, {})
        client.returns["get_run"] = run_answer("completed", reference="someone-else")
        client.returns["start_run"] = {"id": "run-q-new", "state": "running"}

        clock.travel(old_file_work.DELIVERY_WINDOW + 1)
        CreateInvoice.start(s.invoice, s.connection)

        assert world.reload(old).state == "completed"
        assert len(s.started()) == 1

    def test_cancels_a_live_old_run_even_while_its_records_links_are_checked(self, s, world, client):
        s.connection.link(s.invoice, qb_kind="invoice", qb_id="T-1", name="1001")
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.returns["cancel_run"] = run_answer("cancelled")

        with pytest.raises(kit.LinkBeingChecked):
            CreateInvoice.start(s.invoice, s.connection)

        assert len(client.called("cancel_run")) == 1
        assert world.reload(old).state == "cancelled"

    def test_finds_a_start_quickbooks_sync_never_confirmed_by_its_reference_and_cancels_it(self, s, world, client):
        old = s.run(state="starting")
        s.switch_file()
        client.returns["list_runs"] = lambda connection_id, reference=None: [run_answer("running", reference=reference)]
        client.returns["cancel_run"] = run_answer("cancelled")
        client.returns["start_run"] = {"id": "run-q-new", "state": "running"}

        run = CreateInvoice.start(s.invoice, s.connection)

        assert len(client.called("cancel_run")) == 1
        old = world.reload(old)
        assert (old.state, old.qube_run_id) == ("cancelled", "run-q-old")
        assert run.id != old.id

    def test_ends_a_start_quickbooks_sync_never_took_once_it_cant_still_land(self, s, world, client, clock):
        old = s.run(state="starting")
        s.switch_file()
        client.returns["start_run"] = {"id": "run-q-new", "state": "running"}

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)  # it may still be on its way
        clock.travel(old_file_work.UNCONFIRMED_AFTER + 1)
        run = CreateInvoice.start(s.invoice, s.connection)

        assert world.reload(old).state == "cancelled"
        assert run.id != old.id
        assert [call[2]["reference"] for call in s.started()] == [run.reference]

    def test_ends_one_refused_as_realtime_required_at_once(self, s, world, client):
        waiting = s.run(state="realtime_required")
        s.switch_file()

        assert CreateInvoice.start(s.invoice, s.connection).id != waiting.id
        assert world.reload(waiting).state == "cancelled"

    def test_reuses_as_before_a_run_made_on_the_file_the_connection_opens_now(self, s, client):
        s.switch_file()
        going = s.run(state="starting")

        assert CreateInvoice.start(s.invoice, s.connection).id == going.id

    def test_starts_nothing_while_a_run_started_as_a_company_file_change_was_late_waits_for_its_ending(self, s, world, client, clock):
        client.returns["start_run"] = {"id": "run-q-old", "state": "running", "links": {"cancel": CANCEL_URL}}
        s.event("connection.connected", {"revision": 3})
        first = CreateInvoice.start(s.invoice, s.connection)
        clock.travel(2)
        s.event("connection.company_file_changed", {"revision": 2})  # came late
        client.raises["cancel_run"] = api_error(409, {})
        client.returns["get_run"] = run_answer("completed")
        client.raises["redeliver_run"] = api_error(429, {})

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)
        assert len(s.started()) == 1
        assert world.reload(first).state == "running"  # until its ending comes

    def test_settles_a_run_started_while_a_company_file_change_was_late_before_starting_another(self, s, world, client, clock):
        client.returns["start_run"] = {"id": "run-q-old", "state": "running", "links": {"cancel": CANCEL_URL}}
        s.event("connection.connected", {"revision": 3})
        first = CreateInvoice.start(s.invoice, s.connection)
        clock.travel(2)
        s.event("connection.company_file_changed", {"revision": 2})  # came late
        client.returns["cancel_run"] = run_answer("cancelled")
        client.returns["start_run"] = {"id": "run-q-2", "state": "running"}

        second = CreateInvoice.start(s.invoice, s.connection)

        assert len(client.called("cancel_run")) == 1
        assert world.reload(first).state == "cancelled"
        assert second.qube_run_id == "run-q-2"


class TestRetryingAnOldStart:
    def test_refuses_a_retry_of_one_that_has_ended_and_one_whose_record_is_gone(self, s, world):
        ended = s.run(state="cancelled")
        gone_invoice = world.invoice(s.account, number="1002")
        gone = s.run(gone_invoice, state="realtime_required")
        s.switch_file()
        world.destroy(gone_invoice)

        with pytest.raises(ValueError, match="is cancelled"):
            world.reload(ended).retry_start()
        with pytest.raises(ValueError, match="is gone"):
            world.reload(gone).retry_start()

    def test_counts_the_margin_from_the_last_send_not_its_creation(self, s, world, clock):
        old = s.run(state="starting")
        s.switch_file()
        clock.travel(old_file_work.UNCONFIRMED_AFTER + 1)
        world.update(old, updated_at=world.Run._kit_store.now() - __import__("datetime").timedelta(seconds=30))  # retried 30 s ago

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)

    def test_never_resends_the_old_reference_and_input(self, s, world, client, clock):
        old = s.run(state="starting", input={"old": "ids"})
        s.switch_file()
        clock.travel(old_file_work.UNCONFIRMED_AFTER + 1)
        client.returns["start_run"] = {"id": "run-q-new", "state": "running"}

        run = world.reload(old).retry_start()

        assert [call[2]["reference"] for call in s.started()] == [run.reference]
        assert [call[1][2] for call in s.started()] == [{"operation": "invoice.create", "params": {"ref_number": "1001"}}]
        assert run.id != old.id
        assert world.reload(old).state == "cancelled"


class TestQueueingARecordWhoseLastRequestIsOld:
    def old_request(self, s, world, **fields):
        return world.request(s.customer, s.connection, **dict({"qube_id": None}, **fields))

    def test_discards_one_quickbooks_hasnt_picked_up_ends_it_once_quickbooks_sync_says_so(self, s, world, client):
        old = self.old_request(s, world, qube_id="req-q-old")
        s.switch_file()
        answers = [{"id": "req-q-old", "state": "waiting"}, {"id": "req-q-old", "state": "discarded", "error": {"error_type": "discarded"}}]
        client.returns["get_request"] = lambda *a: answers.pop(0)
        client.returns["queue"] = {"id": "req-q-new", "state": "queued"}

        row = FindCustomer.queue(s.customer, s.connection)

        assert len(client.called("discard_request")) == 1
        assert (row.qube_id, row.reused) == ("req-q-new", False)
        old = world.reload(old)
        assert (old.state, old.error) == ("discarded", {"error_type": "discarded"})

    def test_waits_for_the_webhook_of_one_quickbooks_answered_for_a_day(self, s, world, client, clock):
        old = self.old_request(s, world, qube_id="req-q-old")
        s.switch_file()
        client.returns["get_request"] = {"id": "req-q-old", "state": "response_received"}
        client.returns["queue"] = {"id": "req-q-new", "state": "queued"}

        with pytest.raises(kit.OldFileWorkPending):
            FindCustomer.queue(s.customer, s.connection)
        clock.travel(old_file_work.DELIVERY_WINDOW + 1)
        FindCustomer.queue(s.customer, s.connection)

        assert world.reload(old).state == "response_received"
        assert len(client.called("queue")) == 1

    def test_queues_nothing_while_quickbooks_has_the_old_one(self, s, world, client):
        self.old_request(s, world, qube_id="req-q-old")
        s.switch_file()
        client.returns["get_request"] = {"id": "req-q-old", "state": "sent"}

        with pytest.raises(kit.OldFileWorkPending):
            FindCustomer.queue(s.customer, s.connection)
        assert client.called("queue") == []

    def test_ends_one_quickbooks_sync_never_acknowledged_once_it_cant_still_land(self, s, world, client, clock):
        old = self.old_request(s, world)
        s.switch_file()
        client.returns["queue"] = {"id": "req-q-new", "state": "queued"}

        with pytest.raises(kit.OldFileWorkPending):
            FindCustomer.queue(s.customer, s.connection)
        clock.travel(old_file_work.UNCONFIRMED_AFTER + 1)
        row = FindCustomer.queue(s.customer, s.connection)

        assert row.id != old.id
        assert len(client.called("queue")) == 1
        old = world.reload(old)
        assert (old.state, old.error) == ("failed", {"error_type": "company_file_changed"})

    def test_settles_one_again_on_retry_queue_rather_than_resending_its_old_params(self, s, world, client, clock):
        old = self.old_request(s, world)
        s.switch_file()
        clock.travel(old_file_work.UNCONFIRMED_AFTER + 1)
        client.returns["queue"] = {"id": "req-q-new", "state": "queued"}

        row = world.reload(old).retry_queue()

        assert row.id != old.id
        assert len(client.called("queue")) == 1
        assert world.reload(old).state == "failed"


class TestASessionThatExpiresOnCommit:
    """SQLAlchemy's default session (expire_on_commit=True): what the kit writes as "columns only"
    leaves nothing for the session to write again, so the last send's time stays."""

    @pytest.fixture
    def world(self, kit_reset, monkeypatch):
        made = make_world("sqlalchemy")
        import kit_sqla

        monkeypatch.setattr(made, "Session", kit_sqla.ExpiringSession)
        kit.configure(db_session=kit_sqla.ExpiringSession)
        yield made
        kit_sqla.ExpiringSession.remove()

    def test_a_run_found_by_its_reference_keeps_its_last_send(self, s, world, client, clock):
        old = s.run(state="starting")
        s.switch_file()
        before = world.reload(old).updated_at
        clock.travel(3600)
        client.returns["list_runs"] = lambda connection_id, reference=None: [run_answer("running", reference=reference)]
        client.returns["cancel_run"] = run_answer("running")  # not over yet

        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)
        world.Session().commit()  # an app that commits its unit of work after catching it

        old = world.reload(old)
        assert (old.qube_run_id, old.updated_at) == ("run-q-old", before)


class TestTheWindows:
    """Just under and just over UNCONFIRMED_AFTER and DELIVERY_WINDOW, from the last send."""

    def test_an_unacknowledged_start_is_pending_just_under_five_minutes_and_ended_just_over(self, s, world, clock):
        old = s.run(state="starting")
        s.switch_file()  # one second after its send
        clock.travel(old_file_work.UNCONFIRMED_AFTER - 2)
        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)

        clock.travel(2)
        CreateInvoice.start(s.invoice, s.connection)
        assert world.reload(old).state == "cancelled"

    def test_a_completed_run_is_held_just_under_a_day_and_its_ending_applied_just_over(self, s, world, client, clock):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(409, {})
        client.returns["get_run"] = dict(run_answer("completed", reference=old.reference), revision=9, outcome="added",
                                         workflow="add_transaction", output={})
        clock.travel(old_file_work.DELIVERY_WINDOW - 2)
        with pytest.raises(kit.OldFileWorkPending):
            CreateInvoice.start(s.invoice, s.connection)

        clock.travel(2)
        CreateInvoice.start(s.invoice, s.connection)
        assert (world.reload(old).state, world.reload(old).revision) == ("completed", 9)

    def test_an_answered_request_is_held_just_under_a_day_and_ended_just_over(self, s, world, client, clock):
        old = world.request(s.customer, s.connection, qube_id="req-q-old")
        s.switch_file()
        client.returns["get_request"] = {"id": "req-q-old", "state": "response_received"}
        clock.travel(old_file_work.DELIVERY_WINDOW - 2)
        with pytest.raises(kit.OldFileWorkPending):
            FindCustomer.queue(s.customer, s.connection)

        clock.travel(2)
        FindCustomer.queue(s.customer, s.connection)
        assert world.reload(old).state == "response_received" and world.reload(old).ended_at is not None


class TestSettlingBranches:
    def test_ends_a_run_quickbooks_sync_no_longer_has(self, s, world, client):
        old = s.run(qube_run_id="run-q-old", cancel_url=CANCEL_URL)
        s.switch_file()
        client.raises["cancel_run"] = api_error(404, {})
        client.raises["get_run"] = api_error(404, {})

        CreateInvoice.start(s.invoice, s.connection)

        old = world.reload(old)
        assert (old.state, old.cancel_reason) == ("cancelled", kit.t("status.company_file_changed"))

    def test_takes_a_cancelled_ending_quickbooks_sync_reports_and_cancels_a_run_without_a_cancel_url(self, s, world, client):
        cancelled = s.run(qube_run_id="run-q-old")
        s.switch_file()
        client.returns["get_run"] = run_answer("cancelled")

        CreateInvoice.start(s.invoice, s.connection)
        assert world.reload(cancelled).state == "cancelled"
        assert client.called("cancel_run") == []

        going = s.run(world.invoice(s.account, number="1002"), qube_run_id="run-q-2")
        world.update(going, created_at=world.Run._kit_store.now() - __import__("datetime").timedelta(seconds=5))
        client.returns["get_run"] = run_answer("running")
        client.returns["cancel_run"] = run_answer("cancelled")
        CreateInvoice.start(world.reload(going).record, s.connection)
        assert len(client.called("cancel_run")) == 1  # by the run's own links.cancel
        assert world.reload(going).state == "cancelled"

    def test_ends_a_request_quickbooks_sync_no_longer_has(self, s, world, client):
        old = world.request(s.customer, s.connection, qube_id="req-q-old")
        s.switch_file()
        client.raises["get_request"] = api_error(404, {})

        FindCustomer.queue(s.customer, s.connection)

        old = world.reload(old)
        assert (old.state, old.error) == ("failed", {"error_type": "company_file_changed"})

    def test_discards_a_retryable_request(self, s, world, client):
        old = world.request(s.customer, s.connection, qube_id="req-q-old")
        s.switch_file()
        answers = [{"state": "retryable"}, {"state": "discarded", "error": {"error_type": "discarded"}}]
        client.returns["get_request"] = lambda *a: answers.pop(0)

        FindCustomer.queue(s.customer, s.connection)

        assert len(client.called("discard_request")) == 1
        assert world.reload(old).state == "discarded"

    @pytest.mark.parametrize("state", ["error", "timed_out"])
    def test_ends_a_request_with_the_state_and_error_quickbooks_sync_answers(self, s, world, client, state):
        old = world.request(s.customer, s.connection, qube_id="req-q-old")
        s.switch_file()
        client.returns["get_request"] = {"state": state, "error": {"error_type": "quickbooks_business_error"}}

        FindCustomer.queue(s.customer, s.connection)

        old = world.reload(old)
        assert (old.state, old.error) == (state, {"error_type": "quickbooks_business_error"})

    def test_a_claim_under_the_lock_raises_pending_for_old_work_made_since_start_settled(self, s):
        s.run(state="starting")
        s.switch_file()

        with pytest.raises(kit.OldFileWorkPending, match="being settled"):
            CreateInvoice._claim_run(s.invoice, s.connection)

    def test_a_held_link_onto_an_id_current_on_another_record_writes_nothing(self, s, world):
        other = world.invoice(s.account, number="1002")
        s.connection.link(other, qb_kind="invoice", qb_id="T-1", name="1002")

        with s.connection.holding_links("test"):
            assert s.connection.link(s.invoice, qb_kind="invoice", qb_id="T-1", name="1001") is None

        row = s.connection.quickbooks_record("T-1", qb_kind="invoice")
        assert (row.record.id, row.name, row.current()) == (other.id, "1002", True)
