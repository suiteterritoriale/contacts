"""POST /external_api/v1.0/interactions/history/: the past another app knows."""

import datetime
import random

from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories, models
from core.services import correspondents, interactions, search

from .conftest import contact, group

pytestmark = pytest.mark.django_db

URL = "/external_api/v1.0/interactions/history/"


def _days_ago(age):
    return timezone.now() - datetime.timedelta(days=age)


def _history(email, *ages, people=1, **extra):
    """The history of *email*, with one event per age in days."""
    return {
        "email": email,
        "count": len(ages),
        "last_at": _days_ago(min(ages)).isoformat(),
        "recent": [
            {"at": _days_ago(age).isoformat(), "people": people}
            for age in ages
            if age <= 365
        ],
        **extra,
    }


def _one_date(email, at):
    """A history of one event, at the date *at*."""
    return {"email": email, "count": 1, "last_at": at, "recent": [{"at": at}]}


@pytest.fixture(name="channel")
def fixture_channel(user):
    """A channel of the user's organization that may report interactions."""
    return factories.ChannelFactory(
        user=None,
        organization=user.organization,
        scope_level="organization",
        settings={"scopes": ["interactions:write"]},
    )


@pytest.fixture(name="post")
def fixture_post(user, channel):
    """Send items as the history of *user*, and check the status."""

    def post(*items, expected=204, **body):
        response = APIClient().post(
            URL,
            {
                "kind": "email_sent",
                "on_behalf_of": user.email,
                "items": items,
                **body,
            },
            format="json",
            HTTP_X_CHANNEL_ID=str(channel.pk),
            HTTP_X_API_KEY=channel.raw_api_key,
        )
        assert response.status_code == expected, response.content[:500]
        return response

    return post


def _state(user):
    """The count and the score, decayed to now, of each row of *user*."""
    now = timezone.now()
    return {
        str(row.correspondent.value if row.correspondent else row.contact.full_name): (
            row.count,
            pytest.approx(
                models.Interaction.decayed(row.score, row.last_interaction_at, now),
                abs=1e-4,
            ),
        )
        for row in models.Interaction.objects.filter(user=user)
    }


def _names(rows):
    return [getattr(row, "value", None) or row.full_name for _kind, row in rows]


# -- What a history gives --


def test_a_history_gives_count_score_and_date(post, user):
    """The count, the score and the date come from the history."""
    post(_history("bob@example.org", 0, 30, 60, name="Bob"))

    row = models.Interaction.objects.get(user=user)
    assert (row.correspondent.value, row.correspondent.name) == (
        "bob@example.org",
        "Bob",
    )
    assert row.count == 3
    assert row.score == pytest.approx(1.75, abs=1e-3)
    assert timezone.now() - row.last_interaction_at < datetime.timedelta(minutes=1)


@pytest.mark.parametrize("extra", [{}, {"recent": []}])
def test_without_recent_dates_the_last_one_counts(post, user, extra):
    """Without recent dates, last_at is one event with one person."""
    post(
        {
            "email": "bob@example.org",
            "count": 7,
            "last_at": _days_ago(30).isoformat(),
            **extra,
        }
    )

    assert _state(user) == {"bob@example.org": (7, 0.5)}


def test_a_history_names_a_known_address_without_a_name(post, user):
    """A known address without a name gets one. A name stays."""
    correspondents.collect(user, "bob@example.org")
    correspondents.collect(user, "eve@example.org", name="Eve")

    post(
        _history("bob@example.org", 0, name="Bob"),
        _history("eve@example.org", 0, name="Other"),
    )

    names = models.Correspondent.objects.order_by("value").values_list("name")
    assert list(names) == [("Bob",), ("Eve",)]


def test_a_mass_event_weighs_less(post, user):
    """In an event with 50 people, each one weighs less."""
    post(_history("bob@example.org", 0, people=50))

    assert _state(user) == {"bob@example.org": (1, 0.2)}


def test_the_users_own_address_is_ignored(post, user):
    """The address of the user gets no history."""
    post(_history(user.email.upper(), 0))

    assert not models.Interaction.objects.exists()
    assert not models.Correspondent.objects.exists()


def test_a_kind_that_does_not_collect_keeps_no_new_address(post, user):
    """A history of emails received only counts on the known addresses."""
    correspondents.collect(user, "bob@example.org")

    post(
        _history("bob@example.org", 0),
        _history("spam@example.org", 0),
        kind="email_received",
    )

    assert _state(user) == {"bob@example.org": (1, 0.2)}


# -- The higher value stays --


def test_sending_it_again_changes_nothing(post, user):
    """The same call has no effect the second time."""
    item = _history("bob@example.org", 1, 30, 400)
    post(item)
    before = _state(user)

    post(item)

    assert _state(user) == before
    assert before["bob@example.org"][0] == 3


def test_live_reports_are_not_counted_twice(post, user):
    """The history can contain events already reported one by one."""
    bob = {"type": "email", "value": "bob@example.org"}
    interactions.record(user, "email_sent", [bob])

    post(_history("bob@example.org", 0, 30))  # the live one, and one before
    assert _state(user) == {"bob@example.org": (2, 1.5)}

    interactions.record(user, "email_sent", [bob])
    assert _state(user) == {"bob@example.org": (3, 2.5)}


def test_it_never_lowers_a_value(post, user):
    """A row with more than the history keeps what it has."""
    bob = {"type": "email", "value": "bob@example.org"}
    for _ in range(5):
        interactions.record(user, "share", [bob])
    last = models.Interaction.objects.get().last_interaction_at

    post(_history("bob@example.org", 10))

    assert _state(user) == {"bob@example.org": (5, 5)}
    assert models.Interaction.objects.get().last_interaction_at == last


def test_batches_and_reruns_agree_with_the_events_one_by_one(post, user):
    """The score of a history is the one of its events, however it is sent."""
    rnd = random.Random(5)
    ages = {
        f"a{i}@example.org": [rnd.uniform(0, 360) for _ in range(rnd.randint(1, 30))]
        for i in range(40)
    }
    items = [_history(email, *days) for email, days in ages.items()]

    for start in range(0, 40, 15):
        post(*items[start : start + 15])
    rnd.shuffle(items)
    post(*items)

    assert _state(user) == {
        email: (
            len(days),
            pytest.approx(sum(0.5 ** (day / 30) for day in days), abs=1e-3).expected,
        )
        for email, days in ages.items()
    }


# -- The row behind an address --


def test_the_addresses_of_a_contact_add_up(post, user):
    """Two addresses of a contact are two parts of one history."""
    contact(user, full_name="Bob", emails=("bob@example.org", "bob@home.example"))
    items = (_history("bob@example.org", 0), _history("bob@home.example", 30))

    for _ in range(2):
        post(*items)

    assert _state(user) == {"Bob": (2, 1.5)}
    assert not models.Correspondent.objects.exists()


def test_one_address_written_in_two_ways_adds_up(post, user):
    """Addresses that differ only by their case are one address."""
    items = (
        _history("Bob@example.org", 0),
        _history("bob@example.org", 30, name="Bob"),
    )

    for _ in range(2):
        post(*items)

    assert _state(user) == {"bob@example.org": (2, 1.5)}
    assert models.Correspondent.objects.get().name == "Bob"


def test_a_pending_merge_does_not_count_it_twice(post, user):
    """An address that became a contact merges before the history counts."""
    item = _history("bob@example.org", 0, 30)
    post(item)
    contact(user, full_name="Bob", emails=("bob@example.org",))  # its task is lost

    post(item)
    correspondents.reconcile(user)

    assert _state(user) == {"Bob": (2, 1.5)}


def test_a_group_gets_the_history_of_its_address(post, user):
    """The address of a shared mailbox counts for the group."""
    team = group(user, name="Team", email="team@example.org")

    post(_history("team@example.org", 0))

    assert models.Interaction.objects.get().group == team


# -- The ranking --


def test_an_old_history_comes_after_the_favorites(post, user):
    """A pick of more than 180 days does not come before a favorite."""
    favorite = contact(user, full_name="Dupont Favori", emails=("fav@example.org",))
    favorite.favorited_by.add(user)

    post(
        _history("ancien@example.org", 181, name="Dupont Ancien"),
        _history("recent@example.org", 179, name="Dupont Recent"),
    )

    assert _names(search.search(user, "dupont")) == [
        "recent@example.org",
        "Dupont Favori",
        "ancien@example.org",
    ]
    assert _names(search.search(user, "")) == ["recent@example.org"]


@pytest.mark.parametrize("year", ["0001", "1930", "1970", "2035", "2150", "9999"])
def test_any_date_keeps_everything_working(post, user, year):
    """A wrong Date header breaks neither the search nor the web app."""
    post(
        _one_date("odd@example.org", f"{year}-01-02T00:00:00Z"),
        _history("bob@example.org", 0, 1),
    )

    assert _names(search.search(user, "example"))[0] == "bob@example.org"
    client = APIClient()
    client.force_login(user)
    listed = client.get("/api/v1.0/correspondents/").json()["results"]
    assert len(listed) == 2
    latest = models.Interaction.objects.latest("last_interaction_at")
    assert latest.last_interaction_at <= timezone.now()


def test_an_event_long_before_the_last_one_keeps_the_list_working(post, user):
    """The score is almost 0, and its rank is too small for PostgreSQL."""
    post(
        {
            "email": "odd@example.org",
            "count": 1,
            "last_at": "1970-01-01T00:00:00Z",
            "recent": [{"at": "1904-01-01T00:00:00Z"}],
        },
        _history("bob@example.org", 0),
    )

    client = APIClient()
    client.force_login(user)
    listed = client.get("/api/v1.0/correspondents/").json()["results"]
    assert [row["email"] for row in listed] == ["bob@example.org", "odd@example.org"]


# -- What is refused --


@pytest.mark.parametrize("case", ["unknown", "inactive", "ambiguous"])
def test_a_user_who_does_not_resolve_has_a_code(post, user, case):
    """The caller can tell an unknown user from the other refusals."""
    name = user.email
    if case == "unknown":
        name = "nobody@brigny.example"
    elif case == "inactive":
        models.User.objects.update(is_active=False)
    else:
        factories.UserFactory(email=user.email)

    response = post(_history("bob@example.org", 0), on_behalf_of=name, expected=403)

    assert response.json()["errors"][0]["code"] == "unknown_user"


@pytest.mark.parametrize(
    "items",
    [
        [_history(f"a{i}@example.org", 1) for i in range(501)],
        [_history("a@example.org", *[1] * 10_001)],
        [_history("a@example.org", 1), {"email": "bad"}],
        [_history("a@example.org", 1, people=10**400)],
        [_history("a@example.org", 1, count=2**31 - 1)],
    ],
    ids=["501 addresses", "10001 dates", "invalid item", "people", "count"],
)
def test_a_refused_call_writes_nothing(post, items):
    """A call is taken whole or not at all."""
    post(*items, expected=400)

    assert not models.Interaction.objects.exists()
    assert not models.Correspondent.objects.exists()


def test_the_highest_counts_fit_on_one_row(post, user):
    """The counts of 500 addresses can go to one contact."""
    addresses = [f"a{i}@example.org" for i in range(500)]
    contact(user, full_name="Bob", emails=addresses)

    post(*[_history(address, 1, count=4_000_000) for address in addresses])

    assert models.Interaction.objects.get().count == 2_000_000_000


def test_a_kind_that_the_channel_may_not_report_is_refused(post):
    """The channel kinds apply, and their refusal is not an unknown user."""
    response = post(_history("a@example.org", 1), kind="share", expected=403)

    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert not models.Interaction.objects.exists()


@pytest.mark.parametrize("kind", ["unknown", None])
def test_a_known_kind_is_required(post, kind):
    """The kind has no default here."""
    post(_history("a@example.org", 1), kind=kind, expected=400)


def test_a_user_token_is_refused(api):
    """The endpoint takes no user token."""
    body = {"kind": "email_sent", "items": [_history("bob@example.org", 0)]}

    assert api.post(URL, body, format="json").status_code == 401


def test_a_channel_without_the_scope_is_refused(post, channel):
    """A channel needs interactions:write."""
    channel.scopes = ["contacts:read"]
    channel.save()

    response = post(_history("bob@example.org", 0), expected=403)

    assert response.json()["errors"][0]["code"] == "permission_denied"
