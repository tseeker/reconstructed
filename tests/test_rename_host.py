"""Unit tests for host renaming: the ``rename_host`` instruction, and the \
renaming itself, which the plugin does once all hosts are processed."""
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


def _parse(inventory, **fields):
    """Parse a ``rename_host`` instruction with the specified fields."""
    record = {"action": "rename_host"}
    record.update(fields)
    return parse_script(inventory, [record])[0]


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instruction's own fields."""

    def test_missing_name(self, inventory):
        """The ``name`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'name'"):
            _parse(inventory)

    @pytest.mark.parametrize("name", [1, ["x"], None])
    def test_not_a_string(self, inventory, name):
        """The name must be a string."""
        with pytest.raises(AnsibleParserError, match="'name' must be a string"):
            _parse(inventory, name=name)

    @pytest.mark.parametrize("name", ["a b", "", "-x", "a/b", "a..b", "web\n"])
    def test_invalid_name(self, inventory, name):
        """A name that cannot be a template must be a valid host name."""
        with pytest.raises(AnsibleParserError, match="not a valid host name"):
            _parse(inventory, name=name)

    @pytest.mark.parametrize(
        "name, is_template",
        [
            ("web", False),
            ("web.example.org", False),
            ("web-1_a.example", False),
            ("10", False),
            ("{{ x }}.example", True),
        ],
    )
    def test_name(self, inventory, name, is_template):
        """Valid names and templates are stored, with a flag telling them \
                apart."""
        instr = _parse(inventory, name=name)
        #
        assert instr._name == name
        assert instr._name_may_be_template is is_template

    @pytest.mark.parametrize(
        "name", ["web[1:3]", "web[a:c]", "web[01:10:2]", "[1:3].example"]
    )
    def test_range_syntax(self, inventory, name):
        """A name that uses range syntax is not a valid host name."""
        with pytest.raises(AnsibleParserError, match="not a valid host name"):
            _parse(inventory, name=name)


class TestRepresentation:
    """Representations of the instruction."""

    def test_repr(self, inventory):
        """The representation contains the name."""
        instr = _parse(inventory, name="web")
        #
        assert instr.repr_instruction_only() == "rename_host(name='web')"
        assert instr.dump() == ["rename_host(name='web')"]

    def test_trace_label(self, inventory):
        """The trace identifies the instruction by its name, as written."""
        instr = _parse(inventory, name="{{ x }}.example")
        #
        assert instr.trace_fields() == ["{{ x }}.example"]
        assert instr.trace_label() == "rename_host {{ x }}.example"


class TestExecute:
    """Execution of the instruction."""

    def test_static(self, inventory):
        """The new name is stored in the context; the inventory is left alone."""
        context = run_script(
            inventory, [{"action": "rename_host", "name": "web"}], "h1"
        )
        #
        assert context.new_name == "web"
        assert sorted(inventory.hosts) == ["h1", "h2"]

    def test_templated(self, inventory):
        """A templated name is rendered with the variables."""
        script = [{"action": "rename_host", "name": "{{ n }}.example"}]
        #
        context = run_script(inventory, script, "h1", {"n": "web"})
        #
        assert context.new_name == "web.example"

    @pytest.mark.parametrize("name", ["a b", "web\n"])
    def test_templated_invalid(self, inventory, name):
        """A template must render a valid host name."""
        script = [{"action": "rename_host", "name": "{{ n }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid host name"):
            run_script(inventory, script, "h1", {"n": name})

    @pytest.mark.parametrize("name", ["web[1:3]", "web[a:c:2]"])
    def test_templated_range_syntax(self, inventory, name):
        """A template that renders a name that uses range syntax causes an \
                error."""
        script = [{"action": "rename_host", "name": "{{ '%s' }}" % (name,)}]
        #
        with pytest.raises(AnsibleRuntimeError, match="not a valid host name"):
            run_script(inventory, script, "h1")

    @pytest.mark.parametrize("value", [[1], 12])
    def test_templated_non_string(self, inventory, value):
        """A template that does not render a string causes an Ansible error."""
        script = [{"action": "rename_host", "name": "{{ n }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="did not coalesce"):
            run_script(inventory, script, "h1", {"n": value})

    def test_second_rename(self, inventory):
        """A host can only be renamed once."""
        script = [
            {"action": "rename_host", "name": "a"},
            {"action": "rename_host", "name": "b"},
        ]
        #
        with pytest.raises(AnsibleRuntimeError, match="already been renamed"):
            run_script(inventory, script, "h1")

    def test_second_rename_loop(self, inventory):
        """A host can only be renamed once, even by the same instruction."""
        script = [{"action": "rename_host", "loop": ["a", "b"], "name": "{{ item }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="already been renamed"):
            run_script(inventory, script, "h1")

    def test_trace(self, inventory):
        """The new name is traced."""
        display = mock.MagicMock()
        script = [{"action": "rename_host", "name": "{{ 'web' }}"}]
        #
        run_script(inventory, script, "h1", trace=reconstructed.Tracer(display, "h1"))
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "rename_host {{ 'web' }}",
            "  host renamed to web once all hosts are processed",
        ]


class TestRenameHost:
    """Tests for ``InventoryModule.rename_host``."""

    @pytest.fixture
    def plugin(self, inventory):
        """A plugin instance that works on the inventory."""
        plugin = reconstructed.InventoryModule()
        plugin.inventory = inventory
        return plugin

    def test_rename(self, plugin, inventory):
        """The host is replaced with a host of the new name, with the same \
                variables and identifier."""
        old = inventory.get_host("h1")
        inventory.set_variable("h1", "x", 1)
        #
        plugin.rename_host("h1", "web")
        #
        new = inventory.get_host("web")
        assert sorted(inventory.hosts) == ["h2", "web"]
        assert new is not old
        assert new.name == "web"
        assert new._uuid == old._uuid
        assert new.vars["x"] == 1

    def test_facts(self, plugin, inventory):
        """Facts that a script set before the rename are kept."""
        run_script(inventory, [{"action": "set_fact", "name": "f", "value": 2}], "h1")
        #
        plugin.rename_host("h1", "web")
        #
        assert inventory.get_host("web").vars["f"] == 2

    def test_groups(self, plugin, inventory):
        """The new host is a direct member of the groups the old host was \
                directly a member of, and of those only."""
        for group in ("parent", "child", "other"):
            inventory.add_group(group)
        inventory.add_child("parent", "child")
        inventory.add_child("child", "h1")
        inventory.add_child("other", "h1")
        inventory.add_child("other", "h2")
        #
        plugin.rename_host("h1", "web")
        #
        groups = inventory.groups
        assert groups["child"].host_names == {"web"}
        assert groups["other"].host_names == {"h2", "web"}
        assert groups["parent"].host_names == set()
        assert sorted(g.name for g in inventory.get_host("web").get_groups()) == [
            "child",
            "other",
            "parent",
        ]

    def test_group_all(self, plugin, inventory):
        """The new host is not added to ``all`` directly, which the inventory \
                does by itself when it is reconciled."""
        inventory.add_child("all", "h1")
        #
        plugin.rename_host("h1", "web")
        #
        assert "web" not in inventory.groups["all"].host_names
        inventory.reconcile_inventory()
        assert "all" in [g.name for g in inventory.get_host("web").get_groups()]

    def test_duplicate(self, plugin, inventory):
        """Renaming a host to the name of another host causes an error, and \
                leaves both hosts as they were."""
        h1, h2 = inventory.get_host("h1"), inventory.get_host("h2")
        #
        with pytest.raises(AnsibleRuntimeError, match="duplicate host name h2"):
            plugin.rename_host("h1", "h2")
        #
        assert inventory.get_host("h1") is h1
        assert inventory.get_host("h2") is h2

    def test_default_address(self, plugin, inventory):
        """A host whose address is its name gets the new name as its address."""
        plugin.rename_host("h1", "web")
        #
        assert inventory.get_host("web").address == "web"

    @known_bug("rename-custom-address")
    def test_custom_address(self, plugin, inventory):
        """A host's custom address is kept."""
        inventory.get_host("h1").address = "192.0.2.1"
        #
        plugin.rename_host("h1", "web")
        #
        assert inventory.get_host("web").address == "192.0.2.1"

    @known_bug("host-group-name-clash")
    def test_name_of_a_group(self, plugin, inventory):
        """A host renamed to the name of a group is added back to its groups, \
                instead of the group of the same name."""
        inventory.add_group("g")
        inventory.add_group("web")
        inventory.add_child("g", "h1")
        #
        plugin.rename_host("h1", "web")
        #
        assert inventory.groups["g"].host_names == {"web"}
        assert inventory.groups["g"].child_groups == []

    @known_bug("rename-implicit-localhost")
    @pytest.mark.parametrize("name", ["localhost", "127.0.0.1"])
    def test_localhost(self, plugin, inventory, name):
        """A host can be renamed to ``localhost`` when the inventory has no \
                such host."""
        plugin.rename_host("h1", name)
        #
        assert sorted(inventory.hosts) == sorted(["h2", name])
