"""Unit tests for the tracing of a script's execution."""
import pytest
from unittest import mock
from ansible.inventory.data import InventoryData
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from . import reconstructed, trust_as_template


def _trusted(data):
    """Mark every string in a script as trusted, as the inventory loader does."""
    if isinstance(data, str):
        return trust_as_template(data)
    if isinstance(data, list):
        return [_trusted(v) for v in data]
    if isinstance(data, dict):
        return {k: _trusted(v) for k, v in data.items()}
    return data


class TestTracer:
    """Tests for the tracer of a host."""

    @pytest.fixture
    def tracer(self):
        return reconstructed.Tracer(mock.MagicMock(), "host")

    def test_format(self, tracer):
        """Arguments are formatted into the message, which is displayed with \
                verbosity 3 for the host."""
        tracer("%s = %r", "a", "b")
        #
        tracer._display.vvv.assert_called_once_with("a = 'b'", host="host")

    def test_no_arguments(self, tracer):
        """Without arguments, the message is displayed as is."""
        tracer("100%")
        #
        tracer._display.vvv.assert_called_once_with("100%", host="host")

    def test_nested(self, tracer):
        """Lines are indented within ``nested()``, including after an error."""
        with tracer.nested():
            tracer("one")
            with pytest.raises(RuntimeError):
                with tracer.nested():
                    tracer("two")
                    raise RuntimeError
            tracer("three")
        tracer("four")
        #
        assert tracer._display.vvv.call_args_list == [
            mock.call("  one", host="host"),
            mock.call("    two", host="host"),
            mock.call("  three", host="host"),
            mock.call("four", host="host"),
        ]


def test_no_tracer():
    """The tracer of hosts that are not traced accepts the same calls."""
    with reconstructed.NO_TRACE.nested():
        reconstructed.NO_TRACE("%s", "a")


class TestGetTracer:
    """Tests for the selection of the hosts to trace."""

    @pytest.fixture
    def plugin(self):
        plugin = reconstructed.InventoryModule()
        plugin.display = mock.MagicMock()
        return plugin

    @pytest.mark.parametrize(
        "host, patterns",
        [("vm01", ["vm01"]), ("vm01", ["nope", "vm0?"]), ("vm01", ["*"])],
    )
    def test_match(self, plugin, host, patterns):
        """A host whose name matches one of the patterns is traced."""
        tracer = plugin.get_tracer(host, patterns)
        #
        assert isinstance(tracer, reconstructed.Tracer)
        assert tracer._host_name == host
        assert tracer._display is plugin.display

    @pytest.mark.parametrize(
        "host, patterns", [("vm01", []), ("vm01", ["vm1*"]), ("vm01", ["VM01"])]
    )
    def test_no_match(self, plugin, host, patterns):
        """A host whose name matches none of the patterns is not traced."""
        assert plugin.get_tracer(host, patterns) is reconstructed.NO_TRACE


class TestScriptTrace:
    """Trace of a script executed with a real templar and inventory."""

    @pytest.fixture
    def inventory(self):
        inventory = InventoryData()
        inventory.add_host("h1")
        inventory.add_host("h2")
        return inventory

    @pytest.fixture
    def display(self):
        return mock.MagicMock()

    def run(self, inventory, display, script, host):
        """Run a script for a host, and return the lines of its trace."""
        templar = Templar(loader=DataLoader())
        instructions = [
            reconstructed.parse_instruction(inventory, templar, display, record)
            for record in _trusted(script)
        ]
        context = reconstructed.Context({}, reconstructed.Tracer(display, host))
        for instruction in instructions:
            if not instruction.run_for(host, context):
                break
        lines = [c.args[0] for c in display.vvv.call_args_list]
        assert all(c.kwargs == {"host": host} for c in display.vvv.call_args_list)
        display.vvv.reset_mock()
        return lines

    def test_script(self, inventory, display):
        """Instructions, conditions, loop items, locals, block sections and \
                effects are traced, indented by nesting."""
        script = [
            {"action": "create_group", "group": "parent"},
            {
                "action": "create_group",
                "loop": ["a", "b"],
                "when": "item != 'b'",
                "group": "g_{{ item }}",
                "parent": "parent",
                "add_host": True,
            },
            {
                "action": "block",
                "vars": {"x": "{{ 'two' }}"},
                "block": [{"action": "fail", "msg": "boom {{ x }}"}],
                "rescue": [
                    {
                        "action": "set_var",
                        "name": "err",
                        "value": "{{ reconstructed_error }}",
                    }
                ],
                "always": [
                    {"action": "set_fact", "name": "done", "value": "{{ 'yes' }}"}
                ],
            },
            {"action": "stop"},
            {"action": "create_group", "group": "never"},
        ]
        #
        lines = self.run(inventory, display, script, "h1")
        #
        assert lines == [
            "create_group parent",
            "  group parent: created",
            "create_group g_{{ item }}",
            "  loop: ['a', 'b']",
            "  item='a'",
            "    when \"item != 'b'\": true",
            "    group g_a: created, child of parent, host added",
            "  item='b'",
            "    when \"item != 'b'\": false, skipped",
            "block",
            "  var x = 'two'",
            "  block:",
            "    fail",
            "      failed: boom two",
            "  rescue, after error: boom two",
            "    set_var err",
            "      var err = 'boom two'",
            "  always:",
            "    set_fact done",
            "      fact done = 'yes'",
            "stop",
            "  script stopped",
        ]

    def test_run_once(self, inventory, display):
        """An instruction that already ran for another host is traced as \
                skipped."""
        script = [{"action": "create_group", "group": "g", "run_once": True}]
        templar = Templar(loader=DataLoader())
        instruction = reconstructed.parse_instruction(
            inventory, templar, display, _trusted(script[0])
        )
        #
        for host in ("h1", "h2"):
            context = reconstructed.Context({}, reconstructed.Tracer(display, host))
            instruction.run_for(host, context)
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "create_group g",
            "  group g: created",
            "create_group g",
            "  run_once: already executed, skipped",
        ]
