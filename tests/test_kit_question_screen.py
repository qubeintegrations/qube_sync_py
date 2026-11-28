"""The question screen as qube_rails 0.3.0 draws it, through Django, Flask and FastAPI: offered
records, a decline and a search at once, a name clash's existing record first, one button row, a
refused answer kept, "(optional)", "Choose…" and a rows field's step words. They mirror qube_rails'
spec/requests/offered_records_spec.rb, question_partial_spec.rb, rows_question_spec.rb and
questions_spec.rb."""
import copy
import json
import time

import pytest

import qubesync.kit as kit
from html_tree import parse
from kit_support import DECISIONS, QUESTION, api_error, kit_reset  # noqa: F401
from kit_worlds import make_driver
from qubesync.kit import _storyboard as storyboard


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
def invoice(world, account):
    return world.invoice(account)


@pytest.fixture
def client():
    return kit.settings().client


def sample(key):
    return dict(copy.deepcopy(storyboard.find(key).sample["prompt"]), token="tok")


def asking(world, invoice, account, question):
    """A run of invoice asking question, on the account's one connection, newer than any before."""
    made = world.all(world.Connection)
    connection = made[0] if made else world.connection(account)
    run = world.run(invoice, connection, state="awaiting_input", question=question, links={"decisions": DECISIONS, "search": "s"})
    for older in world.all(world.Run):
        if older.id != run.id:
            world.ago(older, 3600)
    return run


def page(http, invoice, account):
    response = http.get("/invoices/%s" % invoice.id, account=account)
    assert response.status == 200
    return parse(response.text)


def answer(http, run, invoice, account, data):
    return http.post("/qube/questions/runs/%s" % run.id, data, account=account, headers={"Referer": "/invoices/%s" % invoice.id})


def hidden(node):
    while node is not None:
        if node.get("hidden") is not None:
            return True
        node = node.parent
    return False


def children(node):
    return [child for child in node.children if hasattr(child, "tag")]


class TestOfferedRecords:
    def test_shows_a_near_matchs_record_and_add_as_new_as_rows_of_equal_weight_the_search_box_under_them(self, http, world, account, invoice):
        asking(world, invoice, account, sample("near_match"))
        shown = page(http, invoice, account)
        choices = shown.find(class_="qube-choices")

        assert [(c.tag, c["class"]) for c in children(choices)] == [
            ("div", "qube-picks"), ("form", "qube-choice qube-search-inline"), ("div", "qube-choice-footer"),
        ]
        rows = [f for f in choices.find(class_="qube-picks", role="list").find_all("form", data_qube_choice_kind="pick")]
        assert [(f["data-qube-choice"], f["data-qube-choice-role"], f.get("hidden") is not None) for f in rows] == [
            ("use:1", "pick", False), ("use", "search", True), ("none", "decline", False),
        ]
        decline = rows[-1]
        assert decline.find(class_="qube-pick-label").words() == "Riverbend"
        assert decline.find(class_="qube-pick-line").words() == "new customer in QuickBooks"
        assert decline.find(class_="qube-pick-action").words() == "Add as new"
        assert {b["data-qube-button"] for b in shown.find(class_="qube-picks").find_all(data_qube_button=True)} == {"secondary"}
        assert shown.find_all(data_qube_button="primary") == []

        # The search: its box alone, "Search QuickBooks…", not required, no submit
        search = choices.find("form", class_="qube-search-inline", data_qube_choice="use", data_qube_choice_role="search")
        box = search.find("input", data_qube_search_input=True)
        assert (box["placeholder"], box.get("required")) == ("Search QuickBooks…", None)
        assert search.find("button") is None
        assert [f["data-qube-choice"] for f in choices.find(class_="qube-choice-footer").find_all("form")] == ["cancel"]
        assert shown.find(class_="qube-choice-divider") is None

    def test_renders_the_row_a_pick_in_the_search_box_fills_posting_the_searchs_choice_with_the_match(self, http, world, account, invoice):
        run = asking(world, invoice, account, sample("near_match"))
        slot = page(http, invoice, account).find(class_="qube-picks").find("form", data_qube_choice="use", data_qube_choice_kind="pick")

        assert slot.get("hidden") is not None
        assert slot["action"] == "/qube/questions/runs/%s" % run.id
        assert [(i["name"], i.get("value")) for i in slot.find_all("input", type="hidden") if "csrf" not in i["name"]] == [
            ("choice", "use"), ("data[list_id]", ""),
        ]
        assert slot.find("div", class_="qube-pick").find(class_="qube-pick-detail") is not None
        assert slot.find(class_="qube-pick-action", data_qube_button="secondary").words() == "Use this one"

    def test_answers_with_the_match_the_row_holds_as_the_searchs_choice(self, http, world, account, invoice, client):
        run = asking(world, invoice, account, sample("near_match"))

        answer(http, run, invoice, account, {"choice": "use", "data[list_id]": "80000002"})

        assert client.called("answer")[0][2] == {"choice": "use", "data": {"list_id": "80000002"}}

    def test_marks_the_search_box_after_quickbooks_sync_refused_the_searchs_answer(self, http, world, account, invoice, client):
        run = asking(world, invoice, account, sample("near_match"))
        client.raises["answer"] = api_error(422, {"detail": "that customer is inactive"})

        answer(http, run, invoice, account, {"choice": "use", "data[list_id]": "80000001"})
        shown = page(http, invoice, account)

        assert "that customer is inactive" in shown.find("section", class_="qube-question").find(class_="qube-error", role="alert").words()
        assert shown.find("form", class_="qube-search-inline").find(data_qube_search_input=True)["aria-invalid"] == "true"

    def test_keeps_the_first_offered_record_the_main_action_without_a_decline(self, http, world, account, invoice):
        asking(world, invoice, account, sample("record_search"))
        shown = page(http, invoice, account)

        assert [f["data-qube-choice"] for f in children(shown.find(class_="qube-picks"))] == ["use:1", "use:2", "use:3", "use"]
        assert [b.ancestor(data_qube_choice=True)["data-qube-choice"] for b in shown.find_all(data_qube_button="primary")] == ["use:1"]
        assert shown.find("form", class_="qube-search-inline", data_qube_choice="use") is not None
        assert [f["data-qube-choice"] for f in shown.find(class_="qube-choice-footer").find_all("form")] == ["cancel"]

    def test_puts_a_decline_with_no_row_of_its_own_just_under_the_offered_records(self, http, world, account, invoice):
        asking(world, invoice, account, sample("choose"))
        shown = page(http, invoice, account)

        alongside = shown.find(class_="qube-choice-alongside")
        assert [(f["data-qube-choice"], f.find("button")["data-qube-button"]) for f in children(alongside)] == [("none", "secondary")]
        assert [f["data-qube-choice"] for f in shown.find(class_="qube-choice-footer").find_all("form")] == ["cancel"]
        assert shown.find_all(data_qube_button="primary") == []

    def test_without_the_script_shows_the_offered_records_the_decline_and_cancel_as_forms_that_post(self, http, world, account, invoice):
        asking(world, invoice, account, sample("near_match"))
        shown = page(http, invoice, account)

        picks = [f["data-qube-choice"] for f in shown.find(class_="qube-picks").find_all("form") if not hidden(f)]
        assert picks == ["use:1", "none"]
        footer = [(f["data-qube-choice"], f["method"]) for f in shown.find(class_="qube-choice-footer").find_all("form") if not hidden(f)]
        assert footer == [("cancel", "post")]

    def test_leads_a_name_clash_with_the_existing_record_the_rename_behind_a_disclosure(self, http, world, account, invoice):
        asking(world, invoice, account, sample("name_clash"))
        shown = page(http, invoice, account)
        row = shown.find(class_="qube-picks").find("form", data_qube_choice="use_existing")

        assert row.find(class_="qube-pick-label").words() == "RIVERBEND ELECTRIC"
        assert len(row.find(class_="qube-pick-line").find_all(class_="qube-detail-part")) == 3
        assert [f.words() for f in row.find(class_="qube-pick-facts").find_all(class_="qube-pick-fact-label")] == ["Company", "Balance", "Added"]
        assert row.find(class_="qube-pick-fact").words() == "Company Riverbend Electric LLC"
        assert row.find(class_="qube-pick-description") is None
        assert row.find(class_="qube-pick-action", data_qube_button="primary").words() == "Use existing"
        assert shown.find(class_="qube-choice-divider") is None

        disclosure = shown.find("details", class_="qube-choice-disclosure", data_qube_disclosure=True)
        assert disclosure.get("open") is None
        assert disclosure.find("summary", data_qube_button="ghost").words() == "or add it under another name…"
        assert disclosure.find("form", data_qube_choice="rename").find("button", type="submit", data_qube_button="primary") is not None
        assert [f["data-qube-choice"] for f in shown.find(class_="qube-choice-footer").find_all("form")] == ["cancel"]

    def test_opens_the_name_clashs_rename_on_what_was_typed_when_quickbooks_sync_refused_it(self, http, world, account, invoice, client):
        run = asking(world, invoice, account, sample("name_clash"))
        client.raises["answer"] = api_error(422, {"detail": "that name is taken"})

        answer(http, run, invoice, account, {"choice": "rename", "data[name]": "Riverbend"})
        disclosure = page(http, invoice, account).find("details", class_="qube-choice-disclosure")

        assert disclosure.get("open") is not None
        assert disclosure.find("input", value="Riverbend") is not None

    def test_leaves_a_question_without_offered_records_or_a_promoted_row_as_it_was(self, http, world, account, invoice):
        prompt = sample("near_match")
        no_roles = dict(prompt, choices=[{k: v for k, v in c.items() if k != "role"} for c in prompt["choices"]])

        for question in (sample("enum_select"), sample("refusal"), no_roles):
            asking(world, invoice, account, question)
            shown = page(http, invoice, account)

            for cls in ("qube-search-inline", "qube-choice-alongside", "qube-choice-disclosure"):
                assert shown.find(class_=cls) is None, cls
            inside = [n for n in shown.find(class_="qube-choices").find_all() if n.get("hidden") is not None]
            assert [n for n in inside if not (n.tag == "form" and n.get("data-qube-choice-kind") == "exit")] == []


class TestQuestionPartial:
    def test_an_offered_records_button_is_its_only_target_described_by_its_name(self, http, world, account, invoice):
        asking(world, invoice, account, sample("near_match"))
        shown = page(http, invoice, account)
        first = shown.find(class_="qube-picks").find("form")

        assert [b["class"].split()[0] for b in first.find_all("button")] == ["qube-pick-action"]
        button = first.find("div", class_="qube-pick").find("button", type="submit", data_qube_offered=True)
        assert shown.find(id=button["aria-describedby"]).words() == "Riverbend Electric"
        assert shown.find("form", class_="qube-search-inline", data_qube_needs_script=True).get("hidden") is not None

    def test_starts_a_select_on_choose_and_gives_a_search_box_its_words_for_a_question_that_changed(self, http, world, account, invoice):
        asking(world, invoice, account, sample("enum_select"))
        first = page(http, invoice, account).find("select", class_="qube-select").find("option")
        assert (first["value"], first.words()) == ("", "Choose…")

        asking(world, invoice, account, sample("near_match"))
        search = page(http, invoice, account).find(data_qube_search=True)
        assert search["data-qube-text-search-changed"] == "This question has changed. Reload the page to see the latest."

    def test_puts_a_lone_forms_submit_and_the_exits_in_one_row(self, http, world, account, invoice):
        prompt = sample("refusal")
        prompt["choices"].append({"id": "skip", "label": "Skip it", "fields": [], "role": "decline"})
        asking(world, invoice, account, prompt)
        shown = page(http, invoice, account)
        row = shown.find("form", data_qube_choice="rename").find(class_="qube-choice-actions")

        cancel = row.find(class_="qube-choice-actions-start").find("button", data_qube_exit="cancel")
        assert cancel["form"] == shown.find("form", data_qube_choice="cancel")["id"]
        assert cancel["data-qube-button"] == "ghost"
        ends = [(b.get("data-qube-exit"), b.get("form"), b.words()) for b in row.find(class_="qube-choice-actions-end").find_all("button")]
        assert ends == [("skip", shown.find("form", data_qube_choice="skip")["id"], "Skip it"), (None, None, "Add it under another name")]
        for exit_id in ("cancel", "skip"):
            form = shown.find("form", data_qube_choice=exit_id)
            assert form.get("hidden") is not None and form.find("button") is None
        assert shown.find(class_="qube-choice-footer") is None

    def test_keeps_the_exits_in_their_own_row_when_there_are_picks_or_an_exit_has_a_description(self, http, world, account, invoice):
        asking(world, invoice, account, sample("choose"))
        shown = page(http, invoice, account)
        assert shown.find(class_="qube-choice-footer-start").find("form", data_qube_choice="cancel").find("button") is not None
        assert shown.find(class_="qube-choice-alongside").find("form", data_qube_choice="none").find("button") is not None
        assert shown.find(data_qube_exit=True) is None

        prompt = sample("name_clash")
        prompt["choices"] = [prompt["choices"][1], dict(prompt["choices"][2], description="Stop here.")]
        asking(world, invoice, account, prompt)
        footer = page(http, invoice, account).find(class_="qube-choice-footer-start")
        assert footer.find("form", data_qube_choice="cancel").find(class_="qube-choice-description").words() == "Stop here."

    def test_says_optional_after_the_label_of_a_field_that_isnt_required(self, http, world, account, invoice):
        prompt = sample("number_boolean")
        prompt["choices"][0]["fields"] = [
            {"name": "name", "type": "string", "label": "Name", "required": True},
            {"name": "note", "type": "string", "label": "Note"},
            {"name": "flag", "type": "boolean", "label": "Taxable"},
        ]
        asking(world, invoice, account, prompt)
        form = page(http, invoice, account).find("form", data_qube_choice="adjust")

        labels = {}
        for label in form.find_all("label", class_="qube-label"):
            optional = label.find(class_="qube-optional")
            labels[label["for"].split("-")[-1]] = optional.words() if optional else None
        assert labels == {"name": None, "note": "(optional)", "flag": None}

    def test_hides_a_rows_field_and_its_submit_until_the_script_shows_them_and_says_why_without_it(self, http, world, account, invoice):
        asking(world, invoice, account, sample("rows"))
        form = page(http, invoice, account).find("form", data_qube_choice="proceed")

        assert form.find(data_qube_rows=True, data_qube_needs_script=True, hidden=True) is not None
        submit = [b for b in form.find_all("button", type="submit") if b.get("form") is None][0]
        assert submit.get("hidden") is not None and submit.get("data-qube-needs-script") is not None
        assert "needs JavaScript" in form.find("noscript").words()
        assert form.find("button", data_qube_exit="cancel").get("hidden") is None  # cancel works without it
        assert form.find_all(class_="qube-optional") == []


class TestRowsQuestion:
    def test_gives_the_script_its_step_words_and_button_classes(self, http, world, account, invoice):
        kit.configure(ui_classes={"button": "btn btn-primary", "button_secondary": "btn btn-outline"})
        asking(world, invoice, account, sample("rows"))
        field = page(http, invoice, account).find(data_qube_rows=True)

        assert [r for r in field.find_all(data_qube_row=True) if r.get("hidden") is not None] == []
        assert field.find(data_qube_step_line=True) is None and field.find(data_qube_step_nav=True) is None
        assert field["data-qube-text-step"] == "%{position} of %{count}"
        assert (field["data-qube-text-back"], field["data-qube-text-next"]) == ("Back", "Next")
        assert field["data-qube-button-class"] == "qube-choice-button btn btn-primary"
        assert field["data-qube-button-secondary-class"] == "qube-choice-button btn btn-outline"
        assert field["data-qube-text-use-for-all-one"] == "Use for the other record too"
        assert field["data-qube-text-use-for-all-other"] == "Use for the other %{count} records too"
        assert field["data-qube-text-used-for-all-one"] == "Also filled in on the other record."
        assert field["data-qube-text-used-for-all-other"] == "Also filled in on the other %{count} records."

    def test_starts_a_column_at_its_default(self, http, world, account, invoice):
        asking(world, invoice, account, sample("missing_record"))
        shown = page(http, invoice, account)

        assert shown.find("input", class_="qube-segment-input", value="create", checked=True) is not None
        assert shown.find("input", class_="qube-segment-input", value="use", checked=True) is None


class TestRefusedAnswer:
    @pytest.fixture
    def run(self, world, account, invoice):
        return world.run(invoice, world.connection(account), revision=6, question=QUESTION, links={"decisions": DECISIONS, "search": "s"})

    def test_keeps_the_question_and_says_why_in_it_with_what_was_typed(self, http, world, account, invoice, run, client):
        client.raises["answer"] = api_error(422, {"detail": "count must be a whole number"})

        answer(http, run, invoice, account, {"choice": "add", "data[name]": "Lone Star", "data[count]": "3.5", "data[taxable]": "true", "data[note]": ""})
        shown = page(http, invoice, account)

        error = shown.find("section", class_="qube-question").find(class_="qube-error", role="alert")
        assert error.words() == "That answer couldn't be used: count must be a whole number"
        assert len(shown.find_all(class_="qube-error")) == 1  # not above the status as well
        form = shown.find("form", data_qube_choice="add")
        assert form.find("input", name="data[name]")["value"] == "Lone Star"
        assert form.find("input", name="data[count]")["value"] == "3.5"
        assert form.find("input", name="data[taxable]").get("checked") is not None
        assert form.find("input", name="data[note]").get("value") is None
        fields = [i for i in form.find_all("input") if i.get("name", "").startswith("data[")]
        assert {f["aria-invalid"] for f in fields} == {"true"}
        assert {f["aria-describedby"] for f in fields} == {error["id"]}
        assert [n for n in shown.find_all(aria_invalid=True) if n.ancestor(data_qube_choice="add") is None] == []
        assert page(http, invoice, account).find(class_="qube-error") is None  # once

    def test_keeps_nothing_typed_that_wouldnt_fit_a_cookie_session(self, http, world, account, invoice, run, client):
        client.raises["answer"] = api_error(422, {"detail": "too long"})

        answer(http, run, invoice, account, {"choice": "add", "data[name]": "x" * 2000})
        shown = page(http, invoice, account)

        assert "too long" in shown.find("section", class_="qube-question").find(class_="qube-error").words()
        assert shown.find("input", name="data[name]").get("value") is None

    def test_shows_a_refusal_only_on_the_question_it_was_for(self, http, world, account, invoice, run, client):
        client.raises["answer"] = api_error(422, {"detail": "count must be a whole number"})
        answer(http, run, invoice, account, {"choice": "add", "data[name]": "Lone Star"})
        world.update(run, question=dict(QUESTION, token="tok-2"))

        shown = page(http, invoice, account)
        assert shown.find(class_="qube-error") is None
        assert shown.find("input", name="data[name]").get("value") is None


def test_back_with_refusal_keeps_only_simple_fields_within_the_limit():
    question = {"token": "tok", "choices": []}
    picked = {"id": "add", "fields": [
        {"name": "name", "type": "string"}, {"name": "list_id", "type": "record"}, {"name": "count", "type": "number"},
    ]}
    reply = kit.back_with_refusal(question, picked, {"data[name]": "Lone Star", "data[list_id]": "8000", "data[count]": ""}, "No.")

    assert isinstance(reply.refusal.pop("at"), int)  # a stale one is dropped
    assert reply.refusal == {"token": "tok", "choice": "add", "message": "No.", "values": {"name": "Lone Star"}}
    assert (reply.status, reply.error, reply.fallback.status) == (303, "No.", 422)
    assert json.loads(json.dumps(reply.refusal)) == reply.refusal  # it fits a JSON session


class TestRefusalKeeping:
    def test_a_refusal_waits_for_the_question_it_was_for_on_a_page_with_another(self, world, account):
        connection = world.connection(account) if not world.all(world.Connection) else world.all(world.Connection)[0]
        first, second = world.invoice(account, number="1"), world.invoice(account, number="2")
        world.run(first, connection, question=dict(QUESTION, token="other"), links={"decisions": DECISIONS})
        world.run(second, connection, question=QUESTION, links={"decisions": DECISIONS})
        session = {kit.REFUSAL_KEY: {"token": "tok", "choice": "add", "message": "No.", "values": {"name": "x"}, "at": int(time.time())}}

        shown = kit.question_context_kept(first, "create_invoice", lambda run: "/q", session=session)
        assert shown["question"].error is None and kit.REFUSAL_KEY in session  # another question: left alone

        shown = kit.question_context_kept(second, "create_invoice", lambda run: "/q", session=session)
        assert shown["question"].error == "No." and kit.REFUSAL_KEY not in session  # its own: taken

    def test_drops_a_refusal_no_page_showed_in_time(self, world, account, invoice):
        world.run(invoice, world.connection(account), question=QUESTION, links={"decisions": DECISIONS})
        session = {kit.REFUSAL_KEY: {"token": "tok", "choice": "add", "message": "No.", "values": {}, "at": int(time.time()) - 3600}}

        shown = kit.question_context_kept(invoice, "create_invoice", lambda run: "/q", session=session)
        assert shown["question"].error is None and kit.REFUSAL_KEY not in session


class TestFastAPIRefusalCookie:
    @pytest.fixture
    def app(self, kit_reset):
        return make_driver("fastapi")

    def test_is_http_only_and_ignored_when_tampered_with(self, http, world, account, invoice, client):
        run = world.run(invoice, world.connection(account), question=QUESTION, links={"decisions": DECISIONS})
        client.raises["answer"] = api_error(422, {"detail": "bad"})

        response = answer(http, run, invoice, account, {"choice": "add", "data[name]": "Lone Star"})
        cookie = response.headers["set-cookie"]
        assert cookie.startswith(kit.REFUSAL_KEY + "=") and "httponly" in cookie.lower()

        signed = http.client.cookies.get(kit.REFUSAL_KEY)
        tampered = signed.replace("Lone%20Star", "Evil")
        assert tampered != signed
        http.client.cookies.clear()
        http.client.cookies.set(kit.REFUSAL_KEY, tampered)
        assert page(http, invoice, account).find(class_="qube-error") is None
        http.client.cookies.clear()
        http.client.cookies.set(kit.REFUSAL_KEY, signed)
        assert page(http, invoice, account).find(class_="qube-error").words() == "That answer couldn't be used: bad"
        assert page(http, invoice, account).find(class_="qube-error") is None  # once
