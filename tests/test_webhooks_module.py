"""qubesync.webhooks against the server's test vectors (tests/fixtures/test_vectors.json,
written by `mix webhook_vectors.gen` in qube; don't edit it by hand)."""
import ast
import dataclasses
import datetime
import json
import threading
from pathlib import Path

import pytest

from qubesync import QubeSyncError, SignatureError, webhooks

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "test_vectors.json").read_text(encoding="utf-8"))
T = VECTORS["timestamp"]
SECRETS = VECTORS["secrets"]
SIGNATURES = VECTORS["signatures"]
EVENTS = VECTORS["events"]
VALID = SIGNATURES[0]


def _case_id(case):
    return case["name"]


@pytest.mark.parametrize("case", SIGNATURES, ids=_case_id)
def test_signature_vector(case):
    def run():
        return webhooks.verify(
            case["body"], case["header"], case["secrets"], tolerance=case["tolerance"], now=case["now"]
        )

    if case["valid"]:
        assert run().to_dict() == json.loads(case["body"])
        # Bytes verify the same as str.
        assert webhooks.verify(
            case["body"].encode("utf-8"), case["header"], case["secrets"],
            tolerance=case["tolerance"], now=case["now"],
        ).body == json.loads(case["body"])
    else:
        with pytest.raises(SignatureError) as info:
            run()
        assert info.value.reason == case["reason"]
        assert case["reason"] in str(info.value)


@pytest.mark.parametrize("case", EVENTS, ids=_case_id)
def test_event_vector(case):
    for event in (
        webhooks.verify(case["body"], case["header"], [SECRETS[0]], now=T),
        webhooks.parse(case["body"]),
    ):
        for field, expected in case["expect"].items():
            assert getattr(event, field) == expected, field
        assert event.body == json.loads(case["body"])
        assert event.to_dict() == json.loads(case["body"])


def by_type(name):
    return [webhooks.parse(case["body"]) for case in EVENTS if case["expect"]["type"] == name]


def test_secrets_as_a_single_string():
    event = webhooks.verify(VALID["body"], VALID["header"], SECRETS[0], now=T)
    assert event.type == "request"


def test_secrets_as_bytes():
    assert webhooks.verify(VALID["body"], VALID["header"], [SECRETS[0].encode()], now=T).type == "request"


def test_an_empty_secrets_list_is_a_programming_error():
    with pytest.raises(ValueError) as info:
        webhooks.verify(VALID["body"], VALID["header"], [], now=T)
    assert not isinstance(info.value, SignatureError)
    with pytest.raises(ValueError):
        webhooks.verify(VALID["body"], VALID["header"], None, now=T)


def test_argument_errors_come_before_a_missing_header():
    with pytest.raises(ValueError):
        webhooks.verify(VALID["body"], None, [], now=T)


@pytest.mark.parametrize("parsed", [json.loads(VALID["body"]), [1, 2]])
def test_a_parsed_body_is_refused(parsed):
    with pytest.raises(TypeError, match="raw request body"):
        webhooks.verify(parsed, VALID["header"], SECRETS, now=T)


def test_other_body_types_are_refused():
    with pytest.raises(TypeError):
        webhooks.verify(None, VALID["header"], SECRETS, now=T)


def test_now_as_an_aware_datetime():
    at = datetime.datetime.fromtimestamp(T, tz=datetime.timezone.utc)
    assert webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=at).type == "request"
    late = at + datetime.timedelta(seconds=301)
    with pytest.raises(SignatureError) as info:
        webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=late)
    assert info.value.reason == "stale"


def test_now_as_a_naive_datetime_is_utc():
    at = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=T + 300)
    assert webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=at).type == "request"


def test_now_as_a_float():
    assert webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=T + 300.9).type == "request"


def test_now_defaults_to_the_clock(monkeypatch):
    monkeypatch.setattr(webhooks.time, "time", lambda: float(T + 10))
    assert webhooks.verify(VALID["body"], VALID["header"], SECRETS).type == "request"
    monkeypatch.setattr(webhooks.time, "time", lambda: float(T + 301))
    with pytest.raises(SignatureError):
        webhooks.verify(VALID["body"], VALID["header"], SECRETS)


def test_stale_message_says_how_old_or_how_far_ahead():
    with pytest.raises(SignatureError, match="301 seconds old"):
        webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=T + 301)
    with pytest.raises(SignatureError, match="400 seconds in the future"):
        webhooks.verify(VALID["body"], VALID["header"], SECRETS, now=T - 400)


def test_a_whitespace_header_is_missing():
    with pytest.raises(SignatureError) as info:
        webhooks.verify(VALID["body"], "  ", SECRETS, now=T)
    assert info.value.reason == "missing"


def test_signature_error_is_a_qubesync_error():
    assert issubclass(SignatureError, QubeSyncError)
    assert webhooks.SignatureError is SignatureError


@pytest.mark.parametrize("case", [c for c in SIGNATURES if not c["valid"]], ids=_case_id)
def test_error_messages_hold_no_secret_signature_or_body(case):
    with pytest.raises(SignatureError) as info:
        webhooks.verify(case["body"], case["header"], case["secrets"], tolerance=case["tolerance"], now=case["now"])
    message = str(info.value)
    for secret in SECRETS + case["secrets"]:
        assert secret not in message
    for part in (case["header"] or "").split(","):
        value = part.strip().partition("=")[2]
        if len(value) > 4:
            assert value not in message
    assert case["body"] not in message
    assert "Northwind" not in message


def test_newer_than():
    for event in by_type("workflow_run") + by_type("connection"):
        rev = event.revision
        assert event.newer_than(None) is True
        assert event.newer_than(rev - 1) is True
        assert event.newer_than(rev) is False
        assert event.newer_than(rev + 1) is False


def test_newer_than_without_a_revision_is_false_once_one_is_stored():
    event = webhooks.parse('{"event":"connection.connected"}')
    assert event.newer_than(None) is True
    assert event.newer_than(1) is False


def test_notifications_have_no_newer_than():
    (notification,) = by_type("notification")
    assert not hasattr(notification, "newer_than")
    assert notification.revision == 5


@pytest.mark.parametrize(
    "event,type_name",
    [
        ('{"page_request_id":"p"}', "request"),
        ('{"event":"workflow_run.completed"}', "workflow_run"),
        ('{"event":"workflow_run.notification"}', "notification"),
        ('{"event":"connection.connected"}', "connection"),
        ('{"event":"name_index.ready"}', "name_index"),
        ("{}", "unknown"),
    ],
)
def test_missing_keys_read_as_none(event, type_name):
    parsed = webhooks.parse(event)
    assert parsed.type == type_name
    names = [n for n in dir(type(parsed)) if isinstance(getattr(type(parsed), n), property)]
    for name in names:
        value = getattr(parsed, name)
        if name in ("type", "event", "dedupe_key", "page_request_id"):
            continue
        if name in ("perhaps_applied", "response_xml_omitted", "setup_cancelled", "stalled", "resumed", "company_file_changed"):
            assert value is False, name
            continue
        if name == "connected":
            assert value is True, name
            continue
        assert value is None, name
    assert parsed.get("nothing") is None
    if type_name == "request":
        assert parsed.dedupe_key == "p:"
    else:
        assert parsed.dedupe_key is None


def test_an_unknown_event_is_never_refused():
    (unknown,) = by_type("unknown")
    assert unknown.event == "invoice.paid_somewhere_new"
    assert unknown.get("something_new") == {"nested": [1, 2, 3]}
    assert unknown.app_id == "0196a1c0-0000-7000-8000-00000000a001"
    assert unknown.sandbox is True
    assert webhooks.parse('{"event":"workflow_run.paused"}').type == "unknown"
    assert webhooks.parse('{"event":42}').type == "unknown"


def test_typed_accessors():
    (request,) = [e for e in by_type("request") if e.page == 2]
    assert request.iteration_state == "continue"
    assert request.page_request_id == "0196a1c0-0000-7000-8000-00000000e002"
    assert request.response_json["status"] == "success"

    awaiting = [e for e in by_type("workflow_run") if e.event == "workflow_run.awaiting_input"][0]
    assert awaiting.run_state == "awaiting_input"
    assert awaiting.prompt["token"] == "Vq3kT9xRb2LmW8sZ"
    assert awaiting.links["ui"].startswith("https://")
    assert awaiting.connection_id.endswith("c001")

    (notification,) = by_type("notification")
    assert notification.name == "page"
    assert notification.seq == 1
    assert notification.from_["workflow"] == "stream_query"
    assert notification.data["records"][0]["full_name"] == "Acme Co"

    stalled = [e for e in by_type("connection") if e.event == "connection.stalled"][0]
    assert stalled.connection_id == "0196a1c0-0000-7000-8000-00000000c001"
    assert stalled.stall_reason == "not_checking_in"

    ready = [e for e in by_type("name_index") if e.event == "name_index.ready"][0]
    assert ready.name_index["records"] == 1240
    assert ready.timestamp == T


def test_a_connection_event_says_which_it_is():
    (case,) = [c for c in EVENTS if c["name"] == "connection.company_file_changed"]
    event = webhooks.parse(case["body"])
    assert event.type == "connection"
    assert event.connection_id == "0196a1c0-0000-7000-8000-00000000c001"
    assert event.revision == 5
    assert event.company_file_changed
    assert not event.connected

    for name in ("connected", "setup_cancelled", "stalled", "resumed"):
        other = webhooks.parse('{"event":"connection.%s"}' % name)
        assert getattr(other, name)
        assert not other.company_file_changed


def test_every_workflow_run_event_and_notification_has_a_headline():
    cases = [c for c in EVENTS if c["name"].startswith("workflow_run.")]
    assert len(cases) == 5
    for case in cases:
        event = webhooks.parse(case["body"])
        assert isinstance(event.headline, str), case["name"]
        assert event.headline == json.loads(case["body"])["headline"], case["name"]
    (notification,) = by_type("notification")
    assert notification.headline == "pull_changes sent page."


def test_headline_is_none_when_absent():
    assert webhooks.parse({"event": "workflow_run.completed"}).headline is None
    assert webhooks.parse({"event": "workflow_run.notification"}).headline is None


def test_workflow_id():
    for event in by_type("workflow_run"):
        assert event.workflow_id == "0196a1c0-0000-7000-8000-00000000f0a1"
    assert webhooks.parse({"event": "workflow_run.completed"}).workflow_id is None


def _failed(error):
    return webhooks.parse({"event": "workflow_run.failed", "error": error})


def test_a_failed_runs_error_is_a_workflow_run_error():
    failed = next(e for e in by_type("workflow_run") if e.event == "workflow_run.failed")
    error = failed.error
    assert isinstance(error, webhooks.WorkflowRunError)
    assert error.message.startswith("Five renames were tried")
    assert (error.code, error.type, error.quickbooks_message, error.hint) == (None, None, None, None)
    assert error.to_dict() == failed.get("error")
    assert str(error) == error.message
    assert failed.body["error"] == failed.get("error")


def test_error_reads_quickbooks_code_type_text_and_hint():
    raw = {
        "code": 3100,
        "type": "name_in_use",
        "message": "That name is already in use.",
        "quickbooks_message": 'The name "Riverbend" of the list element is already in use.',
        "hint": "Pick another name.",
    }
    error = _failed(raw).error
    assert error == webhooks.WorkflowRunError(**raw)
    assert (error.code, error.type, error.hint) == (3100, "name_in_use", "Pick another name.")
    assert "already in use" in error.quickbooks_message
    assert error.to_dict() == raw
    assert list(error.to_dict()) == ["code", "type", "message", "quickbooks_message", "hint"]


def test_error_serializes_with_every_field():
    error = _failed({"code": 3100, "type": "name_in_use", "message": "In use.", "hint": "Rename it."}).error
    wire = {"code": 3100, "type": "name_in_use", "message": "In use.", "quickbooks_message": None, "hint": "Rename it."}
    assert json.loads(json.dumps(dataclasses.asdict(error))) == wire
    assert json.loads(json.dumps(error.to_dict())) == wire
    assert webhooks.WorkflowRunError(**json.loads(json.dumps(error.to_dict()))) == error


def test_an_older_servers_str_error_reads_as_one_with_only_a_message():
    error = _failed("Riverbend failed").error
    assert error == webhooks.WorkflowRunError(message="Riverbend failed")
    assert (error.code, error.type, error.quickbooks_message, error.hint) == (None, None, None, None)
    assert str(error) == "Riverbend failed"
    assert _failed("Riverbend failed").get("error") == "Riverbend failed"


def test_error_is_none_when_absent_or_neither_a_dict_nor_a_str():
    assert webhooks.parse({"event": "workflow_run.completed"}).error is None
    assert _failed(None).error is None
    assert _failed(42).error is None
    assert _failed(42).get("error") == 42
    assert _failed(["a"]).error is None


def test_a_workflow_run_error_reads_a_field_by_name():
    error = _failed({"code": 3100, "type": "name_in_use", "message": "In use."}).error
    assert error["message"] == "In use."
    assert error["code"] == 3100
    assert error["hint"] is None
    assert error["anything"] is None
    assert error["__class__"] is None
    assert error[0] is None
    assert error[None] is None
    assert _failed("Riverbend failed").error["message"] == "Riverbend failed"


def test_a_workflow_run_error_iterates_like_the_dict():
    error = _failed({"code": 3100, "type": "name_in_use", "message": "In use."}).error
    results = []
    # Without __iter__, `in` and list() fall back to error[0], error[1], ... and never end.
    worker = threading.Thread(
        target=lambda: results.append((list(error), "message" in error, "x" in error, 0 in error, dict(error))),
        daemon=True,
    )
    worker.start()
    worker.join(5)
    assert results, "iterating a WorkflowRunError didn't finish"
    names, has_message, has_x, has_zero, as_dict = results[0]
    assert names == ["code", "type", "message", "quickbooks_message", "hint"]
    assert (has_message, has_x, has_zero) == (True, False, False)
    assert as_dict == error.to_dict()
    assert list(error.keys()) == names


def test_a_workflow_run_error_is_frozen():
    error = webhooks.WorkflowRunError(message="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        error.message = "y"  # type: ignore[misc]
    assert str(webhooks.WorkflowRunError()) == ""


def test_parse_refuses_a_body_that_is_not_an_object():
    with pytest.raises(ValueError):
        webhooks.parse("[1, 2]")
    with pytest.raises(ValueError):
        webhooks.parse("not json")


def test_repr_holds_no_body():
    event = webhooks.parse(VALID["body"])
    assert "Northwind" not in repr(event)


def test_the_module_needs_only_the_standard_library():
    source = Path(webhooks.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add(node.module.split(".")[0])
    assert imported <= {"dataclasses", "datetime", "hashlib", "hmac", "json", "re", "time", "typing"}


def _request(state, error_type=None):
    body = {"id": "q1", "page_request_id": "q1", "state": state}
    if error_type:
        body["error"] = {"error_type": error_type, "user_message": "Check QuickBooks."}
    return webhooks.parse(body)


def test_perhaps_applied_for_timed_out_and_an_outcome_unknown_or_response_too_large_error():
    assert _request("timed_out", "timed_out").perhaps_applied
    assert _request("timed_out").perhaps_applied
    assert _request("error", "outcome_unknown").perhaps_applied
    assert _request("error", "outcome_unknown").error_type == "outcome_unknown"
    assert _request("error", "response_too_large").perhaps_applied


def test_perhaps_applied_is_false_for_other_errors_and_answers():
    assert not _request("error", "quickbooks_business_error").perhaps_applied
    assert not _request("error", "xml_error").perhaps_applied
    assert not _request("discarded", "discarded").perhaps_applied
    assert not _request("discarded").perhaps_applied
    assert not _request("error", "unexpected_error").perhaps_applied
    assert not _request("retryable", "retryable").perhaps_applied
    assert not _request("response_received").perhaps_applied
    assert _request("response_received").error_type is None
    assert webhooks.parse({"page_request_id": "q1", "error": "text"}).error_type is None


def test_an_answer_over_1_mb_comes_without_response_xml():
    case = next(c for c in EVENTS if c["name"].startswith("request: an answer too large"))
    event = webhooks.verify(case["body"], case["header"], [SECRETS[0]], now=T)
    assert event.response_xml_omitted is True
    assert event.response_xml is None
    assert event.self_link.endswith("/queued-requests/" + event.id)
    assert event.response_json["status"] == "success"


def test_an_inline_answer_has_no_self_link():
    event = webhooks.parse({"page_request_id": "q1", "state": "response_received", "response_xml": "<QBXML/>"})
    assert not event.response_xml_omitted
    assert event.response_xml == "<QBXML/>"
    assert event.self_link is None
