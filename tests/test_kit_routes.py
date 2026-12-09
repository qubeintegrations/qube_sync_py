"""Every route and its status codes, through Django's, Flask's and FastAPI's test clients:
onboarding, the webhooks, the questions, the start retry, the redelivery and the templates on a
record's page, each scoped to the signed-in account."""
import html
import json
import logging
import re
import time

import pytest

import qubesync.kit as kit
from kit_support import (  # noqa: F401
    DECISIONS,
    ONBOARDING,
    QUBE_ID,
    QUESTION,
    SEARCH,
    SECRET,
    VECTORS,
    api_error,
    drain,
    kit_reset,
    run_body,
    sign,
    timeout,
    vector,
    vector_body,
    vector_prompt,
)
from html_tree import parse
from kit_worlds import ConnectionEvents, CreateInvoice, SyncCustomer, make_driver


@pytest.fixture(params=["django", "flask", "fastapi"])
def app(request, kit_reset):
    return make_driver(request.param)


@pytest.fixture
def http(app):
    return app[0]


@pytest.fixture
def world(app):
    return app[1]


@pytest.fixture
def account(world):
    return world.account()


@pytest.fixture
def client():
    return kit.settings().client


@pytest.fixture
def queued():
    handed = []
    kit.configure(enqueue=lambda delivery: handed.append(delivery))
    return handed


def signed_out(http, response):
    assert response.status in http.signed_out


def page(http, invoice, account):
    response = http.get("/invoices/%s" % invoice.id, account=account)
    assert response.status == 200
    return response.text


def shown_errors(http, invoice, account):
    """The messages the invoice page shows (the error a route left goes once)."""
    return [html.unescape(text) for text in re.findall(r'<p class="qube-error" role="alert"(?: id="[^"]*")?>([^<]*)</p>', page(http, invoice, account))]


# -- Onboarding ------------------------------------------------------------------------------


class TestConnect:
    def test_writes_a_row_makes_quickbooks_with_its_webhook_url_and_sends_them_to_setup(self, http, world, account, client):
        response = http.post("/quickbooks/connections", {"name": " Main file "}, account=account)

        made = world.all(world.Connection)[-1]
        assert response.status == 303
        assert response.location == ONBOARDING
        name, args, kwargs = client.called("create_connection")[0]
        assert kwargs == {"webhook_url": made.webhook_url, "name": "Main file", "type": "realtime"}
        assert re.match(r"\Ahttps://app\.example/webhooks/qube/connections/\d+\Z", made.webhook_url)
        assert (made.owner.id, made.qube_id, made.status, made.name) == (account.id, "conn-q-1", "pending", "Main file")

    def test_makes_a_standard_connection_when_the_setting_says_so(self, http, world, account, client):
        kit.configure(connection_type="standard")

        http.post("/quickbooks/connections", account=account)

        assert client.called("create_connection")[0][2]["type"] == "standard"

    def test_refuses_a_connection_type_it_doesnt_know(self):
        with pytest.raises(ValueError, match="connection_type"):
            kit.configure(connection_type="simulated")

    def test_makes_a_new_one_when_the_accounts_only_one_is_connected(self, http, world, account, client):
        world.connection(account)
        client.returns["create_connection"] = {"id": "conn-q-2", "links": {"onboarding": ONBOARDING}}

        http.post("/quickbooks/connections", account=account)

        assert sorted(c.qube_id for c in world.all(world.Connection)) == sorted([QUBE_ID, "conn-q-2"])

    def test_sends_the_newest_never_connected_one_back_through_setup(self, http, world, account, client):
        world.ago(world.connection(account, qube_id="conn-q-old", status="pending"), 3600)
        world.connection(account, qube_id="conn-q-new", status="setup_cancelled")

        response = http.post("/quickbooks/connections", account=account)

        assert response.location == ONBOARDING
        assert world.count(world.Connection) == 2
        assert client.called("create_connection") == []
        assert [c[1] for c in client.called("update_connection")] == [("conn-q-new",)]
        assert [c[1] for c in client.called("regenerate_onboarding")] == [("conn-q-new",)]

    def test_makes_another_with_new_1(self, http, world, account, client):
        world.connection(account, qube_id="conn-q-pending", status="pending")
        client.returns["create_connection"] = {"id": "conn-q-2", "links": {"onboarding": ONBOARDING}}

        http.post("/quickbooks/connections", {"new": "1"}, account=account)

        assert world.count(world.Connection) == 2

    def test_leaves_the_row_without_a_qube_id_when_theres_no_answer_and_the_next_click_picks_it_up(self, http, world, account, client):
        client.raises["create_connection"] = api_error(500)
        with pytest.raises(kit.APIError):
            http.post("/quickbooks/connections", account=account)
        row = world.all(world.Connection)[-1]
        assert (row.qube_id, row.status) == (None, "pending")

        del client.raises["create_connection"]
        http.post("/quickbooks/connections", account=account)

        assert world.count(world.Connection) == 1
        assert world.reload(row).qube_id == "conn-q-1"
        assert client.names().count("list_connections") == 1

    def test_adopts_a_connection_whose_id_was_never_saved(self, http, world, account, client):
        row = world.connection(account, qube_id=None, status="pending")
        client.returns["list_connections"] = [
            {
                "id": "conn-q-lost",
                "webhook_url": row.webhook_url,
                "last_connected_at": None,
                "name": None,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        ]

        response = http.post("/quickbooks/connections", account=account)

        assert world.reload(row).qube_id == "conn-q-lost"
        assert client.called("create_connection") == []
        assert response.location == ONBOARDING

    def test_is_behind_the_apps_sign_in(self, http, world):
        signed_out(http, http.post("/quickbooks/connections"))
        assert world.count(world.Connection) == 0

    def test_makes_a_simulated_connection_on_a_new_row_and_goes_back_outside_production(self, http, world, account, client):
        kit.configure(production=False)
        world.connection(account, qube_id="conn-q-pending", status="pending")
        client.returns["create_connection"] = {"id": "conn-q-sim", "type": "simulated", "links": {"onboarding": ONBOARDING}}

        response = http.post("/quickbooks/connections", {"simulated": "1", "name": "Test file"}, account=account, headers={"Referer": "/account"})

        made = world.all(world.Connection)[-1]
        assert (response.status, response.location) == (303, "/account")
        assert client.called("create_connection") == [
            ("create_connection", (), {"webhook_url": made.webhook_url, "name": "Test file", "type": "simulated"})
        ]
        assert (made.owner.id, made.qube_id, made.status) == (account.id, "conn-q-sim", "pending")
        assert world.count(world.Connection) == 2

    def test_refuses_a_simulated_connection_in_production_with_404(self, http, world, account, client):
        kit.configure(production=True)

        response = http.post("/quickbooks/connections", {"simulated": "1"}, account=account)

        assert response.status == 404
        assert world.count(world.Connection) == 0
        assert client.called("create_connection") == []

    def test_answers_401_when_current_account_finds_no_account(self, http, world, account, caplog):
        kit.configure(current_account=lambda request: None)

        response = http.post("/quickbooks/connections", account=account)

        assert response.status == 401
        assert "current_account found no signed-in account" in caplog.text

    def test_raises_naming_the_config_file_when_current_account_isnt_set(self, http, account):
        kit.configure(current_account=None)

        with pytest.raises(kit.NotConfigured, match=r"current_account.*quickbooks_desktop/config\.py"):
            http.post("/quickbooks/connections", account=account)


class TestOnboarding:
    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    def test_brings_the_webhook_url_up_to_date_and_sends_them_back_through_setup(self, http, account, connection, client):
        response = http.post("/quickbooks/connections/%s/onboarding" % connection.id, account=account)

        assert client.called("update_connection") == [("update_connection", (QUBE_ID,), {"webhook_url": connection.webhook_url})]
        assert client.called("regenerate_onboarding") == [("regenerate_onboarding", (QUBE_ID,), {})]
        assert (response.status, response.location) == (303, ONBOARDING)

    def test_makes_quickbooks_connection_for_a_row_left_without_one(self, http, world, account, connection, client):
        connection = world.update(connection, qube_id=None)
        client.returns["create_connection"] = {"id": "conn-q-9", "links": {"onboarding": ONBOARDING}}

        response = http.post("/quickbooks/connections/%s/onboarding" % connection.id, account=account)

        assert world.reload(connection).qube_id == "conn-q-9"
        assert response.location == ONBOARDING

    def test_answers_404_for_another_accounts_connection_and_asks_nothing(self, http, world, connection, client):
        response = http.post("/quickbooks/connections/%s/onboarding" % connection.id, account=world.account("Someone else"))

        assert response.status == 404
        assert client.calls == []

    def test_answers_404_for_a_connection_that_isnt_there(self, http, account):
        assert http.post("/quickbooks/connections/0/onboarding", account=account).status == 404
        assert http.post("/quickbooks/connections/nope/onboarding", account=account).status == 404

    def test_is_behind_the_apps_sign_in(self, http, connection, client):
        signed_out(http, http.post("/quickbooks/connections/%s/onboarding" % connection.id))
        assert client.calls == []


class TestConnectType:
    def test_takes_type_standard_and_sends_back_only_a_never_connected_one_of_that_type(self, http, world, account, client):
        world.connection(account, qube_id="conn-q-rt", status="pending")

        http.post("/quickbooks/connections", {"type": "standard"}, account=account)

        made = world.all(world.Connection)[-1]
        assert client.called("create_connection")[0][2]["type"] == "standard"
        assert made.connection_type == "standard"
        assert world.count(world.Connection) == 2

        http.post("/quickbooks/connections", {"type": "standard"}, account=account)
        assert world.count(world.Connection) == 2

    def test_reuses_a_pending_row_from_before_the_type_column_that_quickbooks_sync_says_is_standard(self, http, world, account, client):
        kit.configure(connection_type="standard")
        old = world.connection(account, qube_id="conn-q-old", status="pending")  # the column's default
        client.returns["get_connection"] = {"id": "conn-q-old", "type": "standard"}

        response = http.post("/quickbooks/connections", account=account)

        assert [c[1] for c in client.called("get_connection")] == [("conn-q-old",)]
        assert client.called("create_connection") == []
        assert response.location == ONBOARDING
        old = world.reload(old)
        assert (old.connection_type, old.revision) == ("standard", 0)  # asked once: not again
        assert world.count(world.Connection) == 1

    def test_doesnt_ask_about_a_typed_row_and_makes_a_new_one_if_quickbooks_sync_cant_say(self, http, world, account, client, caplog):
        kit.configure(connection_type="standard")
        world.connection(account, qube_id="conn-q-typed", status="setup_cancelled")
        world.update(world.all(world.Connection)[-1], revision=3)
        world.connection(account, qube_id="conn-q-old", status="pending")
        client.raises["get_connection"] = timeout()
        client.returns["create_connection"] = {"id": "conn-q-new", "links": {"onboarding": ONBOARDING}}

        response = http.post("/quickbooks/connections", account=account)

        assert [c[1] for c in client.called("get_connection")] == [("conn-q-old",)]
        assert response.location == ONBOARDING
        assert [c.connection_type for c in world.all(world.Connection) if c.qube_id == "conn-q-new"] == ["standard"]
        assert "couldn't read connection" in caplog.text

    def test_asks_about_a_row_once(self, http, world, account, client):
        kit.configure(connection_type="standard")
        world.connection(account, qube_id="conn-q-old", status="pending")  # QuBe Sync says realtime
        made_ids = iter(["conn-q-new", "conn-q-newer"])
        client.returns["create_connection"] = lambda **kwargs: {"id": next(made_ids), "links": {"onboarding": ONBOARDING}}

        http.post("/quickbooks/connections", account=account)
        made = [c for c in world.all(world.Connection) if c.qube_id == "conn-q-new"][0]
        world.update(made, status="connected")  # so the next Connect looks again
        assert [c.revision for c in world.all(world.Connection) if c.qube_id == "conn-q-old"] == [0]
        http.post("/quickbooks/connections", account=account)

        assert [c[1] for c in client.called("get_connection")] == [("conn-q-old",)]  # not asked again
        assert len(client.called("create_connection")) == 2

    def test_stops_at_the_first_lookup_that_gets_no_answer(self, http, world, account, client):
        kit.configure(connection_type="standard")
        world.ago(world.connection(account, qube_id="conn-q-a", status="pending"), 60)
        world.connection(account, qube_id="conn-q-b", status="pending")
        client.raises["get_connection"] = timeout()
        client.returns["create_connection"] = {"id": "conn-q-new", "links": {"onboarding": ONBOARDING}}

        http.post("/quickbooks/connections", account=account)

        assert len(client.called("get_connection")) == 1
        assert len(client.called("create_connection")) == 1

    def test_moves_to_the_next_row_after_an_api_error(self, http, world, account, client):
        kit.configure(connection_type="standard")
        world.ago(world.connection(account, qube_id="conn-q-a", status="pending"), 60)
        world.connection(account, qube_id="conn-q-b", status="pending")
        answers = {"conn-q-b": api_error(404, {"code": "not_found"}), "conn-q-a": {"id": "conn-q-a", "type": "standard"}}

        def get_connection(id):
            answer = answers[id]
            if isinstance(answer, Exception):
                raise answer
            return answer

        client.returns["get_connection"] = get_connection
        http.post("/quickbooks/connections", account=account)

        assert [c[1][0] for c in client.called("get_connection")] == ["conn-q-b", "conn-q-a"]
        assert client.called("create_connection") == []
        assert [c.qube_id for c in world.all(world.Connection) if c.connection_type == "standard"] == ["conn-q-a"]

    def test_asks_about_three_rows_at_most_and_never_a_simulated_one(self, http, world, account, client):
        kit.configure(connection_type="standard")
        for n in range(4):
            world.ago(world.connection(account, qube_id="conn-q-%d" % n, status="pending"), 60 - n)
        world.update(world.connection(account, qube_id="conn-q-sim", status="pending"), connection_type="simulated")
        client.returns["create_connection"] = {"id": "conn-q-new", "links": {"onboarding": ONBOARDING}}

        http.post("/quickbooks/connections", account=account)

        asked = [c[1][0] for c in client.called("get_connection")]
        assert len(asked) == 3 and "conn-q-sim" not in asked

    def test_answers_422_for_another_type(self, http, world, account, client):
        response = http.post("/quickbooks/connections", {"type": "simulated"}, account=account)

        assert response.status == 422
        assert world.count(world.Connection) == 0


class TestCompanyFile:
    COMPANY_FILE = "https://qubesync.com/connections/c001/company-file?t=abc"

    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    def test_renews_its_links_and_sends_them_to_switch_the_company_file(self, http, account, connection, client):
        client.returns["regenerate_onboarding"] = {"id": QUBE_ID, "links": {"onboarding": ONBOARDING, "company_file": self.COMPANY_FILE}}

        response = http.post("/quickbooks/connections/%s/company_file" % connection.id, account=account)

        assert client.called("update_connection") == [("update_connection", (QUBE_ID,), {"webhook_url": connection.webhook_url})]
        assert (response.status, response.location) == (303, self.COMPANY_FILE)

    def test_falls_back_to_the_onboarding_link_when_quickbooks_sync_gives_no_company_file_link(self, http, account, connection, client):
        response = http.post("/quickbooks/connections/%s/company_file" % connection.id, account=account)

        assert (response.status, response.location) == (303, ONBOARDING)

    def test_answers_404_for_a_simulated_one_one_quickbooks_sync_never_made_and_another_accounts(self, http, world, account, connection, client):
        simulated = world.update(world.connection(account, qube_id="conn-q-sim"), connection_type="simulated")
        unmade = world.connection(account, qube_id=None, status="pending")

        for row, who in ((simulated, account), (unmade, account), (connection, world.account("Someone else"))):
            assert http.post("/quickbooks/connections/%s/company_file" % row.id, account=who).status == 404
        assert client.calls == []

    def test_is_behind_the_apps_sign_in(self, http, connection, client):
        signed_out(http, http.post("/quickbooks/connections/%s/company_file" % connection.id))
        assert client.calls == []

    def test_a_set_up_connections_page_offers_set_up_again_and_another_company_file(self, http, world, account, connection):
        shown = http.get("/connections/%s" % connection.id, account=account).text
        assert 'action="/quickbooks/connections/%s/onboarding"' % connection.id in shown
        assert 'action="/quickbooks/connections/%s/company_file"' % connection.id in shown
        assert "Use a different company file" in shown and "Set up QuickBooks again" in shown

        world.update(connection, connection_type="simulated")
        shown = http.get("/connections/%s" % connection.id, account=account).text
        assert "Set up QuickBooks again" in shown and "company_file" not in shown

        world.update(connection, status="stalled", connection_type="realtime")
        assert "company_file" in http.get("/connections/%s" % connection.id, account=account).text

        # Before it's set up (pending after a company file change, or cancelled): only Set up again.
        for status in ("pending", "setup_cancelled"):
            world.update(connection, status=status)
            text = http.get("/connections/%s" % connection.id, account=account).text
            assert 'action="/quickbooks/connections/%s/onboarding"' % connection.id in text, status
            assert "company_file" not in text, status

    def test_shows_nothing_for_a_connection_quickbooks_sync_never_made(self, http, world, account):
        lost = world.connection(account, qube_id=None, status="pending")
        assert "qube-manage-connection" not in http.get("/connections/%s" % lost.id, account=account).text


class TestDisconnect:
    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    def disconnect(self, http, connection, account, form=False):
        headers = {"Referer": "/connections"}
        if form:
            return http.post("/quickbooks/connections/%s/disconnect" % connection.id, account=account, headers=headers)
        return http.delete("/quickbooks/connections/%s" % connection.id, account=account, headers=headers)

    def errors(self, http, account):
        response = http.get("/connections", account=account)
        assert response.status == 200
        return [html.unescape(text) for text in re.findall(r'<p class="qube-error" role="alert">([^<]*)</p>', response.text)]

    @pytest.mark.parametrize("form", [False, True])
    def test_deletes_quickbooks_syncs_connection_then_the_row_and_goes_back(self, http, world, account, connection, client, form):
        run = world.run(world.invoice(account), connection, state="completed")

        response = self.disconnect(http, connection, account, form=form)

        assert (response.status, response.location) == (303, "/connections")
        assert client.called("delete_connection") == [("delete_connection", (QUBE_ID,), {})]
        assert world.count(world.Connection, id=connection.id) == 0
        assert world.count(world.Run, id=run.id) == 0
        assert ConnectionEvents.calls == [("disconnected", connection.id, True)]

    def test_isnt_held_up_by_the_kits_own_link_check(self, http, world, account, connection, client):
        world.create(world.QueuedRequest, connection_id=connection.id, operation="qubesync.check_links:customer",
                     record=connection, reference="check-1-x", state="queued", qube_id="q-1", pages_answered=0)

        response = self.disconnect(http, connection, account)

        assert response.status == 303
        assert len(client.called("delete_connection")) == 1
        assert world.count(world.Connection, id=connection.id) == 0
        assert world.count(world.QueuedRequest) == 0

    def test_disconnects_one_whose_only_run_waits_for_an_upgrade_to_realtime(self, http, world, account, connection, client):
        world.run(world.invoice(account), connection, state="realtime_required")

        response = self.disconnect(http, connection, account)

        assert response.status == 303
        assert world.count(world.Connection, id=connection.id) == 0

    def test_counts_a_connection_already_gone_at_quickbooks_sync_as_gone(self, http, world, account, connection, client):
        client.raises["delete_connection"] = api_error(404, {"code": "not_found"})

        assert self.disconnect(http, connection, account).status == 303
        assert world.count(world.Connection, id=connection.id) == 0

    def test_deletes_a_row_quickbooks_sync_never_made_without_asking_it(self, http, world, account, client):
        connection = world.connection(account, qube_id=None, status="pending")

        assert self.disconnect(http, connection, account).status == 303
        assert client.called("delete_connection") == []
        assert world.count(world.Connection, id=connection.id) == 0

    @pytest.mark.parametrize("what", ["run", "request"])
    def test_refuses_while_a_run_or_request_hasnt_ended_saying_why(self, http, world, account, connection, client, what):
        if what == "run":
            world.run(world.invoice(account), connection, state="awaiting_input")
        else:
            world.request(world.customer(account), connection, state="retryable")

        response = self.disconnect(http, connection, account)

        assert response.status == 303
        assert client.called("delete_connection") == []
        assert world.count(world.Connection, id=connection.id) == 1
        assert self.errors(http, account) == [kit.t(kit.RUNS_GOING)]
        assert self.errors(http, account) == []  # once

    def test_keeps_the_row_and_says_so_when_quickbooks_sync_doesnt_answer(self, http, world, account, connection, client):
        client.raises["delete_connection"] = timeout()

        assert self.disconnect(http, connection, account).status == 303
        assert world.count(world.Connection, id=connection.id) == 1
        assert self.errors(http, account) == ["Couldn't reach QuickBooks' sync service just now. Try disconnecting again in a minute."]

    def test_raises_for_anything_else_quickbooks_sync_answers(self, http, world, account, connection, client):
        client.raises["delete_connection"] = api_error(500, "boom")

        with pytest.raises(kit.APIError):
            self.disconnect(http, connection, account)
        assert world.count(world.Connection, id=connection.id) == 1

    def test_answers_404_for_another_accounts_connection_and_asks_nothing(self, http, world, connection, client):
        response = self.disconnect(http, connection, world.account("Someone else"))

        assert response.status == 404
        assert client.calls == []
        assert world.count(world.Connection, id=connection.id) == 1

    def test_answers_404_for_a_connection_that_isnt_there(self, http, account):
        assert http.delete("/quickbooks/connections/0", account=account).status == 404
        assert http.post("/quickbooks/connections/nope/disconnect", account=account).status == 404

    def test_is_behind_the_apps_sign_in(self, http, world, connection, client):
        signed_out(http, http.delete("/quickbooks/connections/%s" % connection.id))
        signed_out(http, http.post("/quickbooks/connections/%s/disconnect" % connection.id))
        assert client.calls == []
        assert world.count(world.Connection, id=connection.id) == 1


# -- Webhooks --------------------------------------------------------------------------------


class TestRunWebhook:
    @pytest.fixture
    def run(self, world, account):
        return world.run(world.invoice(account), world.connection(account))

    @pytest.fixture
    def body(self, run):
        return run_body("workflow_run.completed", run)

    def deliver(self, http, path, body, header, content_type="application/json"):
        headers = {"X-QUBE-Signature": header} if header else {}
        return http.post(path, body=body, headers=headers, content_type=content_type)

    def test_verifies_enqueues_the_raw_body_and_answers_200(self, http, run, body, queued):
        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body))

        assert response.status == 200
        assert queued == [{"kind": "run", "id": str(run.id), "body": body}]

    def test_answers_404_for_a_run_that_isnt_there_once_the_signature_checks_out(self, http, body, queued):
        assert self.deliver(http, "/webhooks/qube/runs/0", body, sign(body)).status == 404
        assert self.deliver(http, "/webhooks/qube/runs/nope", body, sign(body)).status == 404
        assert queued == []

    def test_checks_the_signature_before_the_row(self, http, body, queued):
        assert self.deliver(http, "/webhooks/qube/runs/0", body, None).status == 401

    def test_verifies_the_servers_own_test_vector_at_its_timestamp(self, http, run, queued, monkeypatch):
        entry = vector("workflow_run.completed")
        kit.configure(webhook_secret=VECTORS["secrets"])
        monkeypatch.setattr("qubesync.webhooks.time.time", lambda: VECTORS["timestamp"])

        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, entry["body"], entry["header"]).status == 200

    def test_takes_a_list_of_secrets_while_one_rotates(self, http, run, body, queued):
        kit.configure(webhook_secret=["whsec_new", SECRET])

        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body)).status == 200

    def test_answers_503_logged_without_the_body_when_the_enqueue_returns_false(self, http, run, body, caplog):
        kit.configure(enqueue=lambda delivery: False)

        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body))

        assert response.status == 503
        assert "couldn't enqueue a webhook for run %s" % run.id in caplog.text
        assert run.reference not in caplog.text

    def test_answers_503_logged_without_the_body_or_message_when_the_enqueue_raises(self, http, run, body, caplog):
        def broken(delivery):
            raise IOError("redis is down: %s" % delivery["body"])

        kit.configure(enqueue=broken)

        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body))

        assert response.status == 503
        assert "(OSError)" in caplog.text
        assert run.reference not in caplog.text

    @pytest.mark.parametrize(
        "reason,header",
        [
            ("mismatch", lambda body: sign(body, secret="whsec_other")),
            ("missing", lambda body: None),
            ("malformed", lambda body: "v1=abc"),
            ("stale", lambda body: sign(body, timestamp=int(time.time()) - 301)),
        ],
    )
    def test_refuses_a_bad_signature_with_401_logging_only_the_reason(self, http, run, body, queued, caplog, reason, header):
        sent = header(body)

        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sent)

        assert response.status == 401
        assert queued == []
        assert "QuBe Sync: refused a webhook: %s (/webhooks/qube/runs/%s): " % (reason, run.id) in caplog.text
        assert {"mismatch": "qube env --write .env", "stale": "Check the clock", "missing": "isn't from QuBe Sync",
                "malformed": "isn't from QuBe Sync"}[reason] in caplog.text
        assert SECRET not in caplog.text
        assert run.reference not in caplog.text
        if sent and "v1=" in sent:
            assert sent.split("v1=")[-1] not in caplog.text

    def test_refuses_a_tampered_body(self, http, run, body, queued):
        header = sign(body)

        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body.replace(run.reference, "other-ref"), header).status == 401

    def test_answers_400_for_a_signed_body_thats_not_a_json_object(self, http, run, queued):
        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, "[1, 2]", sign("[1, 2]")).status == 400

    def test_takes_any_content_type_and_a_body_of_up_to_5_mb(self, http, run, queued):
        big = run_body("workflow_run.completed", run, {"output": {"pad": "x" * (4 * 1024 * 1024)}})

        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, big, sign(big), content_type="text/plain")

        assert response.status == 200
        assert queued[0]["body"] == big

    def test_answers_413_for_a_body_over_5_mb_unread(self, http, run, queued, caplog):
        huge = "x" * (5 * 1024 * 1024 + 1)

        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, huge, sign(huge)).status == 413
        assert "refused a webhook: its body is over 5242880 bytes" in caplog.text

    def test_needs_no_sign_in_or_csrf(self, http, run, body, queued):
        # The driver sends no sign-in; Django's test client enforces nothing, see test_kit_django.
        assert self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body)).status == 200

    def test_raises_naming_the_config_file_when_the_secret_isnt_set(self, http, run, body):
        kit.configure(webhook_secret=None)

        with pytest.raises(kit.NotConfigured, match=r"QUBE_WEBHOOK_SECRET.*quickbooks_desktop/config\.py"):
            self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body))

    def test_the_default_queue_runs_the_delivery_after_the_response(self, http, world, run, body):
        response = self.deliver(http, "/webhooks/qube/runs/%s" % run.id, body, sign(body))
        drain()

        assert response.status == 200
        assert world.reload(run).state == "completed"
        assert CreateInvoice.calls[0][0] == "ended"

    def test_has_no_route_for_the_old_urls(self, http, world, account, body, queued):
        assert self.deliver(http, "/webhooks/qube/create_invoice/1", body, sign(body)).status in (404, 405)
        assert self.deliver(http, "/webhooks/qube/connection/%s" % account.id, body, sign(body)).status in (404, 405)


class TestConnectionWebhook:
    def test_verifies_enqueues_and_answers_200(self, http, world, account, queued):
        connection = world.connection(account)
        body = vector_body("connection.connected")

        response = http.post("/webhooks/qube/connections/%s" % connection.id, body=body, headers={"X-QUBE-Signature": sign(body)})

        assert response.status == 200
        assert queued == [{"kind": "connection", "id": str(connection.id), "body": body}]

    def test_answers_404_for_a_connection_that_isnt_there(self, http, queued):
        body = vector_body("connection.connected")

        assert http.post("/webhooks/qube/connections/0", body=body, headers={"X-QUBE-Signature": sign(body)}).status == 404

    def test_refuses_a_bad_signature_with_401(self, http, world, account, queued):
        connection = world.connection(account)
        body = vector_body("connection.connected")
        header = sign(body, secret="whsec_no")

        assert http.post("/webhooks/qube/connections/%s" % connection.id, body=body, headers={"X-QUBE-Signature": header}).status == 401

    def test_retries_a_connection_with_no_qube_id_yet_until_its_adopted(self, http, world, account, client, monkeypatch):
        monkeypatch.setattr("qubesync.kit._job.retry_delay", lambda attempt: 0)
        connection = world.connection(account, qube_id=None, status="pending")
        listings = [[]]

        def listed():
            if listings:
                return listings.pop()
            return [
                {
                    "id": QUBE_ID,
                    "webhook_url": connection.webhook_url,
                    "last_connected_at": None,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            ]

        client.returns["list_connections"] = listed
        body = vector_body("connection.connected")

        response = http.post("/webhooks/qube/connections/%s" % connection.id, body=body, headers={"X-QUBE-Signature": sign(body)})
        drain()

        assert response.status == 200
        connection = world.reload(connection)
        assert (connection.qube_id, connection.status) == (QUBE_ID, "connected")


class TestRequestWebhook:
    @pytest.fixture
    def row(self, world, account):
        return world.request(world.customer(account), world.connection(account))

    def deliver(self, http, id, body, header):
        return http.post("/webhooks/qube/requests/%s" % id, body=body, headers={"X-QUBE-Signature": header})

    def test_verifies_enqueues_the_raw_body_and_answers_200(self, http, row, queued):
        body = vector_body("request: a page of a paginated query")

        assert self.deliver(http, row.id, body, sign(body)).status == 200
        assert queued == [{"kind": "request", "id": str(row.id), "body": body}]

    def test_answers_404_for_a_request_that_isnt_there(self, http, queued):
        body = vector_body("request: an answer")

        assert self.deliver(http, 0, body, sign(body)).status == 404
        assert queued == []

    def test_refuses_a_bad_signature_with_401(self, http, row, queued):
        body = vector_body("request: an answer")

        assert self.deliver(http, row.id, body, sign(body, secret="whsec_no")).status == 401

    def test_answers_413_for_a_body_over_5_mb(self, http, row, queued):
        huge = "x" * (5 * 1024 * 1024 + 1)

        assert self.deliver(http, row.id, huge, sign(huge)).status == 413

    def test_the_default_queue_runs_the_request_after_the_response(self, http, world, row):
        body = vector_body("request: an answer")

        assert self.deliver(http, row.id, body, sign(body)).status == 200
        drain()

        assert world.reload(row).done()


# -- Questions -------------------------------------------------------------------------------


class TestAnswer:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def run(self, world, account, invoice):
        return world.run(invoice, world.connection(account), revision=6, question=QUESTION, links={"decisions": DECISIONS, "search": SEARCH})

    def answer(self, http, run, data, account, invoice):
        return http.post("/qube/questions/runs/%s" % run.id, data, account=account, headers={"Referer": "/invoices/%s" % invoice.id})

    def test_posts_the_choice_with_its_fields_as_their_types_forgets_the_question_and_goes_back(self, http, world, account, invoice, run, client):
        form = {"choice": "add", "data[name]": " Lone Star ", "data[count]": "3", "data[rate]": "1.5", "data[taxable]": "true", "data[note]": ""}

        response = self.answer(http, run, form, account, invoice)

        assert client.called("answer") == [
            ("answer", (DECISIONS,), {"choice": "add", "data": {"name": "Lone Star", "count": 3, "rate": 1.5, "taxable": True}})
        ]
        assert (response.status, response.location) == (303, "/invoices/%s" % invoice.id)
        assert world.reload(run).question is None

    def test_puts_the_run_back_to_running_once_quickbooks_sync_takes_the_answer(self, http, world, account, invoice, run):
        run = world.update(run, state="awaiting_input")

        self.answer(http, run, {"choice": "use:1"}, account, invoice)

        assert world.reload(run).state == "running"

    def test_reads_as_running_when_quickbooks_sync_says_it_moved_on(self, http, world, account, invoice, run, client):
        run = world.update(run, state="awaiting_input")
        client.raises["answer"] = api_error(409, {"code": "prompt_changed"})

        self.answer(http, run, {"choice": "use:1"}, account, invoice)

        run = world.reload(run)
        assert (run.state, run.question) == ("running", None)

    def test_reads_as_running_after_a_400_not_awaiting_input(self, http, world, account, invoice, run, client):
        run = world.update(run, state="awaiting_input")
        client.raises["answer"] = api_error(400, {"code": "not_awaiting_input"})

        self.answer(http, run, {"choice": "use:1"}, account, invoice)

        run = world.reload(run)
        assert (run.state, run.question) == ("running", None)

    def test_takes_a_choice_with_the_id_cancel_as_a_cancel_without_roles(self, http, world, account, invoice, run, client):
        question = dict(QUESTION, choices=QUESTION["choices"] + [{"id": "cancel", "label": "Cancel", "fields": []}])
        run = world.update(run, state="awaiting_input", question=question)

        self.answer(http, run, {"choice": "cancel"}, account, invoice)

        assert world.reload(run).state == "cancelling"

    def test_reads_cancelling_after_a_cancel_until_the_next_event(self, http, world, account, invoice, run, client):
        question = dict(QUESTION, choices=QUESTION["choices"] + [{"id": "stop", "label": "Cancel", "role": "cancel", "fields": []}])
        run = world.update(run, state="awaiting_input", question=question)

        self.answer(http, run, {"choice": "stop"}, account, invoice)

        run = world.reload(run)
        assert (run.state, run.summary_text) == ("cancelling", "Cancelling…")

    def test_sends_an_unticked_checkbox_as_false_and_a_number_it_cant_read_as_typed(self, http, account, invoice, run, client):
        self.answer(http, run, {"choice": "add", "data[count]": "three"}, account, invoice)

        assert client.called("answer")[0][2]["data"] == {"count": "three", "taxable": False}

    def test_goes_back_saying_it_changed_for_a_choice_the_question_doesnt_have(self, http, account, invoice, run, client):
        response = self.answer(http, run, {"choice": "delete_everything"}, account, invoice)

        assert (response.status, response.location) == (303, "/invoices/%s" % invoice.id)
        assert client.called("answer") == []
        assert shown_errors(http, invoice, account) == ["This question changed after the page loaded, so your answer wasn't sent. The page now shows the latest."]
        assert shown_errors(http, invoice, account) == []  # once

    @pytest.mark.parametrize("status,code", [(409, "prompt_changed"), (400, "not_awaiting_input"), (400, "bad_request")])
    def test_forgets_the_question_and_goes_back_saying_so_when_quickbooks_says_it_changed(self, http, world, account, invoice, run, client, status, code):
        client.raises["answer"] = api_error(status, {"code": code})

        response = self.answer(http, run, {"choice": "use:1"}, account, invoice)

        assert response.status == 303
        assert world.reload(run).question is None
        assert shown_errors(http, invoice, account) == [kit.t("errors.question_moved_on")]

    def test_keeps_the_question_and_goes_back_saying_why_for_a_422(self, http, world, account, invoice, run, client):
        client.raises["answer"] = api_error(422, {"detail": "count must be a whole number"})

        response = self.answer(http, run, {"choice": "add", "data[count]": "3"}, account, invoice)

        assert response.status == 303
        assert world.reload(run).question == QUESTION
        assert shown_errors(http, invoice, account) == ["That answer couldn't be used: count must be a whole number"]

    def test_raises_for_anything_else_quickbooks_answers(self, http, account, invoice, run, client):
        client.raises["answer"] = api_error(500, "boom")

        with pytest.raises(kit.APIError):
            self.answer(http, run, {"choice": "use:1"}, account, invoice)

    def test_by_default_lets_the_account_that_owns_the_runs_connection_answer(self, http, account, invoice, run):
        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 303

    def test_by_default_refuses_when_current_account_finds_no_account(self, http, account, invoice, run):
        kit.configure(current_account=lambda request: None)

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404

    def test_by_default_never_matches_an_unsaved_account(self, http, world, account, invoice, run):
        kit.configure(current_account=lambda request: world.unsaved_account())

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404

    def test_by_default_answers_404_for_another_accounts_run_logged(self, http, world, invoice, run, client, caplog):
        response = self.answer(http, run, {"choice": "use:1"}, world.account("Someone else"), invoice)

        assert response.status == 404
        assert "refused an answer or search for run %s: authorize_question said no" % run.id in caplog.text
        assert client.called("answer") == []

    def test_uses_an_authorize_question_the_app_sets(self, http, world, invoice, run):
        kit.configure(authorize_question=lambda request, record, asked: record.number == "1001")

        assert self.answer(http, run, {"choice": "use:1"}, world.account("Staff"), invoice).status == 303

    def test_passes_the_request_record_and_run_to_authorize_question(self, http, account, invoice, run):
        seen = []

        def authorize(request, record, asked):
            seen.append((type(record).__name__, record.id, asked.id, request is not None))
            return False

        kit.configure(authorize_question=authorize)
        self.answer(http, run, {"choice": "use:1"}, account, invoice)

        assert seen == [("Invoice", invoice.id, run.id, True)]

    def test_lets_only_true_through(self, http, account, invoice, run, client):
        kit.configure(authorize_question=lambda request, record, asked: record)

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404
        assert client.called("answer") == []

    def test_raises_naming_the_config_file_while_current_account_isnt_set(self, http, account, invoice, run, client):
        kit.configure(current_account=None)

        with pytest.raises(kit.NotConfigured, match=r"current_account.*quickbooks_desktop/config\.py"):
            self.answer(http, run, {"choice": "use:1"}, account, invoice)
        assert client.called("answer") == []

    def test_answers_404_when_find_record_returns_none(self, http, account, invoice, run, monkeypatch):
        monkeypatch.setattr(CreateInvoice, "find_record", classmethod(lambda cls, id: None))

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404

    def test_answers_404_when_find_record_raises_not_found(self, http, world, account, invoice, run, monkeypatch):
        error = world.Run._kit_store.not_found_errors[0]

        def missing(cls, id):
            raise error()

        monkeypatch.setattr(CreateInvoice, "find_record", classmethod(missing))

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404

    def test_goes_back_saying_it_changed_for_a_run_that_has_stopped_asking(self, http, world, account, invoice, run):
        run = world.update(run, question=None, links=None)

        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 303
        assert shown_errors(http, invoice, account) == ["This question changed after the page loaded, so your answer wasn't sent. The page now shows the latest."]

    def test_answers_404_for_a_run_that_isnt_there_or_whose_operation_isnt_configured(self, http, account, invoice, run):
        assert http.post("/qube/questions/runs/0", {"choice": "x"}, account=account).status == 404

        kit.configure(operations={"sync_customer": SyncCustomer})
        assert self.answer(http, run, {"choice": "use:1"}, account, invoice).status == 404

    def test_goes_back_to_this_app_only(self, http, account, run):
        response = http.post("/qube/questions/runs/%s" % run.id, {"choice": "use:1"}, account=account, headers={"Referer": "https://evil.example/x"})

        assert response.location.endswith("/") and "evil" not in response.location

    def test_is_behind_the_apps_sign_in(self, http, run, client):
        signed_out(http, http.post("/qube/questions/runs/%s" % run.id, {"choice": "use:1"}))
        assert client.called("answer") == []


class TestSearch:
    @pytest.fixture
    def run(self, world, account):
        return world.run(world.invoice(account), world.connection(account), question=QUESTION, links={"decisions": DECISIONS, "search": SEARCH})

    def search(self, http, run, q, account, field="list_id"):
        return http.get("/qube/questions/runs/%s/search" % run.id, {"field": field, "q": q}, account=account)

    def test_returns_the_matches_from_links_search(self, http, account, run, client):
        matches = [{"value": "80000001-1", "label": "Riverbend Electric", "detail": None}]
        client.returns["search"] = matches

        response = self.search(http, run, " river ", account)

        assert (response.status, response.json()) == (200, matches)
        assert client.called("search") == [("search", (SEARCH,), {"field": "list_id", "q": "river", "row": None})]

    def test_asks_nothing_for_too_short_or_too_long(self, http, account, run, client):
        for q, field in (("r", "list_id"), ("r" * 101, "list_id"), ("river", ""), ("river", "f" * 101)):
            response = self.search(http, run, q, account, field=field)
            assert (response.status, response.json()) == (200, [])
        assert client.called("search") == []

    def test_browses_the_lists_first_records_for_an_empty_q(self, http, account, run, client):
        response = self.search(http, run, "", account)

        assert response.status == 200
        assert client.called("search") == [("search", (SEARCH,), {"field": "list_id", "q": "", "row": None})]

    def test_answers_409_when_the_question_has_no_search_link(self, http, world, account, run):
        run = world.update(run, links={"decisions": DECISIONS})

        assert self.search(http, run, "river", account).status == 409

    def test_passes_quickbooks_4xx_on_with_no_matches(self, http, account, run, client):
        client.raises["search"] = api_error(409, {"code": "prompt_changed"})

        response = self.search(http, run, "river", account)

        assert (response.status, response.json()) == (409, [])

    def test_answers_empty_with_404_when_authorize_question_says_no(self, http, account, run, client):
        kit.configure(authorize_question=lambda request, record, asked: False)

        response = self.search(http, run, "river", account)

        assert (response.status, response.json()) == (404, [])
        assert client.called("search") == []

    def test_by_default_answers_empty_with_404_for_another_accounts_run(self, http, world, run, client):
        response = self.search(http, run, "river", world.account("Someone else"))

        assert (response.status, response.json()) == (404, [])
        assert client.called("search") == []

    def test_raises_naming_the_config_file_while_current_account_isnt_set(self, http, account, run, client):
        kit.configure(current_account=None)

        with pytest.raises(kit.NotConfigured, match=r"current_account.*quickbooks_desktop/config\.py"):
            self.search(http, run, "river", account)
        assert client.called("search") == []

    def test_is_behind_the_apps_sign_in(self, http, run, client):
        signed_out(http, http.get("/qube/questions/runs/%s/search" % run.id, {"field": "list_id", "q": "river"}))
        assert client.called("search") == []


# -- The start retry -------------------------------------------------------------------------


class TestRetryStart:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def run(self, world, account, invoice):
        made = world.run(invoice, world.connection(account), state="starting", input={"operation": "invoice.create"})
        return world.ago(made, 120)

    def retry(self, http, run, account, invoice):
        return http.post("/qube/runs/%s/retry_start" % run.id, account=account, headers={"Referer": "/invoices/%s" % invoice.id})

    def test_resends_the_start_with_its_reference_keeps_the_answer_and_goes_back(self, http, world, account, invoice, run, client):
        client.returns["start_run"] = {"id": "run-q-1", "state": "running"}

        response = self.retry(http, run, account, invoice)

        assert client.called("start_run")[0][2]["reference"] == run.reference
        assert (response.status, response.location) == (303, "/invoices/%s" % invoice.id)
        run = world.reload(run)
        assert (run.qube_run_id, run.state) == ("run-q-1", "running")

    def test_goes_back_still_unconfirmed_without_an_answer_and_failed_when_refused(self, http, world, account, invoice, run, client):
        client.raises["start_run"] = timeout()
        assert self.retry(http, run, account, invoice).status == 303
        assert world.reload(run).state == "starting"

        client.raises["start_run"] = api_error(422, {"detail": "bad"})
        assert self.retry(http, run, account, invoice).status == 303
        assert world.reload(run).state == "failed"

    def test_sends_a_start_refused_as_realtime_required_again_once_upgraded(self, http, world, account, invoice, run, client):
        run = world.update(run, state="realtime_required", error={"code": "realtime_required", "detail": "Upgrade it."})
        client.returns["start_run"] = {"id": "run-q-1", "state": "running"}

        assert self.retry(http, run, account, invoice).status == 303

        assert client.called("start_run")[0][2]["reference"] == run.reference
        run = world.reload(run)
        assert (run.state, run.error, run.qube_run_id) == ("running", None, "run-q-1")

    def test_sends_nothing_for_a_realtime_required_run_while_still_standard(self, http, world, account, invoice, run, client):
        run = world.update(run, state="realtime_required")
        world.update(run.connection, connection_type="standard")

        assert self.retry(http, run, account, invoice).status == 303
        assert client.called("start_run") == []
        assert world.reload(run).state == "realtime_required"

    def test_goes_back_while_an_old_files_start_is_still_being_settled(self, http, world, account, invoice, run, client):
        connection = world.update(run.connection, company_file_changed_at=world.Run._kit_store.now())
        assert connection.before_company_file_change(world.reload(run))

        response = self.retry(http, run, account, invoice)  # NotReady: logged, not raised

        assert response.status == 303
        assert client.called("start_run") == []
        assert world.reload(run).state == "starting"

    def test_goes_back_saying_so_for_a_run_that_isnt_starting(self, http, world, account, invoice, run, client):
        run = world.update(run, state="running")

        assert self.retry(http, run, account, invoice).status == 303
        assert client.called("start_run") == []
        assert shown_errors(http, invoice, account) == ["This was already sent, so there's nothing to try again."]

    def test_answers_404_for_another_accounts_run_logged_and_sends_nothing(self, http, world, invoice, run, client, caplog):
        response = self.retry(http, run, world.account("Someone else"), invoice)

        assert response.status == 404
        assert "refused a start retry for run %s" % run.id in caplog.text
        assert client.called("start_run") == []

    def test_answers_404_for_a_run_that_isnt_there(self, http, account):
        assert http.post("/qube/runs/0/retry_start", account=account).status == 404

    def test_raises_naming_the_config_file_while_current_account_isnt_set(self, http, account, invoice, run, client):
        kit.configure(current_account=None)

        with pytest.raises(kit.NotConfigured, match=r"current_account.*quickbooks_desktop/config\.py"):
            self.retry(http, run, account, invoice)
        assert client.called("start_run") == []

    def test_uses_an_authorize_question_the_app_sets_even_without_current_account(self, http, world, invoice, run, client):
        kit.configure(current_account=None, authorize_question=lambda request, record, asked: True)

        assert self.retry(http, run, world.account("Staff"), invoice).status == 303

    def test_is_behind_the_apps_sign_in(self, http, run, client):
        signed_out(http, http.post("/qube/runs/%s/retry_start" % run.id))
        assert client.called("start_run") == []


# -- The redelivery --------------------------------------------------------------------------


class TestRedeliver:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def run(self, world, account, invoice):
        made = world.run(invoice, world.connection(account), state="running", qube_run_id="run-q-7")
        return world.quiet(made, 11 * 60)

    def redeliver(self, http, run, account, invoice):
        return http.post("/qube/runs/%s/redeliver" % run.id, account=account, headers={"Referer": "/invoices/%s" % invoice.id})

    def test_asks_quickbooks_to_send_a_stuck_runs_latest_event_again_and_goes_back(self, http, account, invoice, run, client):
        response = self.redeliver(http, run, account, invoice)

        assert client.called("redeliver_run") == [("redeliver_run", (QUBE_ID, "run-q-7"), {})]
        assert (response.status, response.location) == (303, "/invoices/%s" % invoice.id)
        assert shown_errors(http, invoice, account) == []

    @pytest.mark.parametrize(
        "status,message",
        [(409, "There's no update yet. Check again in a few minutes."), (429, "That was checked a moment ago. Try again in a minute.")],
    )
    def test_goes_back_saying_why_when_quickbooks_refuses(self, http, account, invoice, run, client, status, message):
        client.raises["redeliver_run"] = api_error(status, {"code": "nothing_to_redeliver"})

        assert self.redeliver(http, run, account, invoice).status == 303
        assert shown_errors(http, invoice, account) == [message]

    def test_goes_back_saying_so_when_quickbooks_doesnt_answer(self, http, account, invoice, run, client):
        client.raises["redeliver_run"] = timeout()

        assert self.redeliver(http, run, account, invoice).status == 303
        assert shown_errors(http, invoice, account) == ["Couldn't reach QuickBooks' sync service just now. Try again in a minute."]

    def test_raises_for_anything_else_quickbooks_answers(self, http, account, invoice, run, client):
        client.raises["redeliver_run"] = api_error(500)

        with pytest.raises(kit.APIError):
            self.redeliver(http, run, account, invoice)

    def test_asks_nothing_for_a_run_heard_from_lately(self, http, world, account, invoice, run, client):
        run = world.quiet(run, 60)

        assert self.redeliver(http, run, account, invoice).status == 303
        assert client.called("redeliver_run") == []
        assert shown_errors(http, invoice, account) == ["This was updated recently. Check again in a few minutes."]

    def test_answers_404_for_another_accounts_run_and_asks_nothing(self, http, world, invoice, run, client, caplog):
        response = self.redeliver(http, run, world.account("Someone else"), invoice)

        assert response.status == 404
        assert "refused a redelivery for run %s" % run.id in caplog.text
        assert client.called("redeliver_run") == []

    def test_is_behind_the_apps_sign_in(self, http, run, client):
        signed_out(http, http.post("/qube/runs/%s/redeliver" % run.id))
        assert client.called("redeliver_run") == []


# -- The templates ---------------------------------------------------------------------------


class TestQuestionTemplate:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    def page(self, http, invoice, account):
        response = http.get("/invoices/%s" % invoice.id, account=account)
        assert response.status == 200
        return response.text

    def asking(self, world, run, question=None):
        return world.update(run, question=question or vector_prompt(), links={"decisions": "d", "search": "s"})

    def test_shows_the_latest_runs_question_with_a_form_per_choice_posting_to_its_route(self, http, world, account, invoice, connection):
        older = self.asking(world, world.run(invoice, connection), dict(vector_prompt(), message="An older question"))
        world.ago(older, 3600)
        latest = self.asking(world, world.run(invoice, connection))
        action = "/qube/questions/runs/%s" % latest.id

        shown = self.page(http, invoice, account)

        assert shown.count('class="qube-question"') == 1
        assert "An older question" not in shown
        assert "QuickBooks has no customer named exactly" in shown
        assert set(re.findall(r'<form class="qube-choice" method="post" action="([^"]+)"', shown)) == {action}
        assert re.findall(r'name="choice" value="([^"]+)"', shown) == ["use:1", "use", "use", "none", "cancel"]  # the record, its search box's slot, the box, the decline beside them, cancel
        assert 'data-qube-search="%s/search"' % action in shown
        assert 'data-qube-field="list_id"' in shown
        assert 'name="data[list_id]"' in shown

    def test_shows_nothing_when_the_latest_run_has_stopped_asking(self, http, world, account, invoice, connection):
        world.ago(self.asking(world, world.run(invoice, connection)), 3600)
        world.run(invoice, connection)

        assert "qube-question" not in self.page(http, invoice, account)

    def test_escapes_what_it_prints(self, http, world, account, invoice, connection):
        self.asking(world, world.run(invoice, connection), dict(vector_prompt(), message="<script>alert(1)</script>"))

        shown = self.page(http, invoice, account)

        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in shown
        assert "<script>alert(1)" not in shown

    def test_shows_nothing_for_a_record_with_no_runs(self, http, account, invoice):
        assert "qube-question" not in self.page(http, invoice, account)


class TestRunStatusTemplate:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    def page(self, http, invoice, account):
        response = http.get("/invoices/%s" % invoice.id, account=account)
        assert response.status == 200
        return response.text

    def test_shows_the_latest_runs_summary_and_a_failures_detail(self, http, world, account, invoice, connection):
        world.ago(world.run(invoice, connection, state="completed", outcome="added"), 3600)
        world.run(
            invoice,
            connection,
            state="failed",
            ended_at=world.Run._kit_store.now(),
            error={"message": "No customer <b>named</b> Riverbend", "detail": "Add the customer first."},
        )

        shown = self.page(http, invoice, account)

        assert 'class="qube-run-status qube-sync-failed qube-run-failed"' in shown
        assert 'data-qube-sync-status="failed"' in shown
        assert '<p class="qube-run-summary">Couldn&#39;t sync</p>' in shown.replace("&#x27;", "&#39;")
        assert '<p class="qube-run-reason">No customer &lt;b&gt;named&lt;/b&gt; Riverbend.</p>' in shown
        assert '<p class="qube-run-error-detail">Add the customer first.</p>' in shown

    def test_shows_a_completed_run_without_a_detail(self, http, world, account, invoice, connection):
        world.run(invoice, connection, state="completed", outcome="added")

        shown = self.page(http, invoice, account)

        assert '<p class="qube-run-summary">Added to QuickBooks</p>' in shown
        assert "qube-run-error-detail" not in shown

    def test_offers_to_try_an_unconfirmed_start_again_and_only_then(self, http, world, account, invoice, connection):
        old = world.ago(world.run(invoice, connection, state="starting"), 120)
        shown = self.page(http, invoice, account)

        assert '<p class="qube-run-summary">Still waiting for QuickBooks</p>' in shown
        assert 'action="/qube/runs/%s/retry_start"' % old.id in shown
        assert 'class="qube-retry-start"' in shown
        assert "Try sending again" in shown

        world.run(invoice, connection, state="starting")  # a younger one, now the latest
        shown = self.page(http, invoice, account)
        assert '<p class="qube-run-summary">Sending to QuickBooks</p>' in shown
        assert "qube-retry-start-form" not in shown

    def test_shows_nothing_for_a_record_with_no_runs(self, http, account, invoice):
        assert "qube-run-status" not in self.page(http, invoice, account)

    def test_a_linked_record_with_no_run_is_in_quickbooks_on_its_connection_only(self, http, world, account, invoice, connection):
        connection.link(invoice, qb_kind="invoice", qb_id="TXN-1")

        values = kit.run_status_context(invoice, "create_invoice", lambda run: "", connection=connection)

        assert (values["status"], values["summary"], values["run"]) == ("in_quickbooks", "In QuickBooks", None)
        assert "qube-run-status" not in self.page(http, invoice, account)  # no run: no connection to read

    def test_offers_to_send_a_stuck_runs_latest_news_again_and_only_then(self, http, world, account, invoice, connection):
        run = world.run(invoice, connection, state="running", qube_run_id="run-q-7")
        assert "qube-redeliver" not in self.page(http, invoice, account)

        world.quiet(run, 11 * 60)
        shown = self.page(http, invoice, account)

        assert '<p class="qube-run-quiet">No update from QuickBooks for a while.</p>' in shown
        assert 'action="/qube/runs/%s/redeliver"' % run.id in shown
        assert '<button type="submit" class="qube-redeliver">Check for updates</button>' in shown

    def test_raises_for_a_slug_no_operation_has(self, world, invoice):
        with pytest.raises(ValueError, match="no operation has the slug 'nope'"):
            kit.run_status_context(invoice, "nope", lambda run: "")

    def test_reads_the_status_on_the_connection_its_given(self, world, account, invoice, connection):
        other = world.connection(account, qube_id="conn-q-other")
        world.run(invoice, connection, state="failed", ended_at=world.Run._kit_store.now())

        assert kit.run_status_context(invoice, "create_invoice", lambda run: "")["status"] == "failed"
        assert kit.run_status_context(invoice, "create_invoice", lambda run: "", connection=other)["status"] == "not_sent"


# -- A rows question --------------------------------------------------------------------------

ITEMS = [
    {"value": "item_service", "label": "Service"},
    {"value": "item_inventory", "label": "Inventory part"},
    {"value": "item_non_inventory", "label": "Non-inventory part"},
]
ROWS_QUESTION = {
    "token": "tok",
    "message": "QuickBooks doesn't have these records the transaction names.",
    "choices": [
        {
            "id": "proceed",
            "label": "Create or use these, then add the transaction",
            "fields": [
                {
                    "name": "records", "type": "rows", "label": "Records QuickBooks doesn't have", "required": True,
                    "columns": [
                        {"name": "action", "type": "string", "required": True, "label": "What to do",
                         "enum": [{"value": "create", "label": "Create it"}, {"value": "use", "label": "Use one"}]},
                        {"name": "list_id", "type": "record", "required": True, "label": "Record to use",
                         "kind": None, "when": {"action": ["use"]}},
                        {"name": "item_type", "type": "string", "required": True, "label": "Item type",
                         "enum": ITEMS, "when": {"action": ["create"]}},
                        {"name": "income_account", "type": "record", "required": True, "label": "Income account",
                         "kind": "account", "when": {"action": ["create"]}},
                        {"name": "asset_account", "type": "record", "required": True, "label": "Asset account",
                         "kind": "account", "when": {"action": ["create"], "item_type": ["item_inventory"]}},
                        {"name": "quantity", "type": "number", "required": False, "label": "Quantity"},
                    ],
                    "rows": [
                        {"key": "customer_ref", "label": "Lone Star Supply", "detail": "Customer",
                         "columns": ["action", "list_id"], "values": {}},
                        {"key": "invoice_line_add.0.item_ref", "label": "Vinyl Banner", "detail": "Item",
                         "columns": ["action", "list_id", "item_type", "income_account", "asset_account", "quantity"], "values": {}},
                        {"key": "invoice_line_add.1.item_ref", "label": "Hardware Kit", "detail": "Item",
                         "columns": ["action", "list_id", "income_account"], "values": {"item_type": "item_non_inventory"}},
                    ],
                },
                {"name": "terms", "type": "string", "label": "Terms", "enum": [{"value": "net30", "label": "Net 30"}]},
            ],
        },
        {"id": "cancel", "label": "Cancel", "fields": []},
    ],
}


class TestRowsQuestion:
    @pytest.fixture
    def invoice(self, world, account):
        return world.invoice(account)

    @pytest.fixture
    def run(self, world, account, invoice):
        return world.run(invoice, world.connection(account), revision=6, question=ROWS_QUESTION, links={"decisions": DECISIONS, "search": SEARCH})

    def test_shows_a_block_per_record_with_the_fields_it_asks_and_set_all(self, http, account, invoice, run):
        doc = parse(page(http, invoice, account))

        rows = doc.find_all(data_qube_row=True, data_qube_values=True)
        assert [r["data-qube-row"] for r in rows] == ["customer_ref", "invoice_line_add.0.item_ref", "invoice_line_add.1.item_ref"]
        assert doc.find("table") is None
        customer = rows[0]
        assert [i["value"] for i in customer.find_all("input", type="radio", name="data[records][customer_ref][action]")] == ["create", "use"]
        assert customer.find(name="data[records][customer_ref][item_type]") is None
        search = customer.find(data_qube_col="list_id").find(data_qube_search=True)
        assert (search["data-qube-field"], search["data-qube-row"]) == ("records.list_id", "customer_ref")
        assert search.find("input", type="hidden")["name"] == "data[records][customer_ref][list_id]"
        asset = rows[1].find(data_qube_col="asset_account")
        assert json.loads(asset["data-qube-when"]) == {"action": ["create"], "item_type": ["item_inventory"]}
        assert "hidden" in asset.attrs and asset.find("input", type="search").get("disabled") is not None
        assert rows[1].find("input", name="data[records][invoice_line_add.0.item_ref][quantity]") is not None
        assert rows[2].find(data_qube_col="item_type").find(class_="qube-row-preset-value").words() == "Non-inventory part"
        assert json.loads(rows[2]["data-qube-values"]) == {"item_type": "item_non_inventory"}
        set_all = doc.find(data_qube_rows_set_all="action")
        assert [b["data-qube-set-all"] for b in set_all.find_all("button")] == ["create", "use"]

    def test_shows_an_enum_field_as_a_select_and_no_inline_script(self, http, account, invoice, run):
        shown = page(http, invoice, account)

        terms = parse(shown).find("select", name="data[terms]")
        assert [(o["value"], o.words()) for o in terms.find_all("option")] == [("", "Choose…"), ("net30", "Net 30")]
        assert "<script" not in shown  # the behaviour script is a file the layout includes

    def test_answers_with_each_rows_filled_asked_columns_by_row_key(self, http, account, invoice, run, client):
        form = {
            "choice": "proceed",
            "data[records][customer_ref][action]": "use",
            "data[records][customer_ref][list_id]": "80000001-1",
            "data[records][customer_ref][item_type]": "item_service",
            "data[records][invoice_line_add.0.item_ref][action]": "create",
            "data[records][invoice_line_add.0.item_ref][list_id]": "",
            "data[records][invoice_line_add.0.item_ref][item_type]": "item_inventory",
            "data[records][invoice_line_add.0.item_ref][income_account]": "8000000A-1",
            "data[records][invoice_line_add.0.item_ref][asset_account]": " 80000005-1 ",
            "data[records][invoice_line_add.0.item_ref][quantity]": "2",
            "data[records][invoice_line_add.1.item_ref][action]": "create",
            "data[records][invoice_line_add.1.item_ref][income_account]": "8000000A-1",
            "data[terms]": "net30",
        }

        response = http.post("/qube/questions/runs/%s" % run.id, form, account=account, headers={"Referer": "/invoices/%s" % invoice.id})

        assert response.status == 303
        assert client.called("answer") == [
            ("answer", (DECISIONS,), {"choice": "proceed", "data": {
                "records": {
                    "customer_ref": {"action": "use", "list_id": "80000001-1"},
                    "invoice_line_add.0.item_ref": {"action": "create", "item_type": "item_inventory", "income_account": "8000000A-1",
                                                    "asset_account": "80000005-1", "quantity": 2},
                    "invoice_line_add.1.item_ref": {"action": "create", "income_account": "8000000A-1"},
                },
                "terms": "net30",
            }})
        ]

    def test_searches_a_record_column_for_its_row(self, http, account, run, client):
        response = http.get("/qube/questions/runs/%s/search" % run.id, {"field": "records.list_id", "q": "lone", "row": "customer_ref"}, account=account)

        assert response.status == 200
        assert client.called("search") == [("search", (SEARCH,), {"field": "records.list_id", "q": "lone", "row": "customer_ref"})]

    def test_leaves_out_a_row_over_200_characters(self, http, account, run, client):
        http.get("/qube/questions/runs/%s/search" % run.id, {"field": "records.list_id", "q": "lone", "row": "r" * 201}, account=account)

        assert client.called("search")[0][2]["row"] is None


class TestReviewLinks:
    """qube_rails 0.3.1's spec/requests/review_links_spec.rb."""

    @pytest.fixture
    def connection(self, world, account):
        return world.connection(account)

    @pytest.fixture
    def customer(self, world, account):
        return world.customer(account, name="Riverbend Electric")

    def under_review(self, world, connection, record, qb_id="80000024-1760999990"):
        link = connection.link(record, qb_kind="customer", qb_id=qb_id, name="Riverbend Electric")
        return world.update(link, review_since=world.Run._kit_store.now(), review_name="Riverbend Plumbing")

    def shown(self, http, connection, account):
        return parse(http.get("/connections/%s" % connection.id, account=account).text).find(id="qube-review-links-%s" % connection.id)

    def settle(self, http, connection, link, how, account):
        return http.post("/quickbooks/connections/%s/links/%s/%s" % (connection.id, link.id, how), account=account,
                         headers={"Referer": "/account"})

    def test_lists_each_link_under_review_with_its_record_old_and_new_name_and_two_buttons(self, http, world, account, connection, customer):
        link = self.under_review(world, connection, customer)
        row = self.shown(http, connection, account).find(id="qube-review-link-%s" % link.id)

        text = row.find(class_="qube-review-link-text").words()
        assert "Riverbend Electric" in text and "Riverbend Plumbing" in text and "Customer" in text
        same, not_same = row.find("form", class_="qube-confirm-link-form"), row.find("form", class_="qube-reject-link-form")
        assert same["action"] == "/quickbooks/connections/%s/links/%s/confirm" % (connection.id, link.id)
        assert not_same["action"] == "/quickbooks/connections/%s/links/%s/reject" % (connection.id, link.id)
        assert (same.find("button").words(), not_same.find("button").words()) == ("Same record", "Not the same")

    def test_renders_nothing_with_no_link_under_review(self, http, world, account, connection, customer):
        connection.link(customer, qb_kind="customer", qb_id="80000024-1760999990", name="Riverbend Electric")
        assert self.shown(http, connection, account) is None

    def test_confirms_a_link_current_with_quickbooks_name_and_back_to_the_page(self, http, world, account, connection, customer):
        link = self.under_review(world, connection, customer)

        response = self.settle(http, connection, link, "confirm", account)

        assert (response.status, response.location) == (303, "/account")
        link = world.reload(link)
        assert (link.review_since, link.name, link.missing_since) == (None, "Riverbend Plumbing", None)
        assert connection.qb_id_for(customer, qb_kind="customer") == "80000024-1760999990"

    def test_rejects_a_link_kept_as_missing(self, http, world, account, connection, customer):
        link = self.under_review(world, connection, customer)

        response = self.settle(http, connection, link, "reject", account)

        assert response.status == 303
        link = world.reload(link)
        assert (link.review_since, link.name) == (None, "Riverbend Electric")
        assert link.missing_since is not None
        assert connection.qb_id_for(customer, qb_kind="customer") is None

    def test_goes_back_unchanged_for_a_link_settled_already(self, http, world, account, connection, customer):
        link = self.under_review(world, connection, customer)
        assert self.settle(http, connection, link, "confirm", account).status == 303

        response = self.settle(http, connection, link, "reject", account)  # a second click, another tab

        assert response.status == 303
        link = world.reload(link)
        assert (link.missing_since, link.review_since, link.name) == (None, None, "Riverbend Plumbing")

    @pytest.mark.parametrize("how", ["confirm", "reject"])
    def test_goes_back_unchanged_for_a_current_link(self, http, world, account, connection, customer, how):
        link = connection.link(customer, qb_kind="customer", qb_id="80000031-1", name="Current")

        assert self.settle(http, connection, link, how, account).status == 303

        link = world.reload(link)
        assert (link.missing_since, link.review_since, link.name, link.current()) == (None, None, "Current", True)

    def test_answers_404_for_another_accounts_connection_or_a_link_on_another_connection(self, http, world, account, connection, customer):
        other_account = world.account("Other")
        other = world.connection(other_account, qube_id="conn-q-2")
        theirs = self.under_review(world, other, world.customer(other_account, name="Theirs"))
        mine_elsewhere = world.connection(account, qube_id="conn-q-3")
        elsewhere = self.under_review(world, mine_elsewhere, customer, qb_id="80000030-1760999999")

        for how in ("confirm", "reject"):
            assert self.settle(http, other, theirs, how, account).status == 404
            assert self.settle(http, connection, elsewhere, how, account).status == 404
        assert world.reload(theirs).review_since is not None and world.reload(elsewhere).review_since is not None

    def test_is_behind_the_apps_sign_in_and_post_only(self, http, world, account, connection, customer):
        link = self.under_review(world, connection, customer)

        signed_out(http, http.post("/quickbooks/connections/%s/links/%s/confirm" % (connection.id, link.id)))
        assert http.get("/quickbooks/connections/%s/links/%s/confirm" % (connection.id, link.id), account=account).status in (404, 405)
        assert world.reload(link).review_since is not None
