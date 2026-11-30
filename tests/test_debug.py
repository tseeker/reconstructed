"""Unit tests for the ``debug`` instruction."""
import pytest
from unittest import mock
from ansible.errors import AnsibleParserError
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from . import reconstructed, trust_as_template


@pytest.fixture
def instr():
    """Create a ``debug`` instruction that uses a real templar."""
    return reconstructed.RciDebug(
        mock.MagicMock(), Templar(loader=DataLoader()), mock.MagicMock()
    )


@pytest.fixture
def context():
    """Create a mock execution context."""
    c = mock.MagicMock()
    c.variables = reconstructed.VariableStorage({"value": 12})
    return c


def test_parse_missing_message(instr):
    """A ``debug`` instruction without a message is rejected."""
    with pytest.raises(AnsibleParserError):
        instr.parse_action({"action": "debug"})


def test_parse_message(instr):
    """The message is stored, and appears in the representation."""
    instr.parse_action({"action": "debug", "msg": "abc"})
    #
    assert instr._message == "abc"
    assert instr.repr_instruction_only() == "debug(msg='abc')"


def test_parse_instruction():
    """The ``debug`` action is known to the parser."""
    instr = reconstructed.parse_instruction(
        mock.MagicMock(),
        Templar(loader=DataLoader()),
        mock.MagicMock(),
        {"action": "debug", "msg": "abc"},
    )
    #
    assert isinstance(instr, reconstructed.RciDebug)


def test_execute(instr, context):
    """The templated message is displayed on the standard error with the \
            host's name, and the execution continues."""
    instr.parse_action(
        {"action": "debug", "msg": trust_as_template("value is {{ value }}")}
    )
    #
    rv = instr.execute_action("host", context)
    #
    instr._display.display.assert_called_once_with("host: value is 12", stderr=True)
    assert rv is True
