"""Unit tests for the ``fail`` and ``stop`` instructions."""
import pytest
from unittest import mock
from ansible.errors import AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData

from . import parse_script, reconstructed, run_instructions, run_script


@pytest.fixture
def inventory():
    """An inventory with two hosts."""
    inventory = InventoryData()
    inventory.add_host("h1")
    inventory.add_host("h2")
    return inventory


def _facts(inventory, host="h1"):
    """Return the names of the facts set on a host by a script."""
    return sorted(
        k
        for k in inventory.get_host(host).vars
        if k not in ("inventory_file", "inventory_dir")
    )


def _fact(name, **fields):
    """Build a ``set_fact`` instruction that sets a fact to ``True``."""
    record = {"action": "set_fact", "name": name, "value": True}
    record.update(fields)
    return record


# ------------------------------------------------------------------------------


class TestFail:
    """Tests for the ``fail`` instruction."""

    def test_parse_without_message(self, inventory):
        """The message is optional."""
        instr = parse_script(inventory, [{"action": "fail"}])[0]
        #
        assert instr._message is None
        assert instr.repr_instruction_only() == "fail()"
        assert instr.dump() == ["fail()"]

    def test_parse_message(self, inventory):
        """The message is stored, and appears in the representation."""
        instr = parse_script(inventory, [{"action": "fail", "msg": "boom {{ x }}"}])[0]
        #
        assert instr._message == "boom {{ x }}"
        assert instr.repr_instruction_only() == "fail(boom {{ x }})"

    def test_parse_message_field(self, inventory):
        """The message's field is ``msg``: ``message`` is rejected."""
        with pytest.raises(AnsibleParserError, match="unsupported fields: message"):
            parse_script(inventory, [{"action": "fail", "message": "boom"}])

    def test_trace_label(self, inventory):
        """The trace identifies the instruction by its action only."""
        instr = parse_script(inventory, [{"action": "fail", "msg": "boom"}])[0]
        #
        assert instr.trace_fields() == []
        assert instr.trace_label() == "fail"

    def test_default_message(self, inventory):
        """Without a message, the error names the host."""
        with pytest.raises(AnsibleRuntimeError, match=r"^fail requested \(h1\)$"):
            run_script(inventory, [{"action": "fail"}], "h1")

    def test_templated_message(self, inventory):
        """The message is rendered with the variables."""
        script = [{"action": "fail", "msg": "boom {{ x }}"}]
        #
        with pytest.raises(AnsibleRuntimeError, match="^boom 12$"):
            run_script(inventory, script, "h1", {"x": 12})

    def test_interrupts(self, inventory):
        """The instructions that follow are not executed."""
        script = [_fact("before"), {"action": "fail"}, _fact("after")]
        #
        with pytest.raises(AnsibleRuntimeError):
            run_script(inventory, script, "h1")
        #
        assert _facts(inventory) == ["before"]

    def test_condition(self, inventory):
        """A ``fail`` whose condition is false does nothing."""
        script = [{"action": "fail", "when": "x == 1"}, _fact("after")]
        #
        run_script(inventory, script, "h1", {"x": 2})
        #
        assert _facts(inventory) == ["after"]

    def test_trace(self, inventory):
        """The rendered message is traced."""
        display = mock.MagicMock()
        script = [{"action": "fail", "msg": "boom {{ 'x' }}"}]
        #
        with pytest.raises(AnsibleRuntimeError):
            run_script(
                inventory, script, "h1", trace=reconstructed.Tracer(display, "h1")
            )
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "fail",
            "  failed: boom x",
        ]


class TestStop:
    """Tests for the ``stop`` instruction."""

    def test_parse(self, inventory):
        """The instruction has no fields of its own."""
        instr = parse_script(inventory, [{"action": "stop"}])[0]
        #
        assert isinstance(instr, reconstructed.RciStop)
        assert instr.repr_instruction_only() == "stop()"
        assert instr.dump() == ["stop()"]
        assert instr.trace_label() == "stop"

    def test_parse_unknown_field(self, inventory):
        """Fields of other instructions are rejected."""
        with pytest.raises(AnsibleParserError, match="unsupported fields: msg"):
            parse_script(inventory, [{"action": "stop", "msg": "x"}])

    def test_execute(self, inventory):
        """The instruction asks for the script to be interrupted."""
        instr = parse_script(inventory, [{"action": "stop"}])[0]
        #
        rv = instr.run_for("h1", reconstructed.Context({}))
        #
        assert rv is False

    def test_interrupts(self, inventory):
        """The instructions that follow are not executed, and no error \
                occurs."""
        script = [_fact("before"), {"action": "stop"}, _fact("after")]
        #
        run_script(inventory, script, "h1")
        #
        assert _facts(inventory) == ["before"]

    def test_loop(self, inventory):
        """A ``stop`` in a loop interrupts the loop, too."""
        script = [
            {
                "action": "block",
                "loop": ["a", "b"],
                "block": [
                    _fact("in_{{ item }}"),
                    {"action": "stop", "when": "item == 'a'"},
                ],
            },
            _fact("after"),
        ]
        #
        run_script(inventory, script, "h1")
        #
        assert _facts(inventory) == ["in_a"]

    def test_condition(self, inventory):
        """Only the hosts for which the condition is true are stopped."""
        instructions = parse_script(
            inventory, [{"action": "stop", "when": "x == 1"}, _fact("after")]
        )
        #
        run_instructions(instructions, "h1", {"x": 1})
        run_instructions(instructions, "h2", {"x": 2})
        #
        assert _facts(inventory, "h1") == []
        assert _facts(inventory, "h2") == ["after"]

    def test_trace(self, inventory):
        """The interruption is traced."""
        display = mock.MagicMock()
        #
        run_script(
            inventory,
            [{"action": "stop"}],
            "h1",
            trace=reconstructed.Tracer(display, "h1"),
        )
        #
        assert [c.args[0] for c in display.vvv.call_args_list] == [
            "stop",
            "  script stopped",
        ]
