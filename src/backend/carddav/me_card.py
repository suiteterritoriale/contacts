"""The ``me-card`` property of the address book home.

Apple clients read and write the user's own card as ``CS:me-card`` on the
address book home. Its value is the href of the card. Contacts stores it
as ``User.me_card``.

``PROPPATCH`` changes only this property, and only on the home. Any other
property is refused with ``403``. A ``me-card`` that names no card, or a
card in the trash, gets ``409``. The update is atomic (RFC 4918 9.2): if a
property fails, nothing changes. Each failed property keeps its own
status. The properties that do not fail get ``424``.
"""

from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from core.enums import Scope
from core.services import address_book

from carddav import storage
from carddav.xml import CS, D, multistatus

ME_CARD = CS("me-card")

OK = "HTTP/1.1 200 OK"
FORBIDDEN = "HTTP/1.1 403 Forbidden"
CONFLICT = "HTTP/1.1 409 Conflict"
FAILED_DEPENDENCY = "HTTP/1.1 424 Failed Dependency"

# A PROPPATCH body with no operation on me-card.
_UNCHANGED = object()


def book_of(user, card):
    """The address book that shows *card* to *user*."""
    personal = (
        card.owner_id == user.pk and card.scope == Scope.PERSONAL and not card.source
    )
    return storage.PERSONAL if personal else storage.DIRECTORY


def href(user, base):
    """The href of the user's own card, or None."""
    card = address_book.me_card(user)
    if card is None:
        return None
    book = book_of(user, card)
    [name] = storage.removed_names(user, book, [card.pk])
    return storage.card_href(base, book, name)


def prop_me_card(view, tag, kind, book, contact):  # pylint: disable=unused-argument
    """The ``me-card`` property of the address book home."""
    if kind != "home":
        return None
    value = href(view.user, view.base)
    if value is None:
        return None
    element = ET.Element(tag)
    ET.SubElement(element, D("href")).text = value
    return element


def _card_at(view, value):
    """The contact at the href *value*, as the user sees it, or None."""
    parts = urlsplit(value or "")
    request = view.request
    if parts.netloc and (
        parts.scheme != request.scheme or parts.netloc != request.get_host()
    ):
        return None
    path = unquote(parts.path)
    prefix = f"{view.base}addressbooks/"
    if not path.startswith(prefix):
        return None
    book, _slash, name = path.removeprefix(prefix).partition("/")
    if book not in storage.ADDRESS_BOOKS or not name or "/" in name:
        return None
    return storage.find_card(view.user, book, name)


def _updates(root):
    """The ``(tag, element, is_set)`` of each property in a propertyupdate."""
    if root is None or root.tag != D("propertyupdate"):
        raise ValueError("PROPPATCH needs a propertyupdate body")
    for operation in root:
        if operation.tag not in (D("set"), D("remove")):
            continue
        for prop in operation.findall(D("prop")):
            for element in prop:
                yield element.tag, element, operation.tag == D("set")


def proppatch(view, root, *, on_home):
    """Apply a ``PROPPATCH`` body. Return the ``multistatus`` element."""
    statuses = {}
    # None clears the own card. A contact sets it.
    new_card = _UNCHANGED
    for tag, element, is_set in _updates(root):
        if tag != ME_CARD or not on_home:
            status = FORBIDDEN
        else:
            new_card = _card_at(view, element.findtext(D("href"))) if is_set else None
            status = CONFLICT if is_set and new_card is None else OK
        # A property that fails keeps its failure, also when a later
        # operation on it succeeds.
        if statuses.get(tag, OK) == OK:
            statuses[tag] = status

    if any(status != OK for status in statuses.values()):
        statuses = {
            tag: FAILED_DEPENDENCY if status == OK else status
            for tag, status in statuses.items()
        }
    elif new_card is None:
        view.user.me_card = None
        view.user.save(update_fields=["me_card"])
    elif new_card is not _UNCHANGED:
        # The helper reads the card again under the user lock: a share can
        # turn it into an overlay or delete it meanwhile.
        stored = address_book.set_me_card(view.user, new_card.pk)
        if stored is None or address_book.in_trash(stored):
            statuses[ME_CARD] = CONFLICT
    return _property_response(view.request.path, statuses)


def _property_response(path, statuses):
    """The ``multistatus`` of *path*, with one ``propstat`` for each status."""
    response = multistatus()
    ET.SubElement(ET.SubElement(response, D("response")), D("href")).text = path
    by_status = {}
    for tag, status in statuses.items():
        by_status.setdefault(status, []).append(tag)
    for status, tags in by_status.items():
        propstat = ET.SubElement(response[0], D("propstat"))
        prop = ET.SubElement(propstat, D("prop"))
        for tag in tags:
            ET.SubElement(prop, tag)
        ET.SubElement(propstat, D("status")).text = status
    return response
