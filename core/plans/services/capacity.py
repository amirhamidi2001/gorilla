"""Concurrent-request capacity (H3).

A slot is used by: ``awaiting_payment`` (deadline not yet expired),
``awaiting_verification``, ``in_progress`` and ``revision_requested``. Only the
``submitted -> awaiting_payment`` transition is gated, and it is serialised by a
row lock on the ``PlanSettings`` singleton, so two customers can never both take
the last slot.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from plans.models import PlanRequest, PlanSettings, RequestStatus

from .exceptions import CapacityFull


def slots_q(now):
    """Q selecting requests that currently occupy a slot."""
    return Q(
        status=RequestStatus.AWAITING_PAYMENT, payment_deadline__gte=now
    ) | Q(
        status__in=[
            RequestStatus.AWAITING_VERIFICATION,
            RequestStatus.IN_PROGRESS,
            RequestStatus.REVISION_REQUESTED,
        ]
    )


def used_slots(now=None):
    now = now or timezone.now()
    return PlanRequest.objects.filter(slots_q(now)).count()


def free_slots(now=None, settings=None):
    settings = settings or PlanSettings.load()
    return max(settings.max_concurrent - used_slots(now), 0)


def is_full(now=None):
    """Non-locking check, for showing a hint in the UI."""
    return free_slots(now) == 0


def ensure_free_slot(now=None):
    """Lock the settings row and raise ``CapacityFull`` when no slot is left.

    Must run inside the transition's transaction: the lock is held until that
    transaction commits, i.e. until the new status is visible to everybody.
    """
    now = now or timezone.now()
    PlanSettings.load()  # make sure the singleton row exists
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("ensure_free_slot() must be called inside transaction.atomic().")
    settings = PlanSettings.objects.select_for_update().get(pk=1)
    if used_slots(now) >= settings.max_concurrent:
        raise CapacityFull()
    return settings
