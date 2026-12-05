"""Unit tests for the ``create_group`` instruction."""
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
    inventory.add_group("existing")
    return inventory


def _parse(inventory, **fields):
    """Parse a ``create_group`` instruction with the specified fields."""
    record = {"action": "create_group"}
    record.update(fields)
    return parse_script(inventory, [record])[0]


def _host_names(inventory, group):
    """Return the names of the hosts that are direct members of a group."""
    return sorted(h.name for h in inventory.groups[group].hosts)


def _child_names(inventory, group):
    """Return the names of a group's child groups."""
    return sorted(g.name for g in inventory.groups[group].child_groups)


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instruction's own fields."""

    def test_missing_group(self, inventory):
        """The ``group`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'group'"):
            _parse(inventory)

    @pytest.mark.parametrize("field", ["group", "parent"])
    @pytest.mark.parametrize("value", [1, ["g"], {"g": 1}, None])
    def test_not_a_string(self, inventory, field, value):
        """The group and parent names must be strings."""
        fields = {"group": "g", field: value}
        #
        with pytest.raises(AnsibleParserError, match="must be a string"):
            _parse(inventory, **fields)

    @pytest.mark.parametrize("field", ["group", "parent"])
    @pytest.mark.parametrize("value", ["a-b", "a b", "1g", "g."])
    def test_invalid_name(self, inventory, field, value):
        """Names that cannot be templates must be valid group names."""
        fields = {"group": "g", field: value}
        #
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, **fields)

    def test_static_names(self, inventory):
        """Names that cannot be templates are stripped, and the host is not \
                added by default."""
        instr = _parse(inventory, group="  g  ", parent=" p ")
        #
        assert instr._group_mbt is False
        assert instr._group_name == "g"
        assert instr._parent_mbt is False
        assert instr._parent_name == "p"
        assert instr._add_host is False

    def test_templated_names(self, inventory):
        """Templates are kept as is, as they cannot be checked before they are \
                rendered."""
        instr = _parse(inventory, group=" {{ a }}-x ", parent="{{ b }}")
        #
        assert instr._group_mbt is True
        assert instr._group_name == " {{ a }}-x "
        assert instr._parent_mbt is True
        assert instr._parent_name == "{{ b }}"

    def test_no_parent(self, inventory):
        """Without a ``parent`` field, there is no parent."""
        instr = _parse(inventory, group="g")
        #
        assert instr._parent_mbt is None
        assert instr._parent_name is None

    @pytest.mark.parametrize("value", [True, False])
    def test_add_host(self, inventory, value):
        """The ``add_host`` flag is stored."""
        instr = _parse(inventory, group="g", add_host=value)
        #
        assert instr._add_host is value

    @pytest.mark.parametrize("value", ["no", "yes", 1, None])
    def test_add_host_not_a_boolean(self, inventory, value):
        """An ``add_host`` flag that is not a boolean is rejected."""
        with pytest.raises(AnsibleParserError, match="add_host must be a boolean"):
            _parse(inventory, group="g", add_host=value)

    @pytest.mark.parametrize("field", ["group", "parent"])
    @pytest.mark.parametrize("value", ["", "   "], ids=["empty", "spaces"])
    def test_empty_name(self, inventory, field, value):
        """An empty name is an invalid group name."""
        fields = {"group": "g", field: value}
        #
        with pytest.raises(AnsibleParserError, match="invalid group name"):
            _parse(inventory, **fields)


class TestRepresentation:
    """Representations of the instruction."""

    def test_repr_without_parent(self, inventory):
        """The representation contains the group and the ``add_host`` flag."""
        instr = _parse(inventory, group="g")
        #
        assert instr.repr_instruction_only() == "create_group(group='g',add_host=False)"
        assert instr.dump() == ["create_group(group='g',add_host=False)"]

    def test_repr_with_parent(self, inventory):
        """The representation contains the parent if there is one."""
        instr = _parse(inventory, group="g", parent="p", add_host=True)
        #
        assert (
            instr.repr_instruction_only()
            == "create_group(group='g',parent='p',add_host=True)"
        )

    def test_trace_label(self, inventory):
        """The trace identifies the instruction by its group, as written."""
        instr = _parse(inventory, group="g_{{ x }}", parent="p")
        #
        assert instr.trace_fields() == ["g_{{ x }}"]
        assert instr.trace_label() == "create_group g_{{ x }}"


class TestExecute:
    """Execution of the instruction."""

    def test_create(self, inventory):
        """The group is created, and the host is not added to it."""
        run_script(inventory, [{"action": "create_group", "group": "g"}], "h1")
        #
        assert "g" in inventory.groups
        assert _host_names(inventory, "g") == []

    def test_existing_group(self, inventory):
        """An existing group is left as it is."""
        inventory.add_child("existing", "h2")
        group = inventory.groups["existing"]
        #
        run_script(inventory, [{"action": "create_group", "group": "existing"}], "h1")
        #
        assert inventory.groups["existing"] is group
        assert _host_names(inventory, "existing") == ["h2"]

    def test_templated_name(self, inventory):
        """A templated name is rendered with the variables, then stripped."""
        script = [{"action": "create_group", "group": " g_{{ suffix }} "}]
        #
        run_script(inventory, script, "h1", {"suffix": "abc"})
        #
        assert "g_abc" in inventory.groups

    @pytest.mark.parametrize("template", ["{{ 'a-b' }}", "{{ '' }}x-"])
    def test_templated_invalid_name(self, inventory, template):
        """A template that renders an invalid name causes an error."""
        script = [{"action": "create_group", "group": template}]
        groups = set(inventory.groups)
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, script, "h1")
        #
        assert set(inventory.groups) == groups

    def test_templated_non_string(self, inventory):
        """A template that renders something that isn't a string causes an \
                error."""
        script = [{"action": "create_group", "group": "{{ [1] }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="did not coalesce"):
            run_script(inventory, script, "h1")

    @pytest.mark.parametrize("template", ["{{ '' }}", "{{ '  ' }}"])
    def test_templated_empty_name(self, inventory, template):
        """A template that renders an empty name causes the same error as \
                other invalid names."""
        script = [{"action": "create_group", "group": template}]
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, script, "h1")

    def test_templated_empty_parent(self, inventory):
        """A template that renders an empty parent name causes an error."""
        script = [{"action": "create_group", "group": "g", "parent": "{{ '' }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid group name"):
            run_script(inventory, script, "h1")

    @pytest.mark.parametrize("value", [True, False])
    def test_add_host(self, inventory, value):
        """The current host is added to the group if ``add_host`` is set."""
        script = [{"action": "create_group", "group": "g", "add_host": value}]
        #
        run_script(inventory, script, "h1")
        #
        assert _host_names(inventory, "g") == (["h1"] if value else [])

    def test_add_host_existing_group(self, inventory):
        """The current host is added to a group that already exists."""
        inventory.add_child("existing", "h2")
        script = [{"action": "create_group", "group": "existing", "add_host": True}]
        #
        run_script(inventory, script, "h1")
        #
        assert _host_names(inventory, "existing") == ["h1", "h2"]

    def test_parent(self, inventory):
        """The group is added to its parent."""
        script = [{"action": "create_group", "group": "g", "parent": "existing"}]
        #
        run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "existing") == ["g"]

    def test_templated_parent(self, inventory):
        """The parent's name may be a template."""
        script = [
            {"action": "create_group", "group": "g", "parent": "{{ p }}"},
        ]
        #
        run_script(inventory, script, "h1", {"p": "existing"})
        #
        assert _child_names(inventory, "existing") == ["g"]

    def test_missing_parent(self, inventory):
        """The parent must exist; if it doesn't, the group isn't created."""
        script = [{"action": "create_group", "group": "g", "parent": "nope"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="'nope' does not exist"):
            run_script(inventory, script, "h1")
        #
        assert "g" not in inventory.groups
        assert "nope" not in inventory.groups

    def test_parent_loop(self, inventory):
        """A parent that is already a descendant of the group causes an error \
                that a ``rescue`` section can handle."""
        inventory.add_group("child")
        inventory.add_child("existing", "child")
        script = [
            {
                "action": "block",
                "block": [
                    {"action": "create_group", "group": "existing", "parent": "child"}
                ],
                "rescue": [{"action": "set_fact", "name": "rescued", "value": True}],
            }
        ]
        #
        run_script(inventory, script, "h1")
        #
        assert inventory.get_host("h1").vars["rescued"] is True

    @pytest.mark.parametrize("parent", ["existing", "{{ ' existing ' }}"])
    def test_parent_is_self(self, inventory, parent):
        """A group cannot be its own parent, including when a template renders \
                its name."""
        script = [{"action": "create_group", "group": "existing", "parent": parent}]
        #
        with pytest.raises(
            AnsibleRuntimeError,
            match="^create_group: group 'existing' cannot be its own parent$",
        ):
            run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "existing") == []

    @pytest.mark.parametrize("group", ["all", "{{ ' all ' }}"])
    def test_all_with_parent(self, inventory, group):
        """The ``all`` group cannot be given a parent, including when a \
                template renders its name."""
        script = [{"action": "create_group", "group": group, "parent": "existing"}]
        #
        with pytest.raises(
            AnsibleRuntimeError,
            match="^create_group: group 'all' cannot have a parent$",
        ):
            run_script(inventory, script, "h1")
        #
        assert _child_names(inventory, "existing") == []

    def test_parent_is_self_rescued(self, inventory):
        """A group that is its own parent causes an error that a ``rescue`` \
                section can handle."""
        script = [
            {
                "action": "block",
                "block": [
                    {
                        "action": "create_group",
                        "group": "existing",
                        "parent": "existing",
                    }
                ],
                "rescue": [{"action": "set_fact", "name": "rescued", "value": True}],
            }
        ]
        #
        run_script(inventory, script, "h1")
        #
        assert inventory.get_host("h1").vars["rescued"] is True

    def test_add_host_named_like_group(self, inventory):
        """The host is added to the group even if a group has the same name \
                as the host."""
        inventory.add_host("web")
        inventory.add_group("web")
        script = [{"action": "create_group", "group": "g", "add_host": True}]
        #
        run_script(inventory, script, "web")
        #
        assert _host_names(inventory, "g") == ["web"]
        assert _child_names(inventory, "g") == []

    @pytest.mark.parametrize(
        "script, line",
        [
            ([{"action": "create_group", "group": "g"}], "group g: created"),
            (
                [{"action": "create_group", "group": "existing"}],
                "group existing: exists",
            ),
            (
                [
                    {
                        "action": "create_group",
                        "group": "g",
                        "parent": "existing",
                        "add_host": True,
                    }
                ],
                "group g: created, child of existing, host added",
            ),
        ],
    )
    def test_trace(self, inventory, script, line):
        """The effects of the instruction are traced."""
        display = mock.MagicMock()
        #
        run_script(inventory, script, "h1", trace=reconstructed.Tracer(display, "h1"))
        #
        assert display.vvv.call_args_list[-1].args[0] == "  " + line
