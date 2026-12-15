"""The external API has its own schema, kept out of the web app's."""

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_the_external_schema_lists_the_external_endpoints():
    """The external schema lists the external endpoints."""
    schema = APIClient().get("/external_api/v1.0/swagger.json").json()

    assert set(schema["paths"]) == {
        "/external_api/v1.0/search/",
        "/external_api/v1.0/interactions/",
        "/external_api/v1.0/groups/{group_id}/members/",
        "/external_api/v1.0/contacts/",
        "/external_api/v1.0/contacts/{uid}/",
    }
    card = schema["components"]["schemas"]["Card"]
    assert card["discriminator"]["propertyName"] == "kind"
    assert set(card["discriminator"]["mapping"]) == {"individual", "group"}
    contact_card = schema["components"]["schemas"]["ContactCard"]["properties"]
    assert {"@type", "version", "uid", "kind", "name", "emails"} <= set(contact_card)
    assert "numerique.gouv.fr:isOrg" in contact_card


def test_the_web_app_schema_does_not_list_them():
    """The web app schema does not list them."""
    schema = APIClient().get("/api/v1.0/swagger.json").json()

    assert not [path for path in schema["paths"] if "external_api" in path]


def test_the_contact_change_body_has_nullable_optional_properties():
    """Each property of a change is optional, and null clears it."""
    schema = APIClient().get("/external_api/v1.0/swagger.json").json()

    operation = schema["paths"]["/external_api/v1.0/contacts/{uid}/"]["patch"]
    ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    body = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    assert not body.get("required")
    assert {"name", "emails", "titles", "numerique.gouv.fr:formOfAddress"} <= set(
        body["properties"]
    )
    assert not {"media", "phones", "addresses", "links"} & set(body["properties"])
    assert body["properties"]["emails"]["nullable"] is True
    response = operation["responses"]["200"]["content"]["application/json"]
    assert response["schema"]["$ref"].endswith("/ContactCard")
