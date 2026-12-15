"""Migrations that change data or constraints: forward and back."""

# pylint: disable=missing-function-docstring

import importlib
from unittest import mock

from django.core.management import call_command
from django.utils import timezone

import pytest

from core import factories, models
from core.services import correspondents


@pytest.mark.django_db(transaction=True)
def test_the_correspondent_migration_rolls_back_after_a_collection():
    """The rollback loses the collected addresses, and keeps the contact scores."""
    user = factories.UserFactory()
    sam = factories.ContactFactory(owner=user)
    for target in (
        {"contact": sam},
        {"correspondent": correspondents.collect(user, "x@example.org")},
    ):
        models.Interaction.add(user, weight=1.0, count=1, at=timezone.now(), **target)

    call_command("migrate", "core", "0001", verbosity=0)
    call_command("migrate", verbosity=0)

    interaction = models.Interaction.objects.get()
    assert interaction.contact == sam
    assert not models.Correspondent.objects.exists()

    models.Contact.objects.all().delete()
    models.User.objects.all().delete()


@pytest.mark.django_db(transaction=True)
def test_the_photo_migration_fills_what_save_writes():
    """The database computes the same hash and URL as Contact.save()."""
    user = factories.UserFactory()
    rows = [
        factories.ContactFactory(owner=user, photo=photo)
        for photo in (
            "data:image/png;base64,iVBORw0KGgo=",
            "https://cdn.example/ada.png",
            "",
            "data:image/gif;base64,R0lGODlh",
        )
    ]
    saved = {row.pk: (row.photo_hash, row.photo_url) for row in rows}
    assert saved[rows[0].pk][0] and saved[rows[1].pk] == ("", rows[1].photo)

    call_command("migrate", "core", "0002", verbosity=0)
    backfill = importlib.import_module(
        "core.migrations.0004_backfill_contact_photo_hash_and_url"
    )
    with mock.patch.object(backfill, "BATCH_SIZE", 1):
        call_command("migrate", verbosity=0)

    filled = {
        pk: (digest, url)
        for pk, digest, url in models.Contact.objects.values_list(
            "pk", "photo_hash", "photo_url"
        )
    }
    assert filled == saved

    models.Contact.objects.all().delete()
    models.User.objects.all().delete()
