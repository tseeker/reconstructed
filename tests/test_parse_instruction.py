"""Unit tests for ``parse_instruction``, the table of instructions and their \
documentation."""
import os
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


_MINIMAL = {
    "add_child": ({"group": "a", "child": "b"}, "RciAddChild"),
    "add_host": ({"group": "a"}, "RciAddHost"),
    "block": ({"block": []}, "RciBlock"),
    "create_group": ({"group": "a"}, "RciCreateGroup"),
    "debug": ({"msg": "a"}, "RciDebug"),
    "fail": ({}, "RciFail"),
    "rename_host": ({"name": "a"}, "RciRenameHost"),
    "set_fact": ({"name": "a", "value": 1}, "RciSetVarOrFact"),
    "set_var": ({"name": "a", "value": 1}, "RciSetVarOrFact"),
    "stop": ({}, "RciStop"),
}
"""The fields of a minimal record for each action, and the action's class."""


def _minimal(action):
    """Build a minimal valid record for an action."""
    record = {"action": action}
    record.update(_MINIMAL[action][0])
    return record


def test_minimal_records():
    """There is a minimal record for each action."""
    assert set(_MINIMAL) == set(reconstructed.INSTR_OWN_FIELDS)


@pytest.mark.parametrize("action", sorted(_MINIMAL))
def test_common_fields(action):
    """Every action accepts the common fields."""
    record = _minimal(action)
    record.update(
        {"loop": [1], "loop_var": "v", "run_once": True, "vars": {}, "when": "x"}
    )
    assert set(record) == set(reconstructed.INSTR_COMMON_FIELDS) | set(
        _MINIMAL[action][0]
    )
    #
    instr = _parse(record)
    #
    assert instr._loop_var == "v"


@pytest.mark.parametrize("action", sorted(_MINIMAL))
def test_other_actions_fields(action):
    """Every action rejects the fields that only other actions have."""
    fields = set()
    for own in reconstructed.INSTR_OWN_FIELDS.values():
        fields.update(own)
    fields.difference_update(reconstructed.INSTR_OWN_FIELDS[action])
    assert fields
    #
    for field in sorted(fields):
        record = _minimal(action)
        record[field] = "x"
        with pytest.raises(AnsibleParserError, match="unsupported fields: " + field):
            _parse(record)


@pytest.mark.parametrize("action", sorted(_MINIMAL))
def test_classes(action):
    """Each action builds an instance of its class, which parses the record."""
    instr = _parse(_minimal(action))
    #
    assert type(instr) is getattr(reconstructed, _MINIMAL[action][1])
    assert instr._action == action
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


@pytest.mark.parametrize("field", ["x", 1])
def test_unsupported_field(field):
    """A field that the action does not support is a parse error, whatever \
            the type of its name."""
    message = "add_host: unsupported fields: %s" % (field,)
    with pytest.raises(AnsibleParserError, match=message):
        _parse({"action": "add_host", "group": "a", field: 1})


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


@pytest.mark.parametrize(
    "record, message",
    [
        ({"msg": "x"}, "Instruction has no 'action' field"),
        ("stop", "Instruction must be a dictionary"),
        (["stop"], "Instruction must be a dictionary"),
        ({"action": ["x"]}, "'action' field must be a string"),
    ],
)
def test_malformed_instruction(record, message):
    """An instruction that isn't a table with an action name is a parse error."""
    with pytest.raises(AnsibleParserError, match=message):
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


@known_bug("doc-strictness")
def test_readme_strictness():
    """The README documents the ``strictness`` option."""
    readme = os.path.join(os.path.dirname(__file__), "..", "README.md")
    with open(readme) as f:
        text = f.read()
    #
    assert "strictness" in text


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
