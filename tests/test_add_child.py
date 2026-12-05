"""Unit tests for the ``add_child`` instruction."""
import pytest
from unittest import mock
from ansible.errors import AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData

from . import parse_script, reconstructed, run_script


@pytest.fixture
def inventory():
    """An inventory with a host and two groups."""
    inventory = InventoryData()
    inventory.add_host("h1")
    inventory.add_group("parent")
    inventory.add_group("child")
    return inventory


def _parse(inventory, **fields):
    """Parse an ``add_child`` instruction with the specified fields."""
    record = {"action": "add_child"}
    record.update(fields)
    return parse_script(inventory, [record])[0]


def _child_names(inventory, group):
    """Return the names of a group's child groups."""
    return sorted(g.name for g in inventory.groups[group].child_groups)


def _rescued(inventory, instruction):
    """Run an instruction in a block with a ``rescue`` section, and return \
            whether the ``rescue`` section ran."""
    script = [
        {
            "action": "block",
            "block": [instruction],
            "rescue": [{"action": "set_fact", "name": "rescued", "value": True}],
        }
    ]
    run_script(inventory, script, "h1")
    return inventory.get_host("h1").vars.get("rescued", False)


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instruction's own fields."""

    @pytest.mark.parametrize("field", ["group", "child"])
    def test_missing_field(self, inventory, field):
        """Both the ``group`` and ``child`` fields are required."""
        fields = {"group": "parent", "child": "child"}
        del fields[field]
        #
        with pytest.raises(AnsibleParserError, match="missing '%s'" % field):
            _parse(inventory, **fields)

    @pytest.mark.parametrize("field", ["group", "child"])
    @pytest.mark.parametrize("value", [1, ["g"], None])
    def test_not_a_string(self, inventory, field, value):
        """Both names must be strings."""
        fields = {"group": "parent", "child": "child", field: value}
        #
        with pytest.raises(AnsibleParserError, match="must be a string"):
            _parse(inventory, **fields)

    @pytest.mark.parametrize("field", ["group", "child"])
    def test_invalid_name(self, inventory, field):
        """Names that cannot be templates must be valid group names."""
        fields = {"group": "parent", "child": "child", field: "a-b"}
        #
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, **fields)

    @pytest.mark.parametrize("field", ["group", "child"])
    @pytest.mark.parametrize("value", ["", "   "], ids=["empty", "spaces"])
    def test_empty_name(self, inventory, field, value):
        """An empty name is an invalid group name."""
        fields = {"group": "parent", "child": "child", field: value}
        #
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, **fields)

    def test_static_names(self, inventory):
        """Names that cannot be templates are stripped."""
        instr = _parse(inventory, group=" parent ", child=" child ")
        #
        assert instr._group_mbt is False
        assert instr._group_name == "parent"
        assert instr._child_mbt is False
        assert instr._child_name == "child"

    def test_templated_names(self, inventory):
        """Templates are kept as is."""
        instr = _parse(inventory, group="{{ a }}", child="{{ b }}")
        #
        assert instr._group_mbt is True
        assert instr._group_name == "{{ a }}"
        assert instr._child_mbt is True
        assert instr._child_name == "{{ b }}"


class TestRepresentation:
    """Representations of the instruction."""

    def test_repr(self, inventory):
        """The representation contains both names."""
        instr = _parse(inventory, group="parent", child="child")
        #
        assert (
            instr.repr_instruction_only() == "add_child(group='parent', child='child')"
        )
        assert instr.dump() == ["add_child(group='parent', child='child')"]

    def test_trace_label(self, inventory):
        """The trace identifies the instruction by both names, as written."""
        instr = _parse(inventory, group="parent", child="c_{{ x }}")
        #
        assert instr.trace_fields() == ["c_{{ x }}", "to", "parent"]
        assert instr.trace_label() == "add_child c_{{ x }} to parent"


class TestExecute:
    """Execution of the instruction."""

    def test_add(self, inventory):
        """The child is added to the group."""
        script = [{"action": "add_child", "group": "parent", "child": "child"}]
        #
        run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "parent") == ["child"]
        assert inventory.groups["parent"].hosts == []

    def test_add_twice(self, inventory):
        """Adding a group that is already a child does nothing."""
        inventory.add_child("parent", "child")
        script = [{"action": "add_child", "group": "parent", "child": "child"}]
        #
        run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "parent") == ["child"]

    def test_templated(self, inventory):
        """Templated names are rendered with the variables."""
        script = [{"action": "add_child", "group": "{{ p }}", "child": "{{ c }} "}]
        #
        run_script(inventory, script, "h1", {"p": "parent", "c": "child"})
        #
        assert _child_names(inventory, "parent") == ["child"]

    @pytest.mark.parametrize("field", ["group", "child"])
    @pytest.mark.parametrize("name", ["nope", "{{ 'nope' }}"])
    def test_missing_group(self, inventory, field, name):
        """Both groups must exist."""
        record = {"action": "add_child", "group": "parent", "child": "child"}
        record[field] = name
        #
        with pytest.raises(AnsibleRuntimeError, match="'nope' does not exist"):
            run_script(inventory, [record], "h1")
        #
        assert "nope" not in inventory.groups

    @pytest.mark.parametrize("field", ["group", "child"])
    def test_templated_empty(self, inventory, field):
        """Templates that render an empty name cause an error."""
        record = {"action": "add_child", "group": "parent", "child": "child"}
        record[field] = "{{ '' }}"
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, [record], "h1")

    def test_child_is_a_host(self, inventory):
        """A host's name is not accepted as the child."""
        script = [{"action": "add_child", "group": "parent", "child": "h1"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="'h1' does not exist"):
            run_script(inventory, script, "h1")
        #
        assert inventory.groups["parent"].hosts == []

    @pytest.mark.parametrize("field", ["group", "child"])
    def test_templated_invalid(self, inventory, field):
        """Templates must render valid group names."""
        record = {"action": "add_child", "group": "parent", "child": "child"}
        record[field] = "{{ 'a-b' }}"
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, [record], "h1")

    def test_loop(self, inventory):
        """A group that would become its own descendant causes an error that a \
                ``rescue`` section can handle."""
        inventory.add_child("parent", "child")
        #
        rescued = _rescued(
            inventory, {"action": "add_child", "group": "child", "child": "parent"}
        )
        #
        assert rescued is True
        assert _child_names(inventory, "child") == []

    @pytest.mark.parametrize("child", ["parent", "{{ ' parent ' }}"])
    def test_self(self, inventory, child):
        """A group cannot become its own child, including when a template \
                renders its name."""
        script = [{"action": "add_child", "group": "parent", "child": child}]
        #
        with pytest.raises(
            AnsibleRuntimeError,
            match="^add_child: group 'parent' cannot be its own child$",
        ):
            run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "parent") == []

    @pytest.mark.parametrize("child", ["all", "{{ ' all ' }}"])
    def test_all(self, inventory, child):
        """The ``all`` group cannot become a child, including when a template \
                renders its name."""
        script = [{"action": "add_child", "group": "parent", "child": child}]
        #
        with pytest.raises(
            AnsibleRuntimeError,
            match="^add_child: group 'all' cannot have a parent$",
        ):
            run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "parent") == []

    def test_self_rescued(self, inventory):
        """A group that would become its own child causes an error that a \
                ``rescue`` section can handle."""
        rescued = _rescued(
            inventory, {"action": "add_child", "group": "parent", "child": "parent"}
        )
        #
        assert rescued is True

    def test_trace(self, inventory):
        """Both groups are traced, by name."""
        display = mock.MagicMock()
        script = [{"action": "add_child", "group": "parent", "child": "{{ 'child' }}"}]
        #
        run_script(inventory, script, "h1", trace=reconstructed.Tracer(display, "h1"))
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "add_child {{ 'child' }} to parent",
            "  group child added to group parent",
        ]
