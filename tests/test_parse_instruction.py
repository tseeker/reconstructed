"""Unit tests for ``parse_instruction``, the table of instructions and their \
documentation."""
import re

import pytest
import yaml
from unittest import mock
from ansible.errors import AnsibleParserError
from ansible.inventory.data import InventoryData

from . import known_bug, make_templar, reconstructed, trusted


def _parse(record):
    """Parse a single instruction record."""
    return reconstructed.parse_instruction(
        InventoryData(), make_templar(), mock.MagicMock(), trusted(record)
    )


# ------------------------------------------------------------------------------


def test_tables_match():
    """The table of instruction classes and the table of fields list the \
            same actions."""
    assert set(reconstructed.INSTRUCTIONS) == set(reconstructed.INSTR_OWN_FIELDS)
    assert set(reconstructed.INSTR_FIELDS) == set(reconstructed.INSTR_OWN_FIELDS)


@pytest.mark.parametrize("action", sorted(reconstructed.INSTR_OWN_FIELDS))
def test_all_fields(action):
    """Each action accepts the common fields and its own fields."""
    own = reconstructed.INSTR_OWN_FIELDS[action]
    #
    assert reconstructed.INSTR_FIELDS[action] == set(
        reconstructed.INSTR_COMMON_FIELDS + own
    )


@pytest.mark.parametrize(
    "record, cls",
    [
        ({"action": "add_child", "group": "a", "child": "b"}, "RciAddChild"),
        ({"action": "add_host", "group": "a"}, "RciAddHost"),
        ({"action": "block", "block": []}, "RciBlock"),
        ({"action": "create_group", "group": "a"}, "RciCreateGroup"),
        ({"action": "debug", "msg": "a"}, "RciDebug"),
        ({"action": "fail"}, "RciFail"),
        ({"action": "rename_host", "name": "a"}, "RciRenameHost"),
        ({"action": "set_fact", "name": "a", "value": 1}, "RciSetVarOrFact"),
        ({"action": "set_var", "name": "a", "value": 1}, "RciSetVarOrFact"),
        ({"action": "stop"}, "RciStop"),
    ],
)
def test_classes(record, cls):
    """Each action builds an instance of its class, which parses the record."""
    instr = _parse(record)
    #
    assert type(instr) is getattr(reconstructed, cls)
    assert instr._action == record["action"]
    assert instr._save == ()


@pytest.mark.parametrize("action, is_fact", [("set_fact", True), ("set_var", False)])
def test_set_fact_or_var(action, is_fact):
    """``set_fact`` and ``set_var`` share a class, configured for each."""
    instr = _parse({"action": action, "name": "a", "value": 1})
    #
    assert instr._is_fact is is_fact


def test_unknown_action():
    """An unknown action is a parse error."""
    with pytest.raises(AnsibleParserError, match="Unknown action 'nope'"):
        _parse({"action": "nope"})


def test_unsupported_field():
    """A field that the action does not support is a parse error."""
    with pytest.raises(AnsibleParserError, match="add_host: unsupported fields: x"):
        _parse({"action": "add_host", "group": "a", "x": 1})


def test_flow_control():
    """The common fields are parsed for every action."""
    instr = _parse(
        {
            "action": "stop",
            "loop": [1],
            "loop_var": "v",
            "vars": {"a": 1},
            "when": "true",
            "run_once": True,
        }
    )
    #
    assert instr._loop == [1]
    assert instr._loop_var == "v"
    assert instr._vars == {"a": 1}
    assert instr._condition == "true"
    assert instr._executed_once is False
    assert instr._save == ("a", "v")


@known_bug("malformed-instruction-errors")
@pytest.mark.parametrize("record", [{"msg": "x"}, "stop", ["stop"], {"action": ["x"]}])
def test_malformed_instruction(record):
    """An instruction that isn't a table with an action name is a parse error."""
    with pytest.raises(AnsibleParserError):
        _parse(record)


# ------------------------------------------------------------------------------


def _documented_actions():
    """Map each action to the paragraph of the plugin's documentation that \
            describes it."""
    doc = yaml.safe_load(reconstructed.DOCUMENTATION)
    paragraphs = doc["options"]["instructions"]["description"]
    intro = re.compile(r"^(?:The )?C\((\w+)\)(?: and C\((\w+)\))?")
    result = {}
    for paragraph in paragraphs:
        match = intro.match(paragraph)
        if match is None:
            continue
        for action in match.groups():
            if action in reconstructed.INSTR_OWN_FIELDS:
                result[action] = paragraph
    return result


def test_documented_actions():
    """Every action is described in the documentation."""
    assert set(_documented_actions()) == set(reconstructed.INSTR_OWN_FIELDS)


_DOC_BUGS = {
    "fail": "doc-fail-message-field",
    "rename_host": "doc-rename-host-name-field",
}
"""Known bugs in the description of some actions."""


def _doc_param(action):
    """Build the parameter of ``test_documented_fields`` for an action."""
    if action not in _DOC_BUGS:
        return action
    return pytest.param(action, marks=known_bug(_DOC_BUGS[action]))


@pytest.mark.parametrize(
    "action", [_doc_param(a) for a in sorted(reconstructed.INSTR_OWN_FIELDS)]
)
def test_documented_fields(action):
    """The description of each action names each of its own fields."""
    paragraph = _documented_actions()[action]
    #
    for field in reconstructed.INSTR_OWN_FIELDS[action]:
        assert "C(%s)" % field in paragraph
