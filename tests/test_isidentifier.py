"""Tests for the plugin's variable name check."""
import pytest

from . import reconstructed


@pytest.mark.parametrize("name", ["a", "_a1", "match", "print"])
def test_valid(name):
    """ASCII identifiers that are not keywords are valid, soft keywords and \
            builtins included."""
    assert reconstructed.isidentifier(name)


@pytest.mark.parametrize("name", ["é"])
def test_non_ascii(name):
    """Python identifiers with non-ASCII characters are invalid."""
    assert name.isidentifier()
    assert not reconstructed.isidentifier(name)


@pytest.mark.parametrize("name", ["if", "None"])
def test_keyword(name):
    """Python keywords, ``True``, ``False`` and ``None`` included, are invalid."""
    assert not reconstructed.isidentifier(name)


@pytest.mark.parametrize("value", [None, 1, True, b"abc", ["abc"], {"abc": 1}])
def test_not_string(value):
    """Values that are not strings are invalid."""
    assert not reconstructed.isidentifier(value)
