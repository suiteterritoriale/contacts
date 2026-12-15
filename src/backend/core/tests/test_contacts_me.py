"""Tests for the user's own card ("This is me")."""

# pylint: disable=missing-function-docstring,redefined-outer-name

from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories, models
from core.entitlements.backends.local import LocalEntitlementsBackend
from core.services import address_book

pytestmark = pytest.mark.django_db

CONTACTS_URL = "/api/v1.0/contacts/"


@pytest.fixture
def user():
    return factories.UserFactory(email="me@example.org")


@pytest.fixture
def client(user):
    client = APIClient()
    client.force_login(user)
    return client


def test_set_and_unset_the_own_card(client, user):
    card = factories.ContactFactory(owner=user)
    other = factories.ContactFactory(owner=user)

    assert client.post(f"{CONTACTS_URL}{card.id}/me/").status_code == 204
    user.refresh_from_db()
    assert user.me_card == card
    assert client.get(f"{CONTACTS_URL}{card.id}/").json()["is_me"] is True
    listed = {
        row["id"]: row["is_me"] for row in client.get(CONTACTS_URL).json()["results"]
    }
    assert listed == {str(card.id): True, str(other.id): False}

    assert client.delete(f"{CONTACTS_URL}{other.id}/me/").status_code == 204
    user.refresh_from_db()
    assert user.me_card == card

    assert client.delete(f"{CONTACTS_URL}{card.id}/me/").status_code == 204
    user.refresh_from_db()
    assert user.me_card is None


def test_an_overlay_stands_for_its_directory_row(client, user):
    directory = factories.ContactFactory(owner=None, organization=user.organization)
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )

    assert client.post(f"{CONTACTS_URL}{overlay.id}/me/").status_code == 204
    user.refresh_from_db()
    assert user.me_card == directory
    assert client.get(f"{CONTACTS_URL}{overlay.id}/").json()["is_me"] is True
    assert address_book.me(user) == overlay


def test_a_trashed_card_cannot_be_the_own_card(client, user):
    card = factories.ContactFactory(owner=user, deleted_at=timezone.now())

    assert client.post(f"{CONTACTS_URL}{card.id}/me/").status_code == 400
    user.refresh_from_db()
    assert user.me_card is None


def test_the_own_card_in_the_trash_counts_as_none(user):
    card = factories.ContactFactory(owner=user)
    user.me_card = card
    user.save()

    card.deleted_at = timezone.now()
    card.save()

    assert address_book.me(user) is None


def test_deleting_the_own_card_unsets_it(user):
    card = factories.ContactFactory(owner=user)
    user.me_card = card
    user.save()

    card.delete()
    user.refresh_from_db()

    assert user.me_card is None


def test_the_card_of_another_user_is_not_the_own_card(user):
    stranger = factories.UserFactory(organization=user.organization)
    card = factories.ContactFactory(owner=stranger)
    user.me_card = card
    user.save()

    assert address_book.me(user) is None


@pytest.mark.parametrize("notes", ["", "private"])
def test_sharing_the_own_card_keeps_it(user, notes):
    card = factories.ContactFactory(owner=user, notes=notes)
    user.me_card = card
    user.save()

    shared = card.share_with_organization(by=user)

    user.refresh_from_db()
    assert user.me_card == shared


def test_deleting_the_own_card_keeps_the_overlay_as_own_card(user):
    directory = factories.ContactFactory(owner=None, organization=user.organization)
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )
    user.me_card = directory
    user.save()

    directory.delete()

    user.refresh_from_db()
    assert user.me_card == overlay


def test_sharing_the_own_card_answers_is_me(client, user, monkeypatch):
    monkeypatch.setattr(
        LocalEntitlementsBackend,
        "get_user_entitlements",
        lambda *args, **kwargs: {"can_access": True, "is_admin": True},
    )
    card = factories.ContactFactory(owner=user, notes="private")
    user.me_card = card
    user.save()

    response = client.post(f"{CONTACTS_URL}{card.id}/share/")

    assert response.status_code == 201
    assert response.json()["is_me"] is True


def test_an_overlay_of_a_card_in_the_trash_cannot_become_the_own_card(client, user):
    directory = factories.ContactFactory(
        owner=None, organization=user.organization, deleted_at=timezone.now()
    )
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )

    response = client.post(f"{CONTACTS_URL}{overlay.id}/me/")
    assert response.status_code == 400

    user.refresh_from_db()
    assert user.me_card is None


def test_an_own_card_whose_parent_is_in_the_trash_counts_as_none(user):
    directory = factories.ContactFactory(owner=None, organization=user.organization)
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )
    user.me_card = directory
    user.save()
    directory.deleted_at = timezone.now()
    directory.save()

    assert address_book.me(user) is None


def test_an_overlay_whose_parent_is_in_the_trash_is_not_me(client, user):
    directory = factories.ContactFactory(owner=None, organization=user.organization)
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )
    user.me_card = directory
    user.save()
    directory.deleted_at = timezone.now()
    directory.save()

    assert client.get(f"{CONTACTS_URL}{overlay.id}/").json()["is_me"] is False
