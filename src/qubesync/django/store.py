"""The kit's tables through Django's ORM (qubesync.kit._store.Store)."""
import contextlib
import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

from django.apps import apps
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import IntegrityError, close_old_connections, router, transaction
from django.db.models import CharField, Exists, OuterRef, Q
from django.db.models.functions import Cast
from django.utils import timezone

from ..kit._store import (
    CURRENT_LINK,
    CONNECTION,
    NOTIFICATION,
    QUEUED_REQUEST,
    QUICKBOOKS_RECORD,
    REQUEST_DELIVERY,
    RUN,
    SYNC_MARK,
    Store,
    utc,
)

__all__ = ["DjangoStore", "STORE"]

_MODEL_NAMES = {
    CONNECTION: "Connection",
    RUN: "Run",
    QUICKBOOKS_RECORD: "QuickbooksRecord",
    NOTIFICATION: "Notification",
    SYNC_MARK: "SyncMark",
    QUEUED_REQUEST: "QueuedRequest",
    REQUEST_DELIVERY: "RequestDelivery",
}


class DjangoStore(Store):
    integrity_errors = (IntegrityError,)
    not_found_errors = (ObjectDoesNotExist,)

    def model(self, model_name):
        # type: (str) -> Any
        return apps.get_model("qubesync", _MODEL_NAMES[model_name])

    def get(self, model_name, id):
        # type: (str, Any) -> Any
        try:
            return self.model(model_name)._base_manager.filter(pk=id).first()
        except (TypeError, ValueError, ValidationError):  # "abc" for an integer id
            return None

    def filter(self, model_name, order=None, limit=None, lock=False, **filters):
        # type: (str, Optional[List[str]], Optional[int], bool, **Any) -> List[Any]
        rows = _filtered(self.model(model_name)._base_manager.all(), filters)
        if order:
            rows = rows.order_by(*order)
        if lock:
            rows = rows.select_for_update()
        if limit is not None:
            rows = rows[:limit]
        return list(rows)

    def query(self, model_name, **filters):
        # type: (str, **Any) -> Any
        return _filtered(self.model(model_name).objects.all(), filters)

    def prunable(self, model_name, cutoff, states=None):
        # type: (str, datetime.datetime, Optional[Tuple[str, ...]]) -> Any
        # COALESCE(ended_at, updated_at) < cutoff, as two conditions.
        rows = self.model(model_name)._base_manager.all()
        if states is None:
            return rows.filter(ended_at__lt=cutoff)
        old = Q(ended_at__lt=cutoff) | Q(ended_at__isnull=True, updated_at__lt=cutoff)
        return rows.filter(old, state__in=list(states))

    def ids(self, query, limit):
        # type: (Any, int) -> List[Any]
        return list(query.order_by("pk").values_list("pk", flat=True)[:limit])

    def update_all(self, model_name, values, **filters):
        # type: (str, Dict[str, Any], **Any) -> int
        rows = _filtered(self.model(model_name)._base_manager.all(), filters)
        with transaction.atomic(using=self._db()):
            return rows.update(**values)

    def refresh(self, row):
        # type: (Any) -> None
        row.refresh_from_db()

    def values(self, model_name, column, **filters):
        # type: (str, str, **Any) -> List[Any]
        rows = _filtered(self.model(model_name)._base_manager.all(), filters)
        return sorted(rows.order_by().values_list(column, flat=True).distinct())

    def count(self, model_name, **filters):
        # type: (str, **Any) -> int
        return _filtered(self.model(model_name)._base_manager.all(), filters).count()

    def delete_all(self, model_name, **filters):
        # type: (str, **Any) -> int
        rows = _filtered(self.model(model_name)._base_manager.all(), filters)
        with transaction.atomic(using=self._db()):
            return rows.delete()[0]

    def with_link(self, query, connection_id, linked):
        # type: (Any, Any, bool) -> Any
        query = _queryset(query)
        # Current links only: a stale, missing or under-review one isn't used.
        found = self._exists(QUICKBOOKS_RECORD, query.model, connection_id=connection_id, **CURRENT_LINK)
        return query.filter(found) if linked else query.filter(~found)

    def with_run(self, query, connection_id, operation, states):
        # type: (Any, Any, str, Tuple[str, ...]) -> Any
        query = _queryset(query)
        found = self._exists(RUN, query.model, connection_id=connection_id, operation=operation, state__in=list(states))
        return query.filter(found)

    def _exists(self, model_name, model, **filters):
        # type: (str, Any, **Any) -> Any
        rows = self.model(model_name)._base_manager.filter(
            record_type=model._meta.concrete_model._meta.label,
            record_id=Cast(OuterRef("pk"), output_field=CharField(max_length=255)),
            **filters
        )
        return Exists(rows)

    def save(self, row, fields=None):
        # type: (Any, Optional[List[str]]) -> None
        if fields is None or row.pk is None:
            row.save()
            return
        written = list(fields)
        if any(field.name == "updated_at" for field in row._meta.concrete_fields):
            written.append("updated_at")
        row.save(update_fields=written)

    def delete(self, row):
        # type: (Any) -> None
        row.delete()

    @contextlib.contextmanager
    def atomic(self, savepoint=False):
        # type: (bool) -> Iterator[None]
        # Inside another atomic block it joins it, or is a savepoint of its own.
        with transaction.atomic(using=self._db(), savepoint=savepoint):
            yield

    @contextlib.contextmanager
    def locked(self, row):
        # type: (Any) -> Iterator[Any]
        with transaction.atomic(using=self._db()):
            fresh = type(row)._base_manager.select_for_update().get(pk=row.pk)
            # Read into row itself, as Rails' with_lock does, so the caller's row is current.
            for field in row._meta.concrete_fields:
                setattr(row, field.attname, getattr(fresh, field.attname))
            yield row

    def key_for(self, obj):
        # type: (Any) -> Tuple[str, str]
        if _django_model(obj):
            # A proxy's concrete model, as Rails keeps an STI model's base class.
            label = obj._meta.concrete_model._meta.label
            id = obj.pk
        else:
            label = "%s.%s" % (type(obj).__module__, type(obj).__qualname__)
            id = getattr(obj, "id", None)
        return label, "" if id is None else str(id)

    def resolve(self, type_name, id):
        # type: (Optional[str], Optional[str]) -> Any
        if not type_name or id is None:
            return None
        try:
            model = apps.get_model(type_name)
        except (LookupError, ValueError):  # a model taken out since
            return None
        try:
            return model._base_manager.filter(pk=id).first()
        except (TypeError, ValueError, ValidationError):
            return None

    def persisted(self, obj):
        # type: (Any) -> bool
        state = getattr(obj, "_state", None)
        if state is None:
            return getattr(obj, "id", None) is not None
        return obj.pk is not None and not state.adding

    def now(self):
        # type: () -> datetime.datetime
        return timezone.now()

    def utc(self, value):
        # type: (Optional[datetime.datetime]) -> Optional[datetime.datetime]
        # With USE_TZ off, Django keeps naive datetimes in its own time zone.
        if value is not None and timezone.is_naive(value):
            value = timezone.make_aware(value)
        return utc(value)

    def cleanup(self):
        # type: () -> None
        close_old_connections()

    def _db(self):
        # type: () -> str
        return router.db_for_write(self.model(RUN))


def _django_model(obj):
    # type: (Any) -> bool
    return hasattr(getattr(obj, "_meta", None), "concrete_model")


def _queryset(query):
    # type: (Any) -> Any
    # A model class or a QuerySet.
    return query._default_manager.all() if isinstance(query, type) else query


def _filtered(rows, filters):
    # type: (Any, dict) -> Any
    # A list or tuple is "in"; None is "is null", as Django's exact lookup already takes it;
    # column__not is excluded, one condition at a time.
    for column, value in filters.items():
        if column.endswith("__not"):
            rows = rows.exclude(**_lookup(column[: -len("__not")], value))
        else:
            rows = rows.filter(**_lookup(column, value))
    return rows


def _lookup(column, value):
    # type: (str, Any) -> dict
    return {("%s__in" % column if isinstance(value, (list, tuple)) else column): value}


STORE = DjangoStore()
