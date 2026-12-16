"""Migrations that change data or constraints: forward and back."""

# pylint: disable=missing-function-docstring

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
