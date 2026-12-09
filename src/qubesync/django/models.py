"""The kit's tables as Django models: Connection, Run, QuickbooksRecord, Notification, SyncMark,
QueuedRequest and RequestDelivery, from qubesync.django's migrations (python manage.py migrate
qubesync).

The polymorphic columns (owner_type, record_type) keep your model's label (myapp.Invoice), and
owner_id and record_id are strings, so integer and UUID keys both fit. input, error, question
and links are JSON kept as text (JSONTextField). The 100-character limits keep the composite
keys inside MySQL's 3072-byte limit under utf8mb4.
"""
from django.db import models

from ..kit._models import STATUSES, TYPES, ConnectionMixin, QueuedRequestMixin, QuickbooksRecordMixin, RunMixin, family_for
from .fields import JSONTextField
from .store import STORE

__all__ = ["Connection", "Run", "QuickbooksRecord", "Notification", "SyncMark", "QueuedRequest", "RequestDelivery"]


class Connection(ConnectionMixin, models.Model):
    __doc__ = ConnectionMixin.__doc__

    _kit_store = STORE

    id = models.BigAutoField(primary_key=True)
    owner_type = models.CharField(max_length=100)
    owner_id = models.CharField(max_length=255)
    qube_id = models.CharField(max_length=255, null=True, blank=True)
    name = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(max_length=255, default="pending", choices=[(s, s) for s in STATUSES])
    stall_reason = models.CharField(max_length=255, null=True, blank=True)
    revision = models.IntegerField(null=True, blank=True)
    # "realtime", "standard" or "simulated": as onboarding made it, then as its events say.
    connection_type = models.CharField(max_length=20, default="realtime", choices=[(t, t) for t in TYPES])
    # When it last switched company file, and that event's revision (connection.company_file_changed).
    company_file_changed_at = models.DateTimeField(null=True, blank=True)
    company_file_revision = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_connections"
        constraints = [models.UniqueConstraint(fields=["qube_id"], name="index_qube_connections_on_qube_id")]
        # Django keeps an index's name to 30 characters, so it's shorter than Rails' own.
        indexes = [models.Index(fields=["owner_type", "owner_id"], name="qube_connections_owner")]

    def __str__(self):
        return "Connection %s (%s)" % (self.pk, self.status)


class Run(RunMixin, models.Model):
    __doc__ = RunMixin.__doc__

    _kit_store = STORE

    id = models.BigAutoField(primary_key=True)
    connection = models.ForeignKey(Connection, on_delete=models.PROTECT, related_name="runs")
    operation = models.CharField(max_length=100)
    record_type = models.CharField(max_length=100)
    record_id = models.CharField(max_length=255)
    reference = models.CharField(max_length=255)
    qube_run_id = models.CharField(max_length=255, null=True, blank=True)
    input = JSONTextField(null=True, blank=True)
    revision = models.IntegerField(default=0)
    state = models.CharField(max_length=255, default="starting")
    outcome = models.CharField(max_length=255, null=True, blank=True)
    error = JSONTextField(null=True, blank=True)
    cancel_reason = models.TextField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    question = JSONTextField(null=True, blank=True)
    links = JSONTextField(null=True, blank=True)
    run_url = models.CharField(max_length=255, null=True, blank=True)
    cancel_url = models.CharField(max_length=255, null=True, blank=True)
    headline = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_runs"
        constraints = [models.UniqueConstraint(fields=["reference"], name="index_qube_runs_on_reference")]
        indexes = [
            models.Index(fields=["record_type", "record_id", "operation", "created_at"], name="qube_runs_record_operation"),
            # For SyncStatus and the connection's scopes.
            models.Index(
                fields=["connection", "record_type", "record_id", "operation", "state"], name="qube_runs_connection_state"
            ),
        ]

    def __str__(self):
        return "Run %s (%s, %s)" % (self.pk, self.operation, self.state)


class Notification(models.Model):
    """A notification a run's handler has taken, by its delivery_id: DatabaseDedupe writes it
    in the same transaction as the handler, so a redelivery is skipped and a handler that
    raised runs again. Deleted with its run."""

    id = models.BigAutoField(primary_key=True)
    # The composite key below starts with run_id, so it needs no index of its own.
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="notifications", db_index=False)
    delivery_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_notifications"
        constraints = [
            models.UniqueConstraint(fields=["run", "delivery_id"], name="index_qube_notifications_on_run_and_delivery")
        ]


class QuickbooksRecord(QuickbooksRecordMixin, models.Model):
    __doc__ = QuickbooksRecordMixin.__doc__

    _kit_store = STORE

    id = models.BigAutoField(primary_key=True)
    connection = models.ForeignKey(
        Connection, on_delete=models.PROTECT, related_name="quickbooks_records", db_index=False
    )
    qb_kind = models.CharField(max_length=100)
    list = models.CharField(max_length=100)
    qb_id = models.CharField(max_length=100)
    edit_sequence = models.CharField(max_length=255, null=True, blank=True)
    name = models.CharField(max_length=255, null=True, blank=True)
    record_type = models.CharField(max_length=100, null=True, blank=True)
    record_id = models.CharField(max_length=255, null=True, blank=True)
    # The old company file's until checked (stale_since); not on the new one (missing_since);
    # on it under another name (review_since, review_name). None of them is used.
    stale_since = models.DateTimeField(null=True, blank=True)
    missing_since = models.DateTimeField(null=True, blank=True)
    review_since = models.DateTimeField(null=True, blank=True)
    review_name = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_quickbooks_records"
        # A ListID is unique within its list family (family_for), not within one kind: every
        # item type shares a counter, and so do customers, vendors, employees and other names.
        constraints = [
            models.UniqueConstraint(
                fields=["connection", "list", "qb_id"], name="index_qube_quickbooks_records_on_qb_id"
            ),
            models.UniqueConstraint(
                fields=["connection", "qb_kind", "record_type", "record_id"],
                name="index_qube_quickbooks_records_on_record",
            ),
        ]
        # A record's link on a connection whatever its kind: SyncStatus and the scopes.
        indexes = [models.Index(fields=["connection", "record_type", "record_id"], name="qube_qb_records_connection")]

    def save(self, *args, **kwargs):
        # The family always follows qb_kind, so a save of qb_kind alone writes it too.
        self.list = family_for(self.qb_kind)
        if _kind_without_list(kwargs.get("update_fields")):
            kwargs["update_fields"] = list(kwargs["update_fields"]) + ["list"]
        super().save(*args, **kwargs)

    def __str__(self):
        return "QuickbooksRecord %s (%s %s)" % (self.pk, self.qb_kind, self.qb_id)


class SyncMark(models.Model):
    """When a connection's last completed run of a workflow started (Connection.last_synced_at):
    a sync's next since, kept apart from qube_runs so pruning runs never loses it."""

    id = models.BigAutoField(primary_key=True)
    connection = models.ForeignKey(Connection, on_delete=models.CASCADE, related_name="sync_marks", db_index=False)
    workflow = models.CharField(max_length=100)
    started_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_sync_marks"
        constraints = [
            models.UniqueConstraint(
                fields=["connection", "workflow"], name="index_qube_sync_marks_on_connection_and_workflow"
            )
        ]


class QueuedRequest(QueuedRequestMixin, models.Model):
    __doc__ = QueuedRequestMixin.__doc__

    _kit_store = STORE

    id = models.BigAutoField(primary_key=True)
    connection = models.ForeignKey(Connection, on_delete=models.PROTECT, related_name="queued_requests", db_index=False)
    operation = models.CharField(max_length=100)
    record_type = models.CharField(max_length=100)
    record_id = models.CharField(max_length=255)
    reference = models.CharField(max_length=255)
    qube_id = models.CharField(max_length=255, null=True, blank=True)
    state = models.CharField(max_length=50, default="queued")
    params = JSONTextField(null=True, blank=True)
    error = JSONTextField(null=True, blank=True)
    pages_answered = models.IntegerField(default=0)
    last_page = models.IntegerField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_requests"
        constraints = [models.UniqueConstraint(fields=["reference"], name="index_qube_requests_on_reference")]
        indexes = [
            models.Index(
                fields=["connection", "record_type", "record_id", "operation", "created_at"], name="qube_requests_record"
            )
        ]

    def __str__(self):
        return "QueuedRequest %s (%s, %s)" % (self.pk, self.operation, self.state)


class RequestDelivery(models.Model):
    """A request webhook its handler has taken, by page_request_id:state, written in the
    handler's transaction. Deleted with its request."""

    id = models.BigAutoField(primary_key=True)
    request = models.ForeignKey(QueuedRequest, on_delete=models.CASCADE, related_name="deliveries", db_index=False)
    dedupe_key = models.CharField(max_length=200)
    page = models.IntegerField(null=True, blank=True)
    state = models.CharField(max_length=50)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "qubesync"
        db_table = "qube_request_deliveries"
        constraints = [
            models.UniqueConstraint(
                fields=["request", "dedupe_key"], name="index_qube_request_deliveries_on_request_and_key"
            )
        ]


def _kind_without_list(update_fields):
    return update_fields is not None and "qb_kind" in update_fields and "list" not in update_fields
