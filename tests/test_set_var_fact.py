"""Unit tests for the ``set_var`` and ``set_fact`` instructions."""
import pytest
from unittest import mock
from ansible.errors import AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData

from . import known_bug, parse_script, reconstructed, run_script


@pytest.fixture
def inventory():
    """An inventory with two hosts."""
    inventory = InventoryData()
    inventory.add_host("h1")
    inventory.add_host("h2")
    return inventory


@pytest.fixture(params=["set_var", "set_fact"])
def action(request):
    """The name of each of the two instructions."""
    return request.param


def _parse(inventory, action, **fields):
    """Parse an instruction with the specified fields."""
    record = {"action": action}
    record.update(fields)
    return parse_script(inventory, [record])[0]


def _facts(inventory, host="h1"):
    """Return a host's variables in the inventory, without those that the \
            inventory itself sets."""
    return {
        k: v
        for k, v in inventory.get_host(host).vars.items()
        if k not in ("inventory_file", "inventory_dir")
    }


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instructions' own fields."""

    def test_missing_name(self, inventory, action):
        """The ``name`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'name'"):
            _parse(inventory, action, value=1)

    @pytest.mark.parametrize("name", [1, ["x"], None])
    def test_name_not_a_string(self, inventory, action, name):
        """The name must be a string."""
        with pytest.raises(AnsibleParserError, match="'name' must be a string"):
            _parse(inventory, action, name=name, value=1)

    def test_missing_value(self, inventory, action):
        """The ``value`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'value'"):
            _parse(inventory, action, name="x")

    @pytest.mark.parametrize("name", ["1x", "a b", "a-b", ""])
    def test_invalid_name(self, inventory, action, name):
        """A name that cannot be a template must be a valid identifier."""
        with pytest.raises(AnsibleParserError, match="not a valid variable name"):
            _parse(inventory, action, name=name, value=1)

    @pytest.mark.parametrize(
        "name, is_template", [("x", False), ("x_{{ y }}", True), ("{{ y }}", True)]
    )
    def test_name(self, inventory, action, name, is_template):
        """Valid names and templates are stored, with a flag telling them \
                apart."""
        instr = _parse(inventory, action, name=name, value=1)
        #
        assert instr._var_name == name
        assert instr._name_may_be_template is is_template

    @pytest.mark.parametrize("value", [0, False, "", [], {"a": [1]}, "{{ x }}"])
    def test_value(self, inventory, action, value):
        """Any value is stored as is."""
        instr = _parse(inventory, action, name="x", value=value)
        #
        assert instr._var_value == value


class TestRepresentation:
    """Representations of the instructions."""

    def test_repr(self, inventory, action):
        """The representation contains the name and the value."""
        instr = _parse(inventory, action, name="x", value=[1])
        #
        assert instr.repr_instruction_only() == "%s(name='x', value=[1])" % action
        assert instr.dump() == ["%s(name='x', value=[1])" % action]

    def test_trace_label(self, inventory, action):
        """The trace identifies the instruction by its name, as written."""
        instr = _parse(inventory, action, name="x_{{ y }}", value=1)
        #
        assert instr.trace_fields() == ["x_{{ y }}"]
        assert instr.trace_label() == action + " x_{{ y }}"


class TestExecute:
    """Execution of the instructions."""

    def test_set_var(self, inventory):
        """A variable is a local: it is available to the instructions that \
                follow, but not added to the inventory."""
        script = [
            {"action": "set_var", "name": "x", "value": "one"},
            {"action": "set_fact", "name": "copy", "value": "{{ x }}"},
        ]
        #
        context = run_script(inventory, script, "h1")
        #
        assert context.variables._script_vars["x"] == "one"
        assert context.variables.cache["x"] == "one"
        assert "x" not in context.variables._host_vars
        assert _facts(inventory) == {"copy": "one"}

    def test_set_fact(self, inventory):
        """A fact is written to the host in the inventory and to the host's \
                variables, and is available to the instructions that follow."""
        host_vars = {}
        script = [
            {"action": "set_fact", "name": "x", "value": "one"},
            {"action": "set_var", "name": "copy", "value": "{{ x }}"},
        ]
        #
        context = run_script(inventory, script, "h1", host_vars)
        #
        assert _facts(inventory) == {"x": "one"}
        assert _facts(inventory, "h2") == {}
        assert host_vars == {"x": "one"}
        assert "x" not in context.variables._script_vars
        assert context.variables.cache["x"] == "one"
        assert context.variables.cache["copy"] == "one"

    def test_set_fact_overrides_host_var(self, inventory):
        """A fact replaces a host variable of the same name."""
        inventory.set_variable("h1", "x", "before")
        script = [{"action": "set_fact", "name": "x", "value": "after"}]
        #
        context = run_script(inventory, script, "h1", {"x": "before"})
        #
        assert _facts(inventory) == {"x": "after"}
        assert context.variables.cache["x"] == "after"

    def test_templated_value(self, action, inventory):
        """The value is rendered with the variables, recursively."""
        script = [
            {
                "action": action,
                "name": "x",
                "value": {"a": "{{ s ~ 't' }}", "b": ["{{ s }}"], "c": 1},
            }
        ]
        #
        context = run_script(inventory, script, "h1", {"s": "abc"})
        #
        assert context.variables.cache["x"] == {"a": "abct", "b": ["abc"], "c": 1}

    def test_templated_name(self, action, inventory):
        """A templated name is rendered with the variables."""
        script = [{"action": action, "name": "v_{{ s }}", "value": 1}]
        #
        context = run_script(inventory, script, "h1", {"s": "abc"})
        #
        assert context.variables.cache["v_abc"] == 1

    @pytest.mark.parametrize(
        "name, error",
        [
            ("{{ 'a b' }}", "not a valid variable name"),
            ("{{ '' }}", "not a valid variable name"),
            ("{{ [1] }}", "did not coalesce"),
        ],
    )
    def test_templated_invalid_name(self, action, inventory, name, error):
        """A templated name must render a valid identifier."""
        script = [{"action": action, "name": name, "value": 1}]
        #
        with pytest.raises(AnsibleRuntimeError, match=error):
            run_script(inventory, script, "h1")
        #
        assert _facts(inventory) == {}

    def test_local_hides_fact(self, inventory):
        """A local variable hides a fact of the same name, which is visible \
                again once the local variable goes out of scope."""
        script = [
            {
                "action": "block",
                "vars": {"x": "local"},
                "block": [
                    {"action": "set_fact", "name": "x", "value": "fact"},
                    {"action": "set_fact", "name": "inside", "value": "{{ x }}"},
                ],
            },
            {"action": "set_fact", "name": "after", "value": "{{ x }}"},
        ]
        #
        run_script(inventory, script, "h1")
        #
        assert _facts(inventory) == {"x": "fact", "inside": "local", "after": "fact"}

    @known_bug("null-value-assert")
    def test_null_value(self, action, inventory):
        """A null value sets the variable to ``None``."""
        script = [{"action": action, "name": "x", "value": None}]
        #
        context = run_script(inventory, script, "h1")
        #
        assert context.variables.cache["x"] is None
        assert ("x" in _facts(inventory)) is (action == "set_fact")

    def test_trace(self, action, inventory):
        """The name and value are traced once rendered."""
        display = mock.MagicMock()
        script = [{"action": action, "name": "{{ 'x' }}", "value": "{{ 'v' }}"}]
        #
        run_script(inventory, script, "h1", trace=reconstructed.Tracer(display, "h1"))
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "%s {{ 'x' }}" % action,
            "  %s x = 'v'" % action[4:],
        ]
