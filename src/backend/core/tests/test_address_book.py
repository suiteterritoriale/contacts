"""The card a user knows under an address, as the search shows it."""

# pylint: disable=missing-function-docstring

from django.utils import timezone

import pytest

from core import factories, models
from core.enums import Scope
from core.services import address_book, jscontact, search

pytestmark = pytest.mark.django_db

ADDRESS = "sam@example.org"


@pytest.fixture(name="user")
def fixture_user():
    """A user of an organization."""
    return factories.UserFactory()


def _emails(*addresses):
    return [{"type": "work", "value": address} for address in addresses]


def _parent(user, scope):
    """A read-only card with ADDRESS: a personal synced one or the organization's."""
    if scope == Scope.PERSONAL:
        return factories.ContactFactory(
            owner=user,
            source="directory",
            external_id="uid=sam",
            emails=_emails(ADDRESS),
        )
    return factories.ContactFactory(
        owner=None,
        organization=user.organization,
        scope=Scope.ORGANIZATION,
        emails=_emails(ADDRESS),
    )


def _overlay(user, parent, emails=None, **fields):
    """*user*'s overlay of *parent*; with *emails*, it overrides the addresses."""
    overlay = models.Contact(
        owner=user,
        organization=user.organization,
        overlay_of=parent,
        emails=emails or [],
        overridden_fields=["emails"] if emails is not None else [],
        **fields,
    )
    overlay.save()
    return overlay


def _searched(user, text):
    """The ids of the contacts the search finds for *text*."""
    kinds = (jscontact.INDIVIDUAL, jscontact.ORG)
    return {row.pk for _kind, row in search.search(user, text, kinds=kinds)}


SCOPES = [Scope.PERSONAL, Scope.ORGANIZATION]


@pytest.mark.parametrize("scope", SCOPES)
def test_an_overlay_that_inherits_the_addresses_is_found(user, scope):
    parent = _parent(user, scope)
    overlay = _overlay(user, parent)

    assert address_book.find(user, ADDRESS) == overlay
    assert _searched(user, ADDRESS) == {overlay.pk}


@pytest.mark.parametrize("scope", SCOPES)
def test_an_overlay_that_replaces_the_addresses_hides_the_old_one(user, scope):
    parent = _parent(user, scope)
    overlay = _overlay(user, parent, _emails("other@example.org"))

    assert address_book.find(user, ADDRESS) is None
    assert _searched(user, ADDRESS) == set()
    assert address_book.find(user, "other@example.org") == overlay


@pytest.mark.parametrize("scope", SCOPES)
def test_an_overlay_that_clears_the_addresses_hides_them(user, scope):
    parent = _parent(user, scope)
    _overlay(user, parent, [])

    assert address_book.find(user, ADDRESS) is None
    assert _searched(user, ADDRESS) == set()


@pytest.mark.parametrize("scope", SCOPES)
def test_a_trashed_overlay_hides_the_card(user, scope):
    parent = _parent(user, scope)
    overlay = _overlay(user, parent)
    overlay.deleted_at = overlay.created_at
    overlay.save()

    assert address_book.find(user, ADDRESS) is None
    assert _searched(user, ADDRESS) == set()


def test_another_users_overlay_changes_nothing(user):
    parent = _parent(user, Scope.ORGANIZATION)
    colleague = factories.UserFactory(organization=user.organization)
    _overlay(colleague, parent, [])

    assert address_book.find(user, ADDRESS) == parent


def test_a_personal_card_comes_before_an_older_organization_card(user):
    _parent(user, Scope.ORGANIZATION)
    mine = factories.ContactFactory(owner=user, emails=_emails(ADDRESS))

    assert address_book.find(user, ADDRESS) == mine


def test_an_exact_address_after_many_longer_ones_is_found(user):
    for index in range(address_book.CANDIDATE_BATCH_SIZE + 1):
        factories.ContactFactory(owner=user, emails=_emails(f"{ADDRESS}.{index}"))
    sam = factories.ContactFactory(owner=user, emails=_emails(ADDRESS))

    assert address_book.find(user, ADDRESS) == sam


@pytest.mark.parametrize("batch_size", [1, 100])
@pytest.mark.parametrize("directory_only", [False, True])
def test_find_many_gives_the_cards_of_find(
    user, monkeypatch, batch_size, directory_only
):
    monkeypatch.setattr(address_book, "ADDRESS_BATCH_SIZE", batch_size)
    shared = _parent(user, Scope.ORGANIZATION)
    _overlay(user, shared, _emails("nick@example.org", "zoe@example.org"))
    trashed = _parent(user, Scope.PERSONAL)
    _overlay(user, trashed, _emails("gone@example.org"))
    trashed.deleted_at = timezone.now()
    trashed.save()
    for addresses in (
        ["zoe@example.org"],
        ["amy@example.org", "zoe@example.org"],
        ["amy@example.org"],
        ["bob@example.org.uk"],
    ):
        factories.ContactFactory(owner=user, emails=_emails(*addresses))
    factories.ContactFactory(
        owner=None,
        organization=user.organization,
        scope=Scope.ORGANIZATION,
        emails=_emails("amy@example.org", "ben@example.org"),
    )
    addresses = [
        ADDRESS,
        *(f"{name}@example.org" for name in ("amy", "ben", "bob", "gone", "nick")),
        "zoe@example.org",
    ]

    expected = {
        address: card
        for address in addresses
        if (
            card := address_book.find(
                user,
                address,
                directory_only=directory_only,
                skip_trashed_parents=True,
            )
        )
    }

    asked = [*(address.upper() for address in addresses), "", "amy@example.org"]
    found = address_book.find_many(user, asked, directory_only=directory_only)
    assert found == expected
    assert {"amy@example.org", "ben@example.org", "nick@example.org"} <= found.keys()
