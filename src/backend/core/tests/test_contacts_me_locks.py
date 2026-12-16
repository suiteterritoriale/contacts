"""Lock order of the writes that move the user's own card."""

# pylint: disable=missing-function-docstring

import threading
import time

from django.db import DatabaseError, connection, transaction
from django.test.utils import CaptureQueriesContext

import pytest

from core import factories, models
from core.services import address_book, user_transactions


def run_in_thread(target, errors):
    def run():
        try:
            target()
        except DatabaseError as error:
            errors.append(error)
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    return thread


@pytest.mark.django_db(transaction=True)
def test_sharing_the_own_card_waits_for_the_user_lock():
    """Share takes the user lock before the CardDAV journal, as add me does."""
    user = factories.UserFactory()
    card = factories.ContactFactory(owner=user, notes="private")
    user.me_card = card
    user.save()
    locked = threading.Event()
    errors = []

    def add_me():
        with user_transactions.serialize_for_user(user):
            locked.set()
            time.sleep(0.5)
            factories.ContactFactory(owner=None, organization=user.organization)

    def share():
        locked.wait()
        time.sleep(0.1)
        with transaction.atomic():
            card.share_with_organization(user)

    threads = [run_in_thread(add_me, errors), run_in_thread(share, errors)]
    for thread in threads:
        thread.join()

    assert not errors


@pytest.mark.django_db(transaction=True)
def test_setting_the_own_card_during_a_share_stores_the_shared_card():
    """The contact is read under the user lock, after the share commits."""
    user = factories.UserFactory()
    card = factories.ContactFactory(owner=user, notes="private")
    shared = []
    locked = threading.Event()
    errors = []

    def share():
        with user_transactions.serialize_for_user(user):
            shared.append(card.share_with_organization(user))
            locked.set()
            time.sleep(0.5)

    def set_me_card():
        locked.wait()
        address_book.set_me_card(models.User.objects.get(pk=user.pk), card.pk)

    threads = [run_in_thread(share, errors), run_in_thread(set_me_card, errors)]
    for thread in threads:
        thread.join()

    assert not errors
    user.refresh_from_db()
    assert user.me_card == shared[0]


@pytest.mark.django_db
def test_users_with_the_me_card_are_locked_in_primary_key_order():
    """Two calls with sets that overlap take the locks in the same order."""
    users = factories.UserFactory.create_batch(3)
    organization = users[0].organization
    models.User.objects.filter(pk__in=[u.pk for u in users]).update(
        organization=organization
    )
    card = factories.ContactFactory(owner=None, organization=organization)
    models.User.objects.filter(pk__in=[u.pk for u in users]).update(me_card=card)

    with CaptureQueriesContext(connection) as queries:
        models.User.objects.lock_with_me_card([card.pk])

    (sql,) = [
        q["sql"] for q in queries.captured_queries if "FOR NO KEY UPDATE" in q["sql"]
    ]
    assert " ORDER BY " in sql
