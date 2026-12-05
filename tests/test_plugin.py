"""Tests for the plugin as Ansible loads it: options, execution for each host, \
renaming, and what the plugin displays."""
import os

import jinja2
import pytest
import yaml
from unittest import mock
from ansible.errors import AnsibleError, AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData
from ansible.parsing.dataloader import DataLoader
from ansible.plugins.loader import inventory_loader
from ansible.utils.display import Display


PLUGIN_DIR = os.path.realpath(
    os.path.join(os.path.dirname(__file__), "..", "plugins", "inventory")
)
"""The directory that contains the plugin."""


@pytest.fixture(scope="module", autouse=True)
def plugin_dir():
    """Add the plugin's directory to Ansible's search path for inventory \
            plugins, and remove it after this module's tests."""
    inventory_loader.add_directory(PLUGIN_DIR)
    yield
    if PLUGIN_DIR in inventory_loader._extra_dirs:
        inventory_loader._extra_dirs.remove(PLUGIN_DIR)
        inventory_loader._clear_caches()


def _plugin(verbosity=0):
    """Load a new instance of the plugin, with a mock display.

    Args:
        verbosity: the verbosity the mock display reports
    """
    plugin = inventory_loader.get("reconstructed")
    plugin.display = mock.MagicMock(spec=Display, verbosity=verbosity)
    return plugin


@pytest.fixture
def plugin():
    """An instance of the plugin, with verbosity 0."""
    return _plugin()


@pytest.fixture
def inventory():
    """An inventory with three hosts. ``h1`` is in the ``child`` group, \
            which is a child of ``parent``; ``h2`` is in ``parent``; ``h3`` \
            is in no group."""
    inventory = InventoryData()
    for host in ("h1", "h2", "h3"):
        inventory.add_host(host)
    inventory.add_group("parent")
    inventory.add_group("child")
    inventory.add_child("parent", "child")
    inventory.add_child("child", "h1")
    inventory.add_child("parent", "h2")
    return inventory


def _parse(instance, inventory, tmp_path, instructions, **options):
    """Write a source file for the plugin, then parse it.

    Args:
        instance: the plugin instance
        inventory: the inventory to update
        tmp_path: the directory to write the file to
        instructions: the script
        options: the source's other options

    Returns:
        the path of the source file
    """
    config = {"plugin": "reconstructed", "instructions": instructions}
    config.update(options)
    path = tmp_path / "source.yml"
    path.write_text(yaml.safe_dump(config))
    instance.parse(inventory, DataLoader(), str(path))
    return str(path)


def _facts(inventory, host):
    """Return the variables of a host, without those the inventory sets."""
    return {
        k: v
        for k, v in inventory.get_host(host).vars.items()
        if k not in ("inventory_file", "inventory_dir")
    }


def _members(inventory, group):
    """Return the names of the hosts that are direct members of a group."""
    return sorted(inventory.groups[group].host_names)


def _groups(inventory, host):
    """Return the names of the groups of a host, including ancestors."""
    return sorted(g.name for g in inventory.get_host(host).get_groups())


def _warnings(plugin):
    """Return the warnings that the plugin displayed, as text."""
    warnings = []
    for name, args, _ in plugin.display.mock_calls:
        if name == "error_as_warning":
            warnings.append("%s: %s" % (args[0], args[1]))
        elif name == "warning":
            warnings.append(args[0])
    return warnings


def _summary(plugin):
    """Return the summary line that the plugin displayed."""
    lines = [c.args[0] for c in plugin.display.vv.call_args_list]
    assert len(lines) == 1
    return lines[0]


# ------------------------------------------------------------------------------


class TestVerifyFile:
    """Tests for the selection of the files the plugin reads."""

    @pytest.mark.parametrize(
        "name, expected",
        [("a.yml", True), ("a.yaml", True), ("a.json", False), ("a", False)],
    )
    def test_extensions(self, plugin, tmp_path, name, expected):
        """Only YAML files are accepted."""
        path = tmp_path / name
        path.write_text("")
        #
        assert plugin.verify_file(str(path)) is expected

    def test_missing(self, plugin, tmp_path):
        """A file that doesn't exist is not accepted."""
        assert plugin.verify_file(str(tmp_path / "a.yml")) is False


class TestOptions:
    """Tests for the options of an inventory source."""

    def test_plugin_name(self, plugin, inventory, tmp_path):
        """A source that names another plugin is rejected."""
        with pytest.raises(AnsibleParserError, match="Incorrect plugin name"):
            _parse(plugin, inventory, tmp_path, [], plugin="constructed")

    @pytest.mark.parametrize("source", ["", "instructions:\n"])
    def test_missing_instructions(self, plugin, inventory, tmp_path, source):
        """The ``instructions`` option is required, and can't be null."""
        path = tmp_path / "source.yml"
        path.write_text("plugin: reconstructed\n" + source)
        #
        with pytest.raises(AnsibleError, match="instructions"):
            plugin.parse(inventory, DataLoader(), str(path))

    def test_strictness_choices(self, plugin, inventory, tmp_path):
        """Only the documented values of ``strictness`` are accepted."""
        with pytest.raises(AnsibleError, match="strictness"):
            _parse(plugin, inventory, tmp_path, [], strictness="nope")

    @pytest.mark.parametrize(
        "instructions, message",
        [
            ("stop", "Instruction must be a dictionary: 'stop'"),
            ([1], "Instruction must be a dictionary: 1"),
            ([{"msg": "x"}], "Instruction has no 'action' field"),
        ],
    )
    def test_malformed_instructions(
        self, plugin, inventory, tmp_path, instructions, message
    ):
        """Instructions that aren't tables with an action are parse errors."""
        with pytest.raises(AnsibleParserError, match=message):
            _parse(plugin, inventory, tmp_path, instructions)

    def test_parse_error(self, plugin, inventory, tmp_path):
        """A parse error in the script stops everything, before any host is \
                processed."""
        script = [
            {"action": "create_group", "group": "g"},
            {"action": "nope"},
        ]
        #
        with pytest.raises(AnsibleParserError, match="Unknown action 'nope'"):
            _parse(plugin, inventory, tmp_path, script)
        #
        assert "g" not in inventory.groups


class TestStrictness:
    """Tests for the handling of errors that occur for a host."""

    SCRIPT = [
        {"action": "create_group", "group": "g", "add_host": True},
        {"action": "fail", "when": "inventory_hostname == 'h2'"},
        {"action": "set_fact", "name": "done", "value": True},
    ]
    """A script that fails for ``h2``, after adding it to a group."""

    def test_host(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, an error skips the host with a warning, \
                and the other hosts are processed."""
        _parse(plugin, inventory, tmp_path, self.SCRIPT, strictness="host")
        #
        if hasattr(Display, "error_as_warning"):
            warning = plugin.display.error_as_warning.call_args
            assert warning.args[0] == "reconstructed - error on host h2"
            assert str(warning.args[1]) == "fail requested (h2)"
        else:
            plugin.display.warning.assert_called_once_with(
                "reconstructed - error on host h2: fail requested (h2)"
            )
        assert _facts(inventory, "h1") == {"done": True}
        assert _facts(inventory, "h2") == {}
        assert _facts(inventory, "h3") == {"done": True}
        assert _summary(plugin).endswith(", 1 skipped")

    def test_host_by_default(self, plugin, inventory, tmp_path):
        """``strictness`` is ``host`` by default."""
        _parse(plugin, inventory, tmp_path, self.SCRIPT)
        #
        assert _facts(inventory, "h3") == {"done": True}
        assert _summary(plugin).endswith(", 1 skipped")

    def test_host_rollback(self, plugin, tmp_path):
        """With ``strictness: host``, a host whose script fails ends up as if \
                the script had never run for it: it leaves the groups the \
                script added it to, the groups created for it are removed, its \
                facts are restored, and it isn't renamed."""
        inventory = InventoryData()
        inventory.add_host("h1")
        for group in ("existing", "other"):
            inventory.add_group(group)
        inventory.add_child("existing", "h1")
        inventory.set_variable("h1", "x", "before")
        script = [
            {"action": "rename_host", "name": "h1x"},
            {"action": "add_host", "group": "existing"},
            {"action": "add_host", "group": "other"},
            {"action": "create_group", "group": "new", "parent": "other"},
            {"action": "add_host", "group": "new"},
            {"action": "set_fact", "name": "x", "value": "after"},
            {"action": "set_fact", "name": "y", "value": 1},
            {"action": "fail"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert sorted(inventory.hosts) == ["h1"]
        assert sorted(inventory.groups) == ["all", "existing", "other", "ungrouped"]
        assert _members(inventory, "existing") == ["h1"]
        assert _members(inventory, "other") == []
        assert inventory.groups["other"].child_groups == []
        assert _groups(inventory, "h1") == ["existing"]
        assert _facts(inventory, "h1") == {"x": "before"}

    def test_host_rollback_shared_group(self, plugin, tmp_path):
        """With ``strictness: host``, a group that a host whose script failed \
                joined is kept if another host's script created it, without \
                the failed host."""
        inventory = InventoryData()
        inventory.add_host("h1")
        inventory.add_host("h2")
        script = [
            {"action": "create_group", "group": "g", "add_host": True},
            {"action": "fail", "when": "inventory_hostname == 'h2'"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert _members(inventory, "g") == ["h1"]

    def test_rollback_nested_groups(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, groups created under one another by a \
                host whose script fails are removed, with their links."""
        script = [
            {"action": "create_group", "group": "a", "parent": "parent"},
            {"action": "create_group", "group": "b", "parent": "a"},
            {"action": "create_group", "group": "c", "parent": "b", "add_host": True},
            {"action": "fail"},
        ]
        groups = {h: _groups(inventory, h) for h in ("h1", "h2", "h3")}
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert sorted(inventory.groups) == ["all", "child", "parent", "ungrouped"]
        assert inventory.groups["parent"].child_groups == [inventory.groups["child"]]
        assert {h: _groups(inventory, h) for h in ("h1", "h2", "h3")} == groups
        assert _summary(plugin).endswith(", 3 skipped")

    def test_rollback_child_link(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a link between existing groups that a \
                host whose script fails added is removed, the depth of the \
                child group and the groups of its hosts are restored; a link \
                that existed is kept."""
        inventory.add_group("top")
        inventory.add_group("other")
        inventory.add_child("top", "other")
        script = [
            {"action": "add_child", "group": "parent", "child": "child"},
            {"action": "add_child", "group": "other", "child": "child"},
            {"action": "fail"},
        ]
        child = inventory.groups["child"]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert inventory.groups["other"].child_groups == []
        assert child.parent_groups == [inventory.groups["parent"]]
        assert child.depth == 1
        assert _groups(inventory, "h1") == ["child", "parent"]
        assert inventory.groups["top"].get_hosts() == []

    def test_rollback_child_link_hosts_cache(self, plugin, tmp_path):
        """With ``strictness: host``, a group whose child a host whose script \
                fails added no longer lists the child's hosts."""
        inventory = InventoryData()
        inventory.add_host("h1")
        inventory.add_host("h2")
        for group in ("p", "q", "c"):
            inventory.add_group(group)
        inventory.add_child("c", "h1")
        script = [
            {
                "action": "block",
                "when": "inventory_hostname == 'h1'",
                "block": [
                    {"action": "add_child", "group": "p", "child": "c"},
                    {"action": "add_child", "group": "q", "child": "p"},
                    {"action": "fail"},
                ],
            },
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert inventory.groups["p"].get_hosts() == []
        assert inventory.get_groups_dict()["p"] == []

    def test_rollback_direct_member_of_parent(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a host whose script fails after adding \
                it to a child of a group it is a member of stays in that \
                group."""
        script = [
            {"action": "add_host", "group": "child"},
            {"action": "fail"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert _members(inventory, "child") == ["h1"]
        assert _groups(inventory, "h2") == ["parent"]

    def test_rollback_dict_fact(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a dictionary fact that a host whose script \
                fails replaced gets its previous value back."""
        inventory.set_variable("h1", "x", {"a": 1})
        script = [
            {"action": "set_fact", "name": "x", "value": {"b": 2}},
            {"action": "set_fact", "name": "x", "value": {"c": 3}},
            {"action": "fail"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert _facts(inventory, "h1") == {"x": {"a": 1}}

    def test_rollback_run_once(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a ``run_once`` instruction that a host \
                whose script fails used up runs for the next host."""
        script = [
            {"action": "create_group", "group": "g", "run_once": True},
            {"action": "add_host", "group": "g"},
            {"action": "fail", "when": "inventory_hostname == 'h1'"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert _members(inventory, "g") == ["h2", "h3"]

    def test_rescue_no_rollback(self, plugin, inventory, tmp_path):
        """An error that ``rescue`` handles undoes nothing."""
        script = [
            {
                "action": "block",
                "block": [
                    {"action": "create_group", "group": "g", "add_host": True},
                    {"action": "set_fact", "name": "x", "value": 1},
                    {"action": "fail"},
                ],
                "rescue": [{"action": "set_var", "name": "r", "value": 1}],
            },
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        assert _members(inventory, "g") == ["h1", "h2", "h3"]
        assert _facts(inventory, "h2") == {"x": 1}
        assert _summary(plugin).endswith(", 0 skipped")

    def test_full(self, plugin, inventory, tmp_path):
        """With ``strictness: full``, an error stops everything."""
        with pytest.raises(AnsibleRuntimeError, match=r"fail requested \(h2\)"):
            _parse(plugin, inventory, tmp_path, self.SCRIPT, strictness="full")
        #
        assert [c for c in plugin.display.mock_calls if "warning" in c[0]] == []
        assert _facts(inventory, "h1") == {"done": True}
        assert _members(inventory, "g") == ["h1", "h2"]
        assert _facts(inventory, "h3") == {}

    def test_host_other_errors(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, an error in a condition skips the host."""
        script = [
            {"action": "stop", "when": "(inventory_hostname == 'h2') | ternary(2, 0)"},
            {"action": "set_fact", "name": "done", "value": True},
        ]
        #
        _parse(plugin, inventory, tmp_path, script, strictness="host")
        #
        [warning] = _warnings(plugin)
        assert warning.startswith("reconstructed - error on host h2: stop: condition")
        assert "did not evaluate to a boolean" in warning
        assert _facts(inventory, "h1") == {"done": True}
        assert _facts(inventory, "h3") == {"done": True}


class TestVariables:
    """Tests for the variables available to the script."""

    def test_precedence(self, plugin, inventory, tmp_path):
        """Host variables override those of the host's groups; a child \
                group's override its parent's, which override ``all``'s."""
        for name in ("a", "b", "c", "d"):
            inventory.set_variable("all", name, "all")
        for name in ("a", "b", "c"):
            inventory.set_variable("parent", name, "parent")
        for name in ("a", "b"):
            inventory.set_variable("child", name, "child")
        inventory.set_variable("h1", "a", "host")
        script = [
            {"action": "set_fact", "name": "r_" + name, "value": "{{ %s }}" % name}
            for name in ("a", "b", "c", "d")
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        facts = _facts(inventory, "h1")
        assert [facts["r_" + n] for n in "abcd"] == ["host", "child", "parent", "all"]

    def test_all_without_groups(self, plugin, inventory, tmp_path):
        """A host that is in no group gets the variables of ``all``."""
        inventory.set_variable("all", "a", "all")
        script = [{"action": "set_fact", "name": "r", "value": "{{ a }}"}]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert _facts(inventory, "h3")["r"] == "all"

    def test_all_member(self, plugin, inventory, tmp_path):
        """A host that is already a member of ``all`` gets its variables."""
        inventory.reconcile_inventory()
        inventory.set_variable("all", "a", "all")
        inventory.set_variable("parent", "a", "parent")
        script = [{"action": "set_fact", "name": "r", "value": "{{ a }}"}]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert [_facts(inventory, h)["r"] for h in ("h1", "h2", "h3")] == [
            "parent",
            "parent",
            "all",
        ]

    def test_magic_variables(self, plugin, inventory, tmp_path):
        """The host's name and groups are available."""
        script = [
            {"action": "set_fact", "name": "name", "value": "{{ inventory_hostname }}"},
            {"action": "set_fact", "name": "groups", "value": "{{ group_names }}"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert _facts(inventory, "h1") == {"name": "h1", "groups": ["child", "parent"]}

    def test_group_names_updated(self, plugin, inventory, tmp_path):
        """``group_names`` includes the groups that the script added the host \
                to, with ``create_group`` or ``add_host``."""
        script = [
            {"action": "create_group", "group": "g", "add_host": True},
            {"action": "set_fact", "name": "created", "value": "{{ group_names }}"},
            {"action": "add_host", "group": "child"},
            {"action": "set_fact", "name": "added", "value": "{{ group_names }}"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        facts = _facts(inventory, "h3")
        assert facts["created"] == ["g"]
        assert facts["added"] == ["child", "g", "parent"]

    def test_group_names_new_parent(self, plugin, inventory, tmp_path):
        """``group_names`` includes the groups that the script made parents \
                of the host's groups, with ``add_child`` or ``create_group``."""
        script = [
            {"action": "create_group", "group": "top"},
            {"action": "add_child", "group": "top", "child": "child"},
            {"action": "set_fact", "name": "child", "value": "{{ group_names }}"},
            {"action": "create_group", "group": "above"},
            {"action": "create_group", "group": "parent", "parent": "above"},
            {"action": "set_fact", "name": "parent", "value": "{{ group_names }}"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        facts = _facts(inventory, "h1")
        assert facts["child"] == ["child", "parent", "top"]
        assert facts["parent"] == ["above", "child", "parent", "top"]

    def test_group_names_hidden_by_local(self, plugin, inventory, tmp_path):
        """A local variable named ``group_names`` still hides the updated \
                value, which shows once the local variable goes out of scope."""
        script = [
            {"action": "add_host", "group": "parent", "vars": {"group_names": "l"}},
            {"action": "set_fact", "name": "vars", "value": "{{ group_names }}"},
            {"action": "set_var", "name": "group_names", "value": "l"},
            {"action": "add_host", "group": "child"},
            {"action": "set_fact", "name": "set_var", "value": "{{ group_names }}"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        facts = _facts(inventory, "h3")
        assert facts["vars"] == ["parent"]
        assert facts["set_var"] == "l"


class TestRename:
    """Tests for the renaming of hosts by the plugin."""

    def test_after_all_hosts(self, plugin, inventory, tmp_path):
        """Hosts are renamed once the script has run for every host."""
        seen = []
        exec_for_host = plugin.exec_for_host

        def spy(host, *args):
            seen.append((host, sorted(inventory.hosts)))
            return exec_for_host(host, *args)

        plugin.exec_for_host = spy
        script = [{"action": "rename_host", "name": "{{ inventory_hostname }}x"}]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert seen == [(h, ["h1", "h2", "h3"]) for h in ("h1", "h2", "h3")]
        assert sorted(inventory.hosts) == ["h1x", "h2x", "h3x"]
        assert _members(inventory, "child") == ["h1x"]
        assert _summary(plugin) == (
            "reconstructed: source.yml: 3 hosts, 0 groups created, 3 renamed, "
            "0 skipped"
        )

    def test_case_only(self, plugin, inventory, tmp_path):
        """A rename that only changes the case of the name is applied."""
        script = [
            {
                "action": "rename_host",
                "name": "H1",
                "when": "inventory_hostname == 'h1'",
            }
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert sorted(inventory.hosts) == ["H1", "h2", "h3"]
        assert ", 1 renamed," in _summary(plugin)

    @pytest.mark.parametrize(
        "new_names",
        [
            {"a": "b", "b": "c"},
            {"b": "c", "a": "b"},
            {"a": "b", "b": "a"},
            {"a": "b", "b": "c", "c": "a"},
            {"a": "A", "A": "a"},
        ],
        ids=["chain", "chain-reversed", "swap", "cycle", "case-swap"],
    )
    def test_existing_names(self, plugin, tmp_path, new_names):
        """A host can be renamed to the name of another host that is renamed \
                too, whatever the order of the hosts; each host keeps its \
                variables, groups and identifier."""
        inventory = InventoryData()
        uuids = {}
        for host, new_name in new_names.items():
            inventory.add_host(host)
            inventory.add_group("g_" + host)
            inventory.add_child("g_" + host, host)
            inventory.set_variable(host, "old", host)
            inventory.set_variable(host, "new", new_name)
            uuids[host] = inventory.hosts[host]._uuid
        script = [{"action": "rename_host", "name": "{{ new }}"}]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert sorted(inventory.hosts) == sorted(new_names.values())
        for old, new in new_names.items():
            assert _facts(inventory, new)["old"] == old
            assert _members(inventory, "g_" + old) == [new]
            assert inventory.hosts[new]._uuid == uuids[old]
        assert _summary(plugin).endswith(", %d renamed, 0 skipped" % len(new_names))

    def test_own_name(self, plugin, inventory, tmp_path):
        """A rename to the host's own name changes nothing, and is not \
                counted."""
        script = [{"action": "rename_host", "name": "{{ inventory_hostname }}"}]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "h3"]
        assert _members(inventory, "child") == ["h1"]
        assert _summary(plugin).endswith(", 0 renamed, 0 skipped")

    @staticmethod
    def _rename(plugin, inventory, tmp_path, new_names, strictness):
        """Run a script that renames hosts.

        Args:
            plugin: the plugin instance
            inventory: the inventory
            tmp_path: the directory to write the source file to
            new_names: the new name of each host to rename
            strictness: the source's strictness
        """
        for host, new_name in new_names.items():
            inventory.set_variable(host, "new", new_name)
        script = [
            {"action": "rename_host", "name": "{{ new }}", "when": "new is defined"}
        ]
        _parse(plugin, inventory, tmp_path, script, strictness=strictness)

    DUPLICATE = {"h1": "a", "h2": "h3"}
    """Renames of ``h1`` to ``a``, and of ``h2`` to ``h3``, which is not \
    renamed."""

    COLLISION = {"h1": "x", "h2": "x", "h3": "y"}
    """Renames of two hosts to the same name, and of a third host."""

    def test_duplicate_full(self, plugin, inventory, tmp_path):
        """With ``strictness: full``, a rename to the final name of another \
                host is an error, and no host is renamed."""
        with pytest.raises(AnsibleError, match="cannot rename h2 to h3"):
            self._rename(plugin, inventory, tmp_path, self.DUPLICATE, "full")
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "h3"]

    def test_duplicate_host(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a host whose new name is the final name \
                of another host is skipped with a warning and keeps its name; \
                the other hosts are renamed."""
        self._rename(plugin, inventory, tmp_path, self.DUPLICATE, "host")
        #
        assert sorted(inventory.hosts) == ["a", "h2", "h3"]
        warnings = _warnings(plugin)
        assert len(warnings) == 1
        assert warnings[0].startswith("reconstructed - error on host h2")
        assert _summary(plugin).endswith(", 1 renamed, 1 skipped")

    def test_collision_full(self, plugin, inventory, tmp_path):
        """With ``strictness: full``, two hosts renamed to the same name are \
                an error, and no host is renamed."""
        with pytest.raises(
            AnsibleError, match="rename_host: cannot rename h1 to x: other hosts"
        ):
            self._rename(plugin, inventory, tmp_path, self.COLLISION, "full")
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "h3"]

    def test_collision_host(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, two hosts renamed to the same name are \
                both skipped with a warning and keep their names; the other \
                hosts are renamed."""
        self._rename(plugin, inventory, tmp_path, self.COLLISION, "host")
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "y"]
        warnings = sorted(_warnings(plugin))
        assert len(warnings) == 2
        assert warnings[0].startswith("reconstructed - error on host h1")
        assert warnings[1].startswith("reconstructed - error on host h2")
        assert _summary(plugin).endswith(", 1 renamed, 2 skipped")

    def test_cascade_host(self, plugin, inventory, tmp_path):
        """With ``strictness: host``, a host that keeps its name because its \
                rename conflicts makes the rename of another host to that \
                name conflict too."""
        inventory.add_host("h4")
        #
        new_names = {"h1": "h2", "h2": "h3", "h4": "a"}
        self._rename(plugin, inventory, tmp_path, new_names, "host")
        #
        assert sorted(inventory.hosts) == ["a", "h1", "h2", "h3"]
        assert _warnings(plugin) == [
            "reconstructed - error on host h2: "
            "rename_host: cannot rename h2 to h3: a host keeps that name",
            "reconstructed - error on host h1: "
            "rename_host: cannot rename h1 to h2: a host keeps that name",
        ]
        assert _summary(plugin).endswith(", 1 renamed, 2 skipped")

    def test_case_differs(self, plugin, inventory, tmp_path):
        """A rename to a name that differs only in case from the name of a \
                host that keeps it does not conflict."""
        self._rename(plugin, inventory, tmp_path, {"h2": "H1"}, "full")
        #
        assert sorted(inventory.hosts) == ["H1", "h1", "h3"]
        assert _members(inventory, "child") == ["h1"]
        assert _members(inventory, "parent") == ["H1"]

    @pytest.mark.parametrize("name", ["localhost", "127.0.0.1"])
    def test_localhost(self, plugin, inventory, tmp_path, name):
        """A host can be renamed to ``localhost`` when the inventory has no \
                such host, without creating the implicit one."""
        self._rename(plugin, inventory, tmp_path, {"h1": name}, "full")
        #
        assert sorted(inventory.hosts) == sorted(["h2", "h3", name])
        assert _members(inventory, "child") == [name]
        assert inventory.localhost is inventory.hosts[name]

    def test_localhost_swap(self, plugin, inventory, tmp_path):
        """A host can swap its name with ``localhost``, which then is the \
                inventory's localhost, without a duplicate localhost \
                warning."""
        inventory.add_host("localhost")
        #
        with mock.patch("ansible.inventory.data.display") as display:
            self._rename(
                plugin,
                inventory,
                tmp_path,
                {"h1": "localhost", "localhost": "h1"},
                "full",
            )
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "h3", "localhost"]
        assert _members(inventory, "child") == ["localhost"]
        assert inventory.localhost is inventory.hosts["localhost"]
        assert display.warning.call_args_list == []

    def test_real_localhost(self, plugin, inventory, tmp_path):
        """A rename to ``localhost`` conflicts when the inventory has a \
                ``localhost`` host."""
        inventory.add_host("localhost")
        #
        self._rename(plugin, inventory, tmp_path, {"h1": "localhost"}, "host")
        #
        assert sorted(inventory.hosts) == ["h1", "h2", "h3", "localhost"]
        assert _warnings(plugin) == [
            "reconstructed - error on host h1: rename_host: cannot rename h1 to "
            "localhost: a host keeps that name"
        ]


class TestDisplay:
    """Tests for what the plugin displays, depending on the verbosity."""

    SCRIPT = [
        {"action": "create_group", "group": "g", "run_once": True},
        {
            "action": "block",
            "loop": ["a"],
            "block": [{"action": "create_group", "group": "g_{{ item }}"}],
            "rescue": [{"action": "stop"}],
        },
    ]
    """A small script, with a block."""

    def test_summary(self, inventory, tmp_path):
        """The summary counts the hosts, groups created, hosts renamed and \
                hosts skipped."""
        plugin = _plugin()
        script = [
            {
                "action": "create_group",
                "group": "g_{{ inventory_hostname }}",
                "when": "inventory_hostname != 'h3'",
            },
            {
                "action": "rename_host",
                "name": "x",
                "when": "inventory_hostname == 'h1'",
            },
            {"action": "fail", "when": "inventory_hostname == 'h2'"},
        ]
        #
        _parse(plugin, inventory, tmp_path, script)
        #
        # The group of the skipped host is removed.
        assert _summary(plugin) == (
            "reconstructed: source.yml: 3 hosts, 1 groups created, 1 renamed, "
            "1 skipped"
        )

    @pytest.mark.parametrize("verbosity, dumped", [(3, False), (4, True)])
    def test_dump(self, inventory, tmp_path, verbosity, dumped):
        """The parsed program is displayed with verbosity 4."""
        plugin = _plugin(verbosity)
        #
        _parse(plugin, inventory, tmp_path, self.SCRIPT)
        #
        calls = plugin.display.vvvv.call_args_list
        if not dumped:
            assert calls == []
            return
        assert calls == [
            mock.call(
                "reconstructed: source.yml: parsed program:\n"
                "\n"
                "  {run_once}\n"
                "  create_group(group='g',add_host=False)\n"
                "  \n"
                "  {loop[item]: ['a']}\n"
                "  block(...):\n"
                "    block:\n"
                "      create_group(group='g_{{ item }}',add_host=False)\n"
                "    rescue:\n"
                "      stop()\n"
                "\n"
            )
        ]

    @pytest.mark.parametrize("verbosity, traced", [(2, []), (3, ["h1", "h3"])])
    def test_trace_option(self, inventory, tmp_path, verbosity, traced):
        """The hosts that match ``trace_hosts`` are traced with verbosity 3."""
        plugin = _plugin(verbosity)
        #
        _parse(plugin, inventory, tmp_path, self.SCRIPT, trace_hosts=["h1", "*3"])
        #
        hosts = [c.kwargs["host"] for c in plugin.display.vvv.call_args_list]
        assert sorted(set(hosts)) == traced

    def test_trace_environment(self, inventory, tmp_path, monkeypatch):
        """``trace_hosts`` can be set through the environment."""
        monkeypatch.setenv("RECONSTRUCTED_TRACE_HOSTS", "h2")
        plugin = _plugin(3)
        #
        _parse(plugin, inventory, tmp_path, self.SCRIPT)
        #
        lines = [
            (c.kwargs["host"], c.args[0]) for c in plugin.display.vvv.call_args_list
        ]
        assert lines == [
            ("h2", "script source.yml"),
            ("h2", "  create_group g"),
            ("h2", "    run_once: already executed, skipped"),
            ("h2", "  block"),
            ("h2", "    loop: ['a']"),
            ("h2", "    item='a'"),
            ("h2", "      block:"),
            ("h2", "        create_group g_{{ item }}"),
            ("h2", "          group g_a: exists"),
        ]


def test_run_once(plugin, inventory, tmp_path):
    """An instruction with ``run_once`` only runs for the first host."""
    script = [
        {"action": "create_group", "group": "g", "add_host": True, "run_once": True}
    ]
    #
    _parse(plugin, inventory, tmp_path, script)
    #
    assert _members(inventory, "g") == ["h1"]


def test_stop(plugin, inventory, tmp_path):
    """A ``stop`` ends the script for the host, and the next hosts are \
            processed."""
    script = [
        {"action": "stop", "when": "inventory_hostname == 'h2'"},
        {"action": "set_fact", "name": "done", "value": True},
    ]
    #
    _parse(plugin, inventory, tmp_path, script)
    #
    assert [_facts(inventory, h) for h in ("h1", "h2", "h3")] == [
        {"done": True},
        {},
        {"done": True},
    ]
    assert _summary(plugin).endswith(", 0 skipped")


def test_template_cache(plugin, inventory, tmp_path, monkeypatch):
    """The plugin compiles each template once for each templar it uses, \
            without a warning."""
    template = "{{ inventory_hostname | upper }}"
    script = [{"action": "set_fact", "name": "x", "value": template}]
    compiled = []
    original = jinja2.Environment.compile

    def compile(self, source, *args, **kwargs):
        compiled.append(source)
        return original(self, source, *args, **kwargs)

    monkeypatch.setattr(jinja2.Environment, "compile", compile)
    templars = []
    #
    for _ in range(2):
        _parse(plugin, inventory, tmp_path, script)
        if not any(t is plugin.templar for t in templars):
            templars.append(plugin.templar)
    #
    assert compiled.count(template) == len(templars)
    assert _facts(inventory, "h3") == {"x": "H3"}
    assert _warnings(plugin) == []
