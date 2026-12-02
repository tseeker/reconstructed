"""Unit tests for the ``add_host`` instruction."""
import pytest
from unittest import mock
from ansible.errors import AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData

from . import parse_script, reconstructed, run_script


@pytest.fixture
def inventory():
    """An inventory with two hosts and a group."""
    inventory = InventoryData()
    inventory.add_host("h1")
    inventory.add_host("h2")
    inventory.add_group("g")
    return inventory


def _parse(inventory, **fields):
    """Parse an ``add_host`` instruction with the specified fields."""
    record = {"action": "add_host"}
    record.update(fields)
    return parse_script(inventory, [record])[0]


def _host_names(inventory, group):
    """Return the names of the hosts that are direct members of a group."""
    return sorted(h.name for h in inventory.groups[group].hosts)


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instruction's own fields."""

    def test_missing_group(self, inventory):
        """The ``group`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'group'"):
            _parse(inventory)

    @pytest.mark.parametrize("value", [1, ["g"], None])
    def test_not_a_string(self, inventory, value):
        """The group name must be a string."""
        with pytest.raises(AnsibleParserError, match="must be a string"):
            _parse(inventory, group=value)

    @pytest.mark.parametrize("value", ["a-b", "1g"])
    def test_invalid_name(self, inventory, value):
        """A name that cannot be a template must be a valid group name."""
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, group=value)

    @pytest.mark.parametrize("value", ["", "   "], ids=["empty", "spaces"])
    def test_empty_name(self, inventory, value):
        """An empty name is an invalid group name."""
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, group=value)

    def test_static_name(self, inventory):
        """A name that cannot be a template is stripped."""
        instr = _parse(inventory, group=" g ")
        #
        assert instr._may_be_template is False
        assert instr._group == "g"

    def test_templated_name(self, inventory):
        """A template is kept as is."""
        instr = _parse(inventory, group="{{ x }}")
        #
        assert instr._may_be_template is True
        assert instr._group == "{{ x }}"


class TestRepresentation:
    """Representations of the instruction."""

    def test_repr(self, inventory):
        """The representation contains the group's name."""
        instr = _parse(inventory, group="g")
        #
        assert instr.repr_instruction_only() == "add_host(group='g')"
        assert instr.dump() == ["add_host(group='g')"]

    def test_trace_label(self, inventory):
        """The trace identifies the instruction by its group, as written."""
        instr = _parse(inventory, group="{{  x  }}")
        #
        assert instr.trace_fields() == ["{{  x  }}"]
        assert instr.trace_label() == "add_host {{ x }}"


class TestExecute:
    """Execution of the instruction."""

    def test_add(self, inventory):
        """The current host is added to the group, and only it."""
        run_script(inventory, [{"action": "add_host", "group": "g"}], "h1")
        #
        assert _host_names(inventory, "g") == ["h1"]

    def test_add_twice(self, inventory):
        """Adding the host to a group it is already a member of does nothing."""
        inventory.add_child("g", "h1")
        #
        run_script(inventory, [{"action": "add_host", "group": "g"}], "h1")
        #
        assert _host_names(inventory, "g") == ["h1"]

    def test_templated(self, inventory):
        """A templated name is rendered with the variables, then stripped."""
        script = [{"action": "add_host", "group": " {{ name }} "}]
        #
        run_script(inventory, script, "h2", {"name": "g"})
        #
        assert _host_names(inventory, "g") == ["h2"]

    @pytest.mark.parametrize("group", ["nope", "{{ 'nope' }}"])
    def test_missing_group(self, inventory, group):
        """The group must exist."""
        script = [{"action": "add_host", "group": group}]
        #
        with pytest.raises(AnsibleRuntimeError, match="'nope' does not exist"):
            run_script(inventory, script, "h1")
        #
        assert "nope" not in inventory.groups

    @pytest.mark.parametrize("template", ["{{ '' }}", "{{ '  ' }}"])
    def test_templated_empty(self, inventory, template):
        """A template that renders an empty name causes an error."""
        script = [{"action": "add_host", "group": template}]
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, script, "h1")

    def test_group_named_like_host(self, inventory):
        """A host's name is not a group's name."""
        script = [{"action": "add_host", "group": "h2"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="'h2' does not exist"):
            run_script(inventory, script, "h1")

    @pytest.mark.parametrize(
        "template, error",
        [("{{ 'a-b' }}", "not a valid group name"), ("{{ [1] }}", "did not coalesce")],
    )
    def test_templated_invalid(self, inventory, template, error):
        """A template must render a valid group name."""
        script = [{"action": "add_host", "group": template}]
        #
        with pytest.raises(AnsibleRuntimeError, match=error):
            run_script(inventory, script, "h1")

    def test_host_named_like_group(self, inventory):
        """The host is added to the group even if a group has the same name \
                as the host."""
        inventory.add_host("web")
        inventory.add_group("web")
        #
        run_script(inventory, [{"action": "add_host", "group": "g"}], "web")
        #
        assert _host_names(inventory, "g") == ["web"]
        assert inventory.groups["g"].child_groups == []

    def test_groups_dict_reset(self, inventory):
        """The inventory's ``groups`` dictionary lists the added host."""
        inventory.get_groups_dict()
        #
        run_script(inventory, [{"action": "add_host", "group": "g"}], "h1")
        #
        assert inventory.get_groups_dict()["g"] == ["h1"]

    def test_trace(self, inventory):
        """The group the host was added to is traced."""
        display = mock.MagicMock()
        script = [{"action": "add_host", "group": "{{ 'g' }}"}]
        #
        run_script(inventory, script, "h1", trace=reconstructed.Tracer(display, "h1"))
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "add_host {{ 'g' }}",
            "  host added to group g",
        ]
