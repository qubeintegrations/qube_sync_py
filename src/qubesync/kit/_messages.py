"""Everything the screens say to your users, in English, by key (the same keys as qube_rails'
I18n). The messages setting rewords or translates any of them; the README's "Wording and
translations" lists them. Nothing here names QuBe Sync: to your users it's QuickBooks.
"""
import re
from collections.abc import Mapping
from typing import Any, Dict

__all__ = ["MESSAGES", "t", "messages", "flatten_messages"]

MESSAGES = {
    "status.in_quickbooks": "In QuickBooks",
    "status.added": "Added to QuickBooks",
    "status.done": "Done",
    "status.done_with": "Done: %{outcome}",
    "status.done_with_errors": "Done, but some didn't go through",
    "status.realtime_required": "This company file's connection needs an upgrade to realtime before this can sync.",
    "status.cancelling": "Cancelling…",
    "status.failed": "Couldn't sync",
    "status.not_started": "it couldn't be sent",
    "status.cancelled": "Cancelled",
    "status.cancel_reason": "it was stopped before it finished",
    "status.company_file_changed": "its connection was switched to another company file",
    "status.needs_answer": "Needs your answer",
    "status.starting": "Sending to QuickBooks",
    "status.unconfirmed": "Still waiting for QuickBooks",
    "status.running": "Syncing with QuickBooks",
    "status.quiet": "No update from QuickBooks for a while.",
    "status.check_for_updates": "Check for updates",
    "status.try_again": "Try sending again",
    "status.waiting_for_quickbooks": "Waiting for QuickBooks",
    "status.stalled.not_checking_in": (
        "QuickBooks hasn't checked in for a while, so this is waiting. Make sure the computer with "
        "QuickBooks is on and the Web Connector is running."
    ),
    "status.stalled.quickbooks_unavailable": (
        "The Web Connector is checking in but can't open QuickBooks. Open the company file in "
        "QuickBooks on that computer."
    ),
    "status.stalled.other": (
        "Syncing with QuickBooks has stopped for now. Check the computer with QuickBooks and its Web Connector."
    ),
    "errors.not_starting": "This was already sent, so there's nothing to try again.",
    "errors.not_quiet": "This was updated recently. Check again in a few minutes.",
    "errors.no_update_yet": "There's no update yet. Check again in a few minutes.",
    "errors.checked_just_now": "That was checked a moment ago. Try again in a minute.",
    "errors.unreachable": "Couldn't reach QuickBooks' sync service just now. Try again in a minute.",
    "errors.disconnect_unreachable": (
        "Couldn't reach QuickBooks' sync service just now. Try disconnecting again in a minute."
    ),
    "errors.still_syncing": (
        "Something is still syncing with this company file. Let it finish, or answer its question, then disconnect."
    ),
    "errors.question_changed": (
        "This question changed after the page loaded, so your answer wasn't sent. The page now shows the latest."
    ),
    "errors.question_moved_on": (
        "This question was already answered or has changed, so your answer wasn't sent. If QuickBooks needs "
        "anything else, it will ask here."
    ),
    "connection.set_up_again": "Set up QuickBooks again",
    "connection.use_different_company_file": "Use a different company file",
    "connection.review_links.intro": (
        "This company file has these records under other names. Check whether each is still the same record."
    ),
    "connection.review_links.renamed": "%{record} “%{old_name}” is “%{new_name}” in QuickBooks now.",
    "connection.review_links.same": "Same record",
    "connection.review_links.not_same": "Not the same",
    "errors.answer_refused": "That answer couldn't be used. Check it and try again.",
    "errors.answer_refused_with": "That answer couldn't be used: %{detail}",
    "question.set_all": "Set all to:",
    "question.use_pick": "Use this one",
    "question.use_for_all.one": "Use for the other record too",
    "question.use_for_all.other": "Use for the other %{count} records too",
    "question.used_for_all.one": "Also filled in on the other record.",
    "question.used_for_all.other": "Also filled in on the other %{count} records.",
    "question.choose": "Choose…",
    "question.optional": "(optional)",
    "question.needs_script": "Answering this needs JavaScript. Turn it on for this page, or answer from a browser that has it.",
    "question.search_changed": "This question has changed. Reload the page to see the latest.",
    "question.step": "%{position} of %{count}",
    "question.back": "Back",
    "question.next": "Next",
    "question.disclose_choice": "or %{label}…",
    "question.search_quickbooks": "Search QuickBooks…",
    "question.or": "or",
    "question.pick_a_match": "Pick one of the matches.",
    "question.no_matches": "No matches",
    "question.searching": "Searching…",
    "question.search_failed": "Search isn't available right now. Try again in a moment.",
}  # type: Dict[str, str]

_PLACEHOLDER = re.compile(r"%\{(\w+)\}")


def flatten_messages(values, prefix=""):
    # type: (Any, str) -> Dict[str, Any]
    """{"status": {"running": "..."}} as {"status.running": "..."}: the messages setting takes
    either shape."""
    flat = {}  # type: Dict[str, Any]
    for key, value in values.items():
        name = "%s%s" % (prefix, key)
        if isinstance(value, Mapping):
            flat.update(flatten_messages(value, name + "."))
        else:
            flat[name] = value
    return flat


def messages():
    # type: () -> Dict[str, str]
    """Every message as the screens say it: the English defaults with the messages setting over
    them."""
    from ._settings import settings

    merged = dict(MESSAGES)
    merged.update(settings().get("messages") or {})
    return merged


def t(key, **values):
    # type: (str, **Any) -> str
    """The message for key (status.running, say), its %{name} placeholders filled from values.
    A key with .one and .other forms (question.use_for_all) takes the one for count == 1, unless
    the messages setting gives the key a plain string. Raises KeyError for a key that isn't one of
    MESSAGES'."""
    every = messages()
    if key not in MESSAGES:
        if key + ".other" not in MESSAGES:
            raise KeyError("qubesync.kit: no message %r" % (key,))
        if not isinstance(every.get(key), str):
            key = key + (".one" if values.get("count") == 1 else ".other")
    text = every[key]
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)
