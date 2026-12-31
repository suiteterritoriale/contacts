"""Interactions other Suite apps report: shares, emails, invitations...

Each kind weighs what ``INTERACTION_KINDS`` says. One call is one event (a
share, a message, an invitation) and its items are the people or groups in
it: past ``INTERACTION_MASS_THRESHOLD`` of them, each one weighs less, since
a message to 200 people says little about any of them.

An item names a contact, group or correspondent by the uid of its card (an app
that picked it from the search) or by email address (an app that only
knows addresses, like Messages): ``resolve_email`` finds the row behind an
address. A uid does not say which table it is in. Contacts looks it up in
each table and expects at most one match: the ids are random UUIDs.

An address that matches no contact or group counts on the user's
correspondent for it (``core.services.correspondents``). Only the kinds that
collect (``collects``) create a correspondent. Every kind counts on an
existing one.

An app can also give the whole history of the user with some addresses
(``record_history``): the emails sent before it reported them one by one.
"""

import datetime
from typing import Any

from django.conf import settings
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

from core import models
from core.services import address_book, correspondents, user_transactions
from core.tasks import queue_reconciliation

CONTACT = "contact"
GROUP = "group"
CORRESPONDENT = "correspondent"
UID = "uid"
EMAIL = "email"
ITEM_TYPES = (UID, EMAIL)


def kinds():
    """The interaction kinds this instance knows."""
    return tuple(settings.INTERACTION_KINDS)


def collects(kind):
    """Whether *kind* adds an unknown address to the user's correspondents."""
    return bool(settings.INTERACTION_KINDS[kind].get("collects"))


def weight(kind, people=1):
    """What one interaction of *kind*, in an event with *people*, adds."""
    base = float(settings.INTERACTION_KINDS[kind]["weight"])
    threshold = settings.INTERACTION_MASS_THRESHOLD
    if people > threshold:
        return base * threshold / people
    return base


def _personal_first(user):
    return Case(
        When(owner_id=user.pk, then=Value(0)),
        default=Value(1),
        output_field=IntegerField(),
    )


def is_own_address(user, address):
    """Whether *address* is *user*'s own."""
    return models.normalize_email(address) == models.normalize_email(user.email)


def resolve_email(user, address):
    """The contact or group *user* knows under *address*, or None.

    A contact first (``address_book.find``), then a group with that address
    (a shared mailbox). The user's own address is never resolved.
    """
    address = models.normalize_email(address)
    if not address or is_own_address(user, address):
        return None
    if (contact := address_book.find(user, address)) is not None:
        return contact
    return (
        models.ContactGroup.objects.visible_to(user)
        .filter(email__iexact=address)
        .order_by(_personal_first(user), "created_at", "pk")
        .first()
    )


def _visible(user, items):
    """The contacts, groups and correspondents *items* name by uid that *user* sees.

    Each uid is looked up in every table. The function expects at most one
    match, because the ids are random UUIDs.
    """
    ids = {item["id"] for item in items}
    contacts = (
        models.Contact.objects.visible_to(user)
        .filter(pk__in=ids, deleted_at__isnull=True)
        .select_related("overlay_of")
    )
    groups = models.ContactGroup.objects.visible_to(user).filter(pk__in=ids)
    own_correspondents = models.Correspondent.objects.filter(user=user, pk__in=ids)
    return [*contacts, *groups, *own_correspondents]


def _target(row):
    """The key the score of *row* is stored under: a contact's canonical row."""
    if isinstance(row, models.ContactGroup):
        return (GROUP, row.pk)
    if isinstance(row, models.Correspondent):
        return (CORRESPONDENT, row.pk)
    return (CONTACT, row.overlay_of_id or row.pk)


def _item_key(item):
    if item["type"] == EMAIL:
        return (EMAIL, models.normalize_email(item["value"]))
    return (UID, str(item["id"]))


def record(user, kind, items):
    """Record one event of *kind* between *user* and *items*.

    Items the user can't see are ignored (but still count as people in the
    event); so is the user's own address. An address matching no contact
    or group counts on the user's correspondent for it (see the module's
    docstring); without one, it is ignored too. Items that resolve to the
    same row count once, on the row its overlay covers. Before a pending
    merge, a contact and its correspondent are two rows: an item for each
    counts on each. Returns how many rows were bumped. It runs under the
    user lock, one at a time with the other reports and merges of this user.

    A contact save can commit while this report holds a new correspondent
    that is not committed yet. The reconciliation of that save does not see
    the correspondent. Thus the report queues a reconciliation of the new
    addresses for after its own commit.
    """
    collected = []
    with user_transactions.serialize_for_user(user):
        bumped = _record(user, kind, items, collected)
    if collected:
        queue_reconciliation(user_id=user.pk, addresses=collected)
    return bumped


def _correspondent(user, address, name, *, create, collected):
    """The correspondent of *user* for *address*, named with *name*.

    With *create*, a missing correspondent is created, and its address goes
    into *collected*. Without it, the function returns None for a missing
    correspondent.
    """
    correspondent = correspondents.find(user, address)
    if correspondent is not None:
        correspondents.fill_name(correspondent, name)
        return correspondent
    if not create:
        return None
    collected.append(address)
    return correspondents.collect(user, address, name=name)


def _unique(items):
    """*items* with one item per key, the first one.

    An address keeps the first name that an item of the batch gives it.
    """
    unique = {}
    for item in items:
        key = _item_key(item)
        first = unique.setdefault(key, item)
        if key[0] == EMAIL and not first.get("name") and item.get("name"):
            unique[key] = {**first, "name": item["name"]}
    return unique


def _record(user, kind, items, collected):
    unique = _unique(items)
    rows = _visible(user, [item for item in unique.values() if item["type"] != EMAIL])
    targets = {_target(row): row for row in rows}
    create = collects(kind)
    people = len(unique)
    for key, item in unique.items():
        if key[0] != EMAIL:
            continue
        if is_own_address(user, key[1]):
            people -= 1  # the user themself (a copy to self)
            continue
        row = resolve_email(user, item["value"]) or _correspondent(
            user, key[1], item.get("name", ""), create=create, collected=collected
        )
        if row is not None:
            if _target(row) in targets:
                people -= 1  # also named by id
            targets[_target(row)] = row

    amount = weight(kind, people=max(people, 1))
    # One timestamp for the whole event: the people in it get the same
    # rank, so the name orders them, not microseconds apart.
    now = timezone.now()
    for (target_type, _pk), row in targets.items():
        models.Interaction.record(user, **{target_type: row}, weight=amount, now=now)
    return len(targets)


def record_history(user: models.User, kind: str, items: list[dict[str, Any]]) -> int:
    """Raise the scores of *user* to the history of *kind* they have with *items*.

    Each item is one address with its whole history: ``count``, ``last_at``
    and ``recent``, the date and the number of people of the latest events.
    Without ``recent``, ``last_at`` counts as one event with one person. A
    date in the future counts as now.

    The histories that go to the same row add up: the addresses of one
    contact, or one address written in two ways. The row then keeps the
    higher of its values and theirs (``Interaction.raise_to``), so sending a
    history again changes nothing.

    An address finds its row as in ``record``, under the same lock. Returns
    how many rows have a history.
    """
    collected = []
    with user_transactions.serialize_for_user(user):
        now = timezone.now()
        histories = {}
        for item in items:
            address = models.normalize_email(item["email"])
            if is_own_address(user, address):
                continue
            row = resolve_email(user, address) or _correspondent(
                user,
                address,
                item.get("name", ""),
                create=collects(kind),
                collected=collected,
            )
            if row is None:
                continue
            if isinstance(row, models.Contact):
                # A merge still pending would later add the same history to
                # the one that the contact gets here.
                correspondents.merge_address(user, address, row)
            histories.setdefault(_target(row), (row, []))[1].append(item)
        for (target_type, _pk), (row, parts) in histories.items():
            _raise_to_history(user, kind, {target_type: row}, parts, now)
    if collected:
        queue_reconciliation(user_id=user.pk, addresses=collected)
    return len(histories)


def _raise_to_history(
    user: models.User,
    kind: str,
    target: dict[str, models.Model],
    parts: list[dict[str, Any]],
    now: datetime.datetime,
) -> None:
    """Raise the row of *target* to the sum of the histories *parts*."""
    events = [
        (min(event["at"], now), event["people"])
        for part in parts
        for event in part.get("recent") or [{"at": part["last_at"], "people": 1}]
    ]
    last = max(
        *(min(part["last_at"], now) for part in parts),
        *(at for at, _people in events),
    )
    models.Interaction.raise_to(
        user,
        score=sum(
            models.Interaction.decayed(weight(kind, people), at, last)
            for at, people in events
        ),
        count=sum(max(part["count"], len(part.get("recent", ()))) for part in parts),
        at=last,
        **target,
    )
