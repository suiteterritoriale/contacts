"""Lock order of the writes that move the user's own card."""

# pylint: disable=missing-function-docstring

import threading
import time

from django.db import DatabaseError, connection, transaction

import pytest

from core import factories
from core.services import user_transactions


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
