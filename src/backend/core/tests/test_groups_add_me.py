"""Tests for adding one's own card to a group."""

# pylint: disable=missing-function-docstring,redefined-outer-name,unused-argument

from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories, models
from core.entitlements.backends.local import LocalEntitlementsBackend
from core.services import user_transactions

pytestmark = pytest.mark.django_db

GROUPS_URL = "/api/v1.0/groups/"


@pytest.fixture
def user():
    return factories.UserFactory(email="me@example.org", full_name="Camille Martin")


@pytest.fixture
def client(user):
    client = APIClient()
    client.force_login(user)
    return client


@pytest.fixture
def admins(monkeypatch):
    """The subs of the users ``is_admin`` grants; everyone else is not."""
    subs = set()

    def entitlements(self, user_sub, user_email, user_info=None, force_refresh=False):  # pylint: disable=unused-argument
        return {"can_access": True, "is_admin": user_sub in subs}

    monkeypatch.setattr(LocalEntitlementsBackend, "get_user_entitlements", entitlements)
    return subs


def add_me(client, group):
    return client.post(f"{GROUPS_URL}{group.id}/add-me/")


def test_add_me_creates_a_card_from_the_account(client, user):
    group = factories.ContactGroupFactory(owner=user)

    assert add_me(client, group).status_code == 204

    card = group.members.get()
    assert card.owner == user
    assert card.full_name == "Camille Martin"
    assert card.email_values == ["me@example.org"]


def test_add_me_uses_the_card_the_user_has(client, user):
    group = factories.ContactGroupFactory(owner=user)
    mine = factories.ContactFactory(
        owner=user, emails=[{"type": "work", "value": "Me@Example.org"}]
    )

    assert add_me(client, group).status_code == 204
    assert add_me(client, group).status_code == 204

    assert list(group.members.all()) == [mine]
    assert models.Contact.objects.filter(owner=user).count() == 1


def test_add_me_to_a_shared_group_uses_the_directory_card(client, user, admins):
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )

    assert add_me(client, group).status_code == 204
    assert list(group.members.all()) == [directory]


def test_add_me_to_a_shared_group_skips_a_personal_card(client, user, admins):
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    factories.ContactFactory(
        owner=user, emails=[{"type": "home", "value": "me@example.org"}]
    )
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )

    assert add_me(client, group).status_code == 204
    assert list(group.members.all()) == [directory]


def test_add_me_to_a_shared_group_skips_an_overlay_of_a_personal_card(
    client, user, admins
):
    """An overlay of a synced personal card is not a directory card."""
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    synced = factories.ContactFactory(
        owner=user,
        source="sync",
        external_id="1",
        emails=[{"type": "home", "value": "me@example.org"}],
    )
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=synced
    )
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )

    assert add_me(client, group).status_code == 204
    assert list(group.members.all()) == [directory]


def test_add_me_to_a_shared_group_without_a_directory_card(client, user, admins):
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)

    response = add_me(client, group)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "missing_directory_card"
    assert not group.members.exists()
    assert not models.Contact.objects.filter(owner=user).exists()


def test_add_me_refuses_a_read_only_group(client, user, admins):
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)

    assert add_me(client, group).status_code == 403


def test_add_me_uses_the_own_card_first(client, user):
    group = factories.ContactGroupFactory(owner=user)
    factories.ContactFactory(
        owner=user, emails=[{"type": "work", "value": "me@example.org"}]
    )
    own = factories.ContactFactory(owner=user, emails=[])
    user.me_card = own
    user.save()

    assert add_me(client, group).status_code == 204
    assert list(group.members.all()) == [own]


def test_add_me_sets_the_own_card(client, user):
    group = factories.ContactGroupFactory(owner=user)

    assert add_me(client, group).status_code == 204

    user.refresh_from_db()
    assert user.me_card == group.members.get()


def test_add_me_to_a_shared_group_skips_a_personal_own_card(client, user, admins):
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    personal = factories.ContactFactory(owner=user, emails=[])
    user.me_card = personal
    user.save()
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )

    assert add_me(client, group).status_code == 204

    assert list(group.members.all()) == [directory]
    user.refresh_from_db()
    assert user.me_card == personal


def test_add_me_shows_the_card(client, user):
    group = factories.ContactGroupFactory(owner=user)
    mine = factories.ContactFactory(
        owner=user, emails=[{"type": "work", "value": "me@example.org"}]
    )

    response = client.get(f"{GROUPS_URL}{group.id}/add-me/")

    assert response.status_code == 200
    assert response.json()["contact"]["id"] == str(mine.id)


def test_add_me_shows_no_card_without_one(client, user):
    group = factories.ContactGroupFactory(owner=user)

    response = client.get(f"{GROUPS_URL}{group.id}/add-me/")

    assert response.status_code == 200
    assert response.json() == {"contact": None}
    assert not models.Contact.objects.filter(owner=user).exists()


def test_add_me_shows_only_a_directory_card_for_a_shared_group(client, user):
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    factories.ContactFactory(
        owner=user, emails=[{"type": "home", "value": "me@example.org"}]
    )

    response = client.get(f"{GROUPS_URL}{group.id}/add-me/")

    assert response.json() == {"contact": None}


def test_add_me_shows_the_own_card_first(client, user):
    group = factories.ContactGroupFactory(owner=user)
    factories.ContactFactory(
        owner=user, emails=[{"type": "work", "value": "me@example.org"}]
    )
    own = factories.ContactFactory(owner=user, emails=[])
    user.me_card = own
    user.save()

    response = client.get(f"{GROUPS_URL}{group.id}/add-me/")

    assert response.json()["contact"]["id"] == str(own.id)


def test_add_me_replaces_an_own_card_in_the_trash(client, user):
    group = factories.ContactGroupFactory(owner=user)
    trashed = factories.ContactFactory(owner=user, emails=[], deleted_at=timezone.now())
    user.me_card = trashed
    user.save()

    assert add_me(client, group).status_code == 204

    user.refresh_from_db()
    assert user.me_card == group.members.get()


def test_add_me_keeps_an_own_card_set_meanwhile(client, user, monkeypatch):
    """A card set by another request before the lock is not replaced."""
    group = factories.ContactGroupFactory(owner=user)
    chosen = factories.ContactFactory(owner=user, emails=[])
    serialize = user_transactions.serialize_for_user

    def set_then_lock(acting_user):
        models.User.objects.filter(pk=acting_user.pk).update(me_card=chosen)
        return serialize(acting_user)

    monkeypatch.setattr(user_transactions, "serialize_for_user", set_then_lock)

    assert add_me(client, group).status_code == 204

    user.refresh_from_db()
    assert user.me_card == chosen
    assert list(group.members.all()) == [chosen]


def test_add_me_head_changes_nothing(client, user):
    group = factories.ContactGroupFactory(owner=user)

    assert client.head(f"{GROUPS_URL}{group.id}/add-me/").status_code == 200

    assert not group.members.exists()
    assert not models.Contact.objects.filter(owner=user).exists()


def test_add_me_shows_only_the_labels_of_the_user(client, user):
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )
    colleague = factories.UserFactory(organization=user.organization)
    label = models.ContactLabel.objects.create(owner=colleague, name="Private")
    directory.labels.add(label)

    response = client.get(f"{GROUPS_URL}{group.id}/add-me/")

    assert response.json()["contact"]["id"] == str(directory.id)
    assert str(label.id) not in str(response.json())


def test_add_me_skips_an_overlay_of_a_card_in_the_trash(client, user):
    group = factories.ContactGroupFactory(owner=user)
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
        deleted_at=timezone.now(),
    )
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )

    assert add_me(client, group).status_code == 204

    member = group.members.get()
    assert member != directory
    user.refresh_from_db()
    assert user.me_card == member


def test_add_me_replaces_an_own_card_whose_parent_is_in_the_trash(client, user):
    group = factories.ContactGroupFactory(owner=user)
    directory = factories.ContactFactory(
        owner=None, organization=user.organization, emails=[]
    )
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )
    user.me_card = directory
    user.save()
    directory.deleted_at = timezone.now()
    directory.save()

    assert add_me(client, group).status_code == 204

    member = group.members.get()
    assert member != directory
    user.refresh_from_db()
    assert user.me_card == member


def overlay_of_a_card_in_the_trash(user):
    directory = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
        deleted_at=timezone.now(),
    )
    return models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )


def test_add_me_finds_a_valid_card_after_one_in_the_trash(client, user):
    group = factories.ContactGroupFactory(owner=user)
    overlay_of_a_card_in_the_trash(user)
    valid = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )

    assert add_me(client, group).status_code == 204

    assert list(group.members.all()) == [valid]


def test_add_me_to_a_shared_group_finds_a_valid_card_after_one_in_the_trash(
    client, user, admins
):
    admins.add(user.sub)
    group = factories.ContactGroupFactory(owner=None, organization=user.organization)
    overlay_of_a_card_in_the_trash(user)
    valid = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        emails=[{"type": "work", "value": "me@example.org"}],
    )

    assert add_me(client, group).status_code == 204

    assert list(group.members.all()) == [valid]


def test_add_me_without_an_account_email(client, user):
    user.email = ""
    user.save()
    group = factories.ContactGroupFactory(owner=user)

    response = add_me(client, group)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "missing_account_email"
    assert not group.members.exists()
