"""The errors the kit raises of its own."""
from typing import Optional

from ..errors import QubeSyncError

__all__ = [
    "CONFIG_FILE",
    "LinkBeingChecked",
    "LinkNeedsReview",
    "MissingReference",
    "NotConfigured",
    "NotReady",
    "NotConnected",
    "OldFileWorkPending",
    "RealtimeRequired",
    "UnknownOperation",
]

# Where an app writes its settings, named in every NotConfigured.
CONFIG_FILE = "quickbooks_desktop/config.py"


class NotConfigured(QubeSyncError, LookupError):
    """A setting the kit needs and your app hasn't written, raised the first time it's needed.
    Its message names the setting and where to write it."""

    def __init__(self, setting, message=None):
        # type: (str, Optional[str]) -> None
        self.setting = setting
        super().__init__(message or "QuBe Sync: %s isn't set yet." % setting)


class NotReady(QubeSyncError):
    """A connection's event came before the row's qube_id was saved (create_connection hadn't
    returned yet, or its save hadn't committed: a simulated connection sends
    connection.connected at once). The job raises it so the queue retries once it's there."""


class LinkBeingChecked(NotReady):
    """Operation.start or Request.queue for a record whose link waits for its check after a
    company file change (Connection.checking_link). Try again once it's settled; a job can retry
    on it."""


class LinkNeedsReview(NotReady):
    """The same for a record whose link the new company file has under another name: the app
    settles it with Connection.confirm_link or reject_link (README, "A different company
    file")."""


class OldFileWorkPending(NotReady):
    """Operation.start or Request.queue (or a retry) for a record whose last run or request, from
    before its connection switched company file, may still be going at QuBe Sync: it's being
    cancelled there (README, "The rules, in one place"). Try again shortly; a job can retry on it."""


class NotConnected(QubeSyncError, ValueError):
    """Operation.start was given a connection QuBe Sync hasn't made yet (no qube_id): the
    customer hasn't finished onboarding, or QuBe Sync didn't answer it."""


class MissingReference(QubeSyncError, ValueError):
    """An operation's input has no value for a reference QuickBooks requires (an invoice's
    customer_ref): the record has no QuickBooks link on the run's connection and no name to look
    it up by. The kit's mapped operations raise it from input, so the start fails, before anything
    is sent, saying which reference and which record."""


class RealtimeRequired(QubeSyncError):
    """QuBe Sync refused a start (422 realtime_required): workflows run on realtime connections,
    and this one is standard. Its message is QuBe Sync's, saying how to upgrade it."""


class UnknownOperation(QubeSyncError, LookupError):
    """A run whose operation none of the operations setting has any more (taken out after it
    started)."""
