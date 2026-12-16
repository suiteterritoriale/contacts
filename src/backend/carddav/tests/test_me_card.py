"""Tests for the ``me-card`` property of the address book home."""

# pylint: disable=missing-function-docstring,redefined-outer-name

import threading
import time
from xml.etree import ElementTree as ET

from django.db import connection
from django.test import Client
from django.utils import timezone

import pytest

from core import factories, models
from core.enums import ChannelScope
from core.services import user_transactions

from carddav import me_card
from carddav.tests.test_carddav import dav, make_channel
from carddav.xml import CS, D

pytestmark = pytest.mark.django_db

HOME = "/carddav/addressbooks/"
PERSONAL = "/carddav/addressbooks/contacts/"
DIRECTORY = "/carddav/addressbooks/directory/"

PROPFIND_ME_CARD = (
    '<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
    "<d:prop><cs:me-card/></d:prop></d:propfind>"
)


@pytest.fixture
def user():
    return factories.UserFactory(email="user@example.org")


@pytest.fixture
def auth(user):
    _channel, headers = make_channel(user)
    return headers


def set_me_card(href, *extra_props):
    props = f"<cs:me-card><d:href>{href}</d:href></cs:me-card>" + "".join(extra_props)
    return (
        '<d:propertyupdate xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
        f"<d:set><d:prop>{props}</d:prop></d:set></d:propertyupdate>"
    )


REMOVE_ME_CARD = (
    '<d:propertyupdate xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
    "<d:remove><d:prop><cs:me-card/></d:prop></d:remove></d:propertyupdate>"
)


def me_card_href(auth):
    response = dav(Client(), "PROPFIND", HOME, headers=auth, body=PROPFIND_ME_CARD)
    assert response.status_code == 207
    root = ET.fromstring(response.content)
    for propstat in root.iter(D("propstat")):
        element = propstat.find(f"{D('prop')}/{CS('me-card')}")
        if element is not None and propstat.findtext(D("status")).endswith("200 OK"):
            return element.findtext(D("href"))
    return None


def statuses(response):
    """Map each property tag of a PROPPATCH answer to its status code."""
    result = {}
    for propstat in ET.fromstring(response.content).iter(D("propstat")):
        code = int(propstat.findtext(D("status")).split()[1])
        for element in propstat.find(D("prop")):
            result[element.tag] = code
    return result


def test_the_home_has_no_me_card_by_default(auth):
    assert me_card_href(auth) is None


def test_the_home_gives_the_href_of_the_own_card(auth, user):
    card = factories.ContactFactory(owner=user)
    user.me_card = card
    user.save()

    assert me_card_href(auth) == f"{PERSONAL}{card.pk}.vcf"


def test_the_home_gives_a_directory_card_in_the_directory(auth, user):
    card = factories.ContactFactory(owner=None, organization=user.organization)
    user.me_card = card
    user.save()

    assert me_card_href(auth) == f"{DIRECTORY}{card.pk}.vcf"


def test_the_home_gives_the_overlay_of_a_directory_card(auth, user):
    card = factories.ContactFactory(owner=None, organization=user.organization)
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=card
    )
    user.me_card = card
    user.save()

    assert me_card_href(auth) == f"{PERSONAL}{overlay.pk}.vcf"


def test_the_home_hides_an_own_card_whose_parent_is_in_the_trash(auth, user):
    card = factories.ContactFactory(owner=None, organization=user.organization)
    models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=card
    )
    user.me_card = card
    user.save()
    card.deleted_at = timezone.now()
    card.save()

    assert me_card_href(auth) is None


def test_proppatch_sets_the_own_card(auth, user):
    card = factories.ContactFactory(owner=user)

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{card.pk}.vcf"),
    )

    assert response.status_code == 207
    assert statuses(response) == {CS("me-card"): 200}
    user.refresh_from_db()
    assert user.me_card == card


def test_proppatch_stores_the_row_an_overlay_covers(auth, user):
    card = factories.ContactFactory(owner=None, organization=user.organization)
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=card
    )

    dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{overlay.pk}.vcf"),
    )

    user.refresh_from_db()
    assert user.me_card == card


def test_proppatch_removes_the_own_card(auth, user):
    user.me_card = factories.ContactFactory(owner=user)
    user.save()

    response = dav(Client(), "PROPPATCH", HOME, headers=auth, body=REMOVE_ME_CARD)

    assert statuses(response) == {CS("me-card"): 200}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_refuses_an_unknown_card(auth, user):
    stranger = factories.ContactFactory()

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{stranger.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 409}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_changes_nothing_when_one_property_fails(auth, user):
    card = factories.ContactFactory(owner=user)

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(
            f"{PERSONAL}{card.pk}.vcf", "<d:displayname>Mine</d:displayname>"
        ),
    )

    assert statuses(response) == {CS("me-card"): 424, D("displayname"): 403}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_keeps_a_failure_on_a_repeated_property(auth, user):
    own = factories.ContactFactory(owner=user)
    user.me_card = own
    user.save()
    body = (
        '<d:propertyupdate xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
        "<d:set><d:prop><cs:me-card><d:href>"
        f"{PERSONAL}missing.vcf</d:href></cs:me-card></d:prop></d:set>"
        "<d:remove><d:prop><cs:me-card/></d:prop></d:remove>"
        "</d:propertyupdate>"
    )

    response = dav(Client(), "PROPPATCH", HOME, headers=auth, body=body)

    assert statuses(response) == {CS("me-card"): 409}
    user.refresh_from_db()
    assert user.me_card == own


def test_proppatch_accepts_an_absolute_href_of_this_server(auth, user):
    card = factories.ContactFactory(owner=user)

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"http://testserver{PERSONAL}{card.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 200}
    user.refresh_from_db()
    assert user.me_card == card


def test_proppatch_refuses_an_href_of_another_server(auth, user):
    card = factories.ContactFactory(owner=user)

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"https://elsewhere.example{PERSONAL}{card.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 409}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_on_an_address_book_is_refused(auth, user):
    card = factories.ContactFactory(owner=user)

    response = dav(
        Client(),
        "PROPPATCH",
        PERSONAL,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{card.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 403}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_needs_the_write_scope(user):
    card = factories.ContactFactory(owner=user)
    _channel, headers = make_channel(user, scopes=(ChannelScope.CARDDAV_READ.value,))

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=headers,
        body=set_me_card(f"{PERSONAL}{card.pk}.vcf"),
    )

    assert response.status_code == 403


def test_options_lists_proppatch(auth):
    response = dav(Client(), "OPTIONS", HOME, headers=auth)

    assert "PROPPATCH" in response["Allow"]


@pytest.mark.django_db(transaction=True)
def test_proppatch_during_a_share_stores_the_shared_card(auth, user):
    """The card is read again under the user lock, after the share commits."""
    card = factories.ContactFactory(owner=user, notes="private")
    shared = []
    locked = threading.Event()

    def share():
        try:
            with user_transactions.serialize_for_user(user):
                shared.append(card.share_with_organization(user))
                locked.set()
                time.sleep(0.5)
        finally:
            connection.close()

    thread = threading.Thread(target=share)
    thread.start()
    locked.wait()
    dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{card.pk}.vcf"),
    )
    thread.join()

    user.refresh_from_db()
    assert user.me_card == shared[0]


def test_proppatch_refuses_an_overlay_of_a_card_in_the_trash(auth, user):
    directory = factories.ContactFactory(
        owner=None, organization=user.organization, deleted_at=timezone.now()
    )
    overlay = models.Contact.objects.create(
        owner=user, organization=user.organization, overlay_of=directory
    )

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{overlay.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 409}
    user.refresh_from_db()
    assert user.me_card is None


def test_proppatch_refuses_a_card_gone_under_the_lock(auth, user, monkeypatch):
    """The card was found, then a share deleted it before the user lock."""
    card = factories.ContactFactory(owner=user, notes="")
    monkeypatch.setattr(me_card, "_card_at", lambda view, value: card)
    card.share_with_organization(user)

    response = dav(
        Client(),
        "PROPPATCH",
        HOME,
        headers=auth,
        body=set_me_card(f"{PERSONAL}{card.pk}.vcf"),
    )

    assert statuses(response) == {CS("me-card"): 409}
    user.refresh_from_db()
    assert user.me_card is None
