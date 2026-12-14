"""Correspondents: the addresses a user interacts with but has no contact for.

A ``Correspondent`` holds one of these addresses. A report by address
creates it, for the kinds that collect (see ``interactions.collects``). The
search suggests it.

When the user sees a contact under the address, the correspondent merges
into that contact. Its score moves to the contact. Then the merge deletes
the correspondent. The merge runs in two modes:

- In the request: a promotion (``promote``), or a contact that another
  Suite app adds (``merge_address``).
- In a task after the commit (``reconcile``): a contact write can make
  the address resolve to a card. The write queues the task
  (``core.tasks.queue_reconciliation``) and takes no lock for it. A report
  that creates a correspondent also queues a task for its new addresses.
  Thus a contact save and a first report merge in either commit order.
  Delivery is best effort. The command ``reconcile_correspondents`` merges
  what a lost task left.

A correspondent can exist next to a saved contact until a reconciliation
succeeds. In that time, the search can suggest both.

Promotion, reconciliation and the reports run under the user lock
(``user_transactions.serialize_for_user``). For one user, a report and a
merge never run at the same time. Ordinary contact edits do not take that
lock. A merge reads the current state, and the card can change right after
it.
"""

import uuid
from collections.abc import Callable, Iterable

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from core import models
from core.enums import Scope
from core.services import address_book, user_transactions

# The contact fields that can change the card a user sees under an address.
RESOLUTION_FIELDS = frozenset(
    {
        "emails",
        "deleted_at",
        "overridden_fields",
        "overlay_of",
        "owner",
        "scope",
        "organization",
    }
)


def find(user: models.User, address: str) -> models.Correspondent | None:
    """The correspondent of *user* for the email *address*, or None."""
    return models.Correspondent.objects.filter(
        user=user,
        kind=models.CorrespondentKind.EMAIL,
        value=models.normalize_email(address),
    ).first()


def collect(user: models.User, address: str, *, name: str = "") -> models.Correspondent:
    """The correspondent of *user* for the email *address*.

    A missing correspondent is created. Two calls at the same time create one
    correspondent. *name* fills the name of a correspondent that has none.
    """
    address = models.normalize_email(address)
    name = (name or "").strip()[:255]
    correspondents = models.Correspondent.objects.filter(
        user=user, kind=models.CorrespondentKind.EMAIL, value=address
    )
    correspondent = models.Correspondent(
        user=user, kind=models.CorrespondentKind.EMAIL, value=address, name=name
    )
    correspondent.search_text, correspondent.sort_key = (
        correspondent.compute_search_fields()
    )
    models.Correspondent.objects.bulk_create([correspondent], ignore_conflicts=True)
    correspondent = correspondents.get()
    fill_name(correspondent, name)
    return correspondent


def forget_own_address(user: models.User) -> None:
    """Delete the correspondent of *user* for their own email address.

    A user can get a new address that they collected before. Contacts does
    not keep the user's own address. Does nothing for a user who is missing
    or inactive, or whose organization changed after the load of *user*.
    """
    if find(user, user.email) is None:
        return
    try:
        with user_transactions.serialize_for_user(user):
            models.Correspondent.objects.filter(
                user=user,
                kind=models.CorrespondentKind.EMAIL,
                value=models.normalize_email(user.email),
            ).delete()
    except PermissionDenied:
        return


def fill_name(correspondent: models.Correspondent, name: str) -> None:
    """Give *name* to *correspondent* when it has no name.

    A name that exists stays. When two calls run at the same time, the
    first name stays.
    """
    name = (name or "").strip()[:255]
    if correspondent.name or not name:
        return
    correspondent.name = name
    correspondent.search_text, correspondent.sort_key = (
        correspondent.compute_search_fields()
    )
    models.Correspondent.objects.filter(pk=correspondent.pk, name="").update(
        name=name,
        search_text=correspondent.search_text,
        sort_key=correspondent.sort_key,
    )


def _merge(
    user: models.User, correspondent: models.Correspondent, contact: models.Contact
) -> None:
    """Move the history of *correspondent* to *contact*.

    Then delete *correspondent*. The score and the count join those of the
    contact (``Interaction.add``). The history of an overlay goes to the row
    that it covers. *user* owns *correspondent*. Call this function under
    the lock of *user*, in one transaction.
    """
    for interaction in correspondent.interactions.all():
        models.Interaction.add(
            user,
            contact=contact,
            weight=interaction.score,
            count=interaction.count,
            at=interaction.last_interaction_at,
        )
    correspondent.delete()


def merge_address(user: models.User, address: str, contact: models.Contact) -> None:
    """Merge the correspondent of *user* for *address* into *contact*, if any.

    Call it under the lock of *user*.
    """
    correspondent = find(user, address)
    if correspondent is None:
        return
    _merge(user, correspondent, contact)


def reconcile(user: models.User, addresses: Iterable[str] | None = None) -> int:
    """Merge each correspondent of *user* whose address resolves to a card.

    Only the correspondents of *addresses*, when given. Each correspondent
    merges into the card that ``address_book.find`` gives for its address.
    It is safe to repeat: a merged correspondent is gone. A later run can
    merge correspondents that became eligible since. Returns how many
    merged. Raises ``PermissionDenied`` for a user who is missing or
    inactive, or whose organization changed after the load of *user*.
    """
    with user_transactions.serialize_for_user(user):
        rows = models.Correspondent.objects.filter(
            user=user, kind=models.CorrespondentKind.EMAIL
        ).prefetch_related("interactions")
        if addresses is not None:
            rows = rows.filter(
                value__in={models.normalize_email(value) for value in addresses}
            )
        merged = 0
        for correspondent in rows:
            contact = address_book.find(user, correspondent.value)
            if contact is None:
                continue
            _merge(user, correspondent, contact)
            merged += 1
        return merged


def reconcile_contact(
    contact_id: uuid.UUID | str, user_id: uuid.UUID | str | None = None
) -> int:
    """Merge the correspondents that a saved contact can make redundant.

    A correspondent is redundant when the user has a contact with its
    address. This function checks these users:

    - the user *user_id*, when given;
    - else the owner, for a personal contact;
    - else all the members of the organization, for an organization contact.

    It keeps only the users with a correspondent for an address of the
    contact. For each of these users, it calls ``reconcile`` with these
    addresses. ``reconcile`` finds the card for each address again. This
    card is not always the saved contact. For example, a personal contact
    comes before an organization contact with the same address.

    It skips a user who is missing or inactive, or whose organization
    changed between the load of the user and the lock.
    It does nothing for a deleted contact or a contact with no email.
    It returns the number of merged correspondents.
    """
    contact = (
        models.Contact.objects.filter(pk=contact_id)
        .select_related("overlay_of")
        .first()
    )
    if contact is None or contact.deleted_at is not None:
        return 0
    addresses = contact.email_values
    if not addresses:
        return 0
    if user_id is not None:
        audience = Q(pk=user_id)
    elif contact.scope == Scope.PERSONAL:
        audience = Q(pk=contact.owner_id)
    else:
        audience = Q(organization_id=contact.organization_id)
    users = models.User.objects.filter(
        audience,
        correspondents__kind=models.CorrespondentKind.EMAIL,
        correspondents__value__in=addresses,
    ).distinct()
    merged = 0
    for user in users:
        try:
            merged += reconcile(user, addresses)
        except PermissionDenied:
            continue
    return merged


def promote(
    user: models.User,
    correspondent_id: uuid.UUID,
    address: str,
    create: Callable[[], models.Contact],
) -> tuple[models.Contact, bool]:
    """Promote a correspondent, or return the contact for its address.

    *correspondent_id* names the correspondent. *address* is its address as
    the user saw it. The form can change the emails of the new contact, but
    not this address. Under the user lock, the address resolves again. While
    the correspondent exists, its own address is used.

    - When the user sees a card under the address, that card is the contact.
    - Else, when the correspondent exists, ``create()`` makes the contact.
    - The correspondent, if it exists, merges into the contact.

    No record links a promotion to its contact. A retry resolves the
    address against the current address book. It can return a different
    contact. Returns ``(contact, created)``.

    Raises ``Correspondent.DoesNotExist`` when the correspondent is gone and
    no card has the address. The request is stale, and nothing is created.
    """
    with user_transactions.serialize_for_user(user):
        correspondent = models.Correspondent.objects.filter(
            user=user, pk=correspondent_id
        ).first()
        if correspondent is not None:
            address = correspondent.value
        contact = address_book.find(user, address)
        if correspondent is None:
            if contact is None:
                raise models.Correspondent.DoesNotExist
            return contact, False
        created = contact is None
        if created:
            contact = create()
        _merge(user, correspondent, contact)
        return contact, created
