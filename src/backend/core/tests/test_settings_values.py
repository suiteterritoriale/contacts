"""Tests for the dict settings read from the environment."""

import pytest

from contacts.settings import DictValue


def test_dict_value_reads_json() -> None:
    """A dict setting accepts JSON, as a deployment tool renders it."""
    value = DictValue({}, late_binding=True)

    assert value.to_python('{"search": {"enabled": true}, "kinds": ["share"]}') == {
        "search": {"enabled": True},
        "kinds": ["share"],
    }


def test_dict_value_reads_a_python_literal() -> None:
    """A dict setting accepts a Python literal."""
    value = DictValue({}, late_binding=True)

    assert value.to_python("{'search': {'enabled': True}}") == {
        "search": {"enabled": True}
    }


def test_dict_value_reads_an_empty_value() -> None:
    """An empty value gives an empty dict."""
    value = DictValue({}, late_binding=True)

    assert value.to_python("") == {}


@pytest.mark.parametrize("raw", ['["a", "b"]', "[1, 2]", "null", "not a dict"])
def test_dict_value_refuses_what_is_not_a_dict(raw: str) -> None:
    """A value that is not a dict, in either form, raises."""
    value = DictValue({}, late_binding=True)

    with pytest.raises(ValueError):
        value.to_python(raw)
