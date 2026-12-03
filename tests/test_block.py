"""Unit tests for the ``block`` instruction."""
import pytest
from ansible.errors import AnsibleParserError, AnsibleRuntimeError
from ansible.inventory.data import InventoryData

from . import known_bug, parse_script, run_script


@pytest.fixture
def inventory():
    """An inventory with a host."""
    inventory = InventoryData()
    inventory.add_host("h1")
    return inventory


def _step(name):
    """Build an instruction that appends a name, which may be a template, to \
            the ``steps`` fact."""
    return {
        "action": "set_fact",
        "vars": {"step": name},
        "name": "steps",
        "value": "{{ steps + [step] }}",
    }


def _fail(msg="boom"):
    """Build a ``fail`` instruction."""
    return {"action": "fail", "msg": msg}


def _run(inventory, script):
    """Run a script for the host, and return the steps it went through and \
            the error it raised, if any."""
    error = None
    try:
        run_script(inventory, script, "h1", {"steps": []})
    except AnsibleRuntimeError as e:
        error = str(e)
    return inventory.get_host("h1").vars.get("steps", []), error


def _facts(inventory):
    """Return the facts set on the host by a script."""
    return {
        k: v
        for k, v in inventory.get_host("h1").vars.items()
        if k not in ("inventory_file", "inventory_dir", "steps")
    }


# ------------------------------------------------------------------------------


class TestParse:
    """Parsing of the instruction's own fields."""

    def test_missing_block(self, inventory):
        """The ``block`` field is required."""
        with pytest.raises(AnsibleParserError, match="missing 'block'"):
            parse_script(inventory, [{"action": "block", "rescue": []}])

    @pytest.mark.parametrize("field", ["block", "rescue", "always"])
    @pytest.mark.parametrize("value", [{"action": "stop"}, "stop", None])
    def test_not_a_list(self, inventory, field, value):
        """Each section must be a list."""
        record = {"action": "block", "block": []}
        record[field] = value
        #
        with pytest.raises(AnsibleParserError, match="'%s' field must" % field):
            parse_script(inventory, [record])

    def test_sections(self, inventory):
        """Each section's instructions are parsed; missing sections are empty."""
        instr = parse_script(
            inventory, [{"action": "block", "block": [{"action": "stop"}]}]
        )[0]
        #
        assert [i._action for i in instr._block] == ["stop"]
        assert instr._rescue == []
        assert instr._always == []

    @pytest.mark.parametrize("field", ["block", "rescue", "always"])
    def test_section_error(self, inventory, field):
        """An error in one of the sections' instructions is reported."""
        record = {"action": "block", "block": []}
        record[field] = [{"action": "stop"}, {"action": "nope"}]
        #
        with pytest.raises(AnsibleParserError, match="Unknown action 'nope'"):
            parse_script(inventory, [record])

    @pytest.mark.parametrize(
        "bad, message",
        [
            ({"msg": "x"}, "Instruction has no 'action' field"),
            ("stop", "Instruction must be a dictionary"),
            (["stop"], "Instruction must be a dictionary"),
            ({"action": ["stop"]}, "'action' field must be a string"),
        ],
    )
    def test_malformed_instruction(self, inventory, bad, message):
        """An instruction that isn't a table with an action is a parse error."""
        with pytest.raises(AnsibleParserError, match=message):
            parse_script(inventory, [{"action": "block", "block": [bad]}])

    def test_locals_accepted(self, inventory):
        """The ``locals`` field is accepted."""
        parse_script(inventory, [{"action": "block", "locals": {"x": 1}, "block": []}])


class TestRepresentation:
    """Representations of the instruction."""

    def test_repr(self, inventory):
        """The representation contains the representation of each section."""
        instr = parse_script(
            inventory,
            [
                {
                    "action": "block",
                    "block": [{"action": "stop"}],
                    "always": [{"action": "fail"}, {"action": "stop"}],
                }
            ],
        )[0]
        #
        assert instr.repr_instruction_only() == (
            "block(block=[stop()], rescue=[], always=[fail(), stop()])"
        )
        assert instr.trace_label() == "block"

    def test_dump(self, inventory):
        """The dump shows the sections that are not empty, indented, with \
                their instructions separated by empty lines."""
        script = [
            {
                "action": "block",
                "when": "x",
                "block": [
                    {"action": "stop", "run_once": True},
                    {
                        "action": "block",
                        "block": [{"action": "stop"}],
                        "always": [{"action": "fail"}],
                    },
                ],
                "always": [{"action": "stop"}],
            }
        ]
        #
        dump = parse_script(inventory, script)[0].dump()
        #
        assert dump == [
            "{when: 'x'}",
            "block(...):",
            "  block:",
            "    {run_once}",
            "    stop()",
            "",
            "    block(...):",
            "      block:",
            "        stop()",
            "      always:",
            "        fail()",
            "  always:",
            "    stop()",
        ]


class TestExecute:
    """Execution of the instruction."""

    def test_success(self, inventory):
        """Without errors, the ``block`` section runs, then ``always``."""
        script = [
            {
                "action": "block",
                "block": [_step("b1"), _step("b2")],
                "rescue": [_step("r1")],
                "always": [_step("a1"), _step("a2")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["b1", "b2", "a1", "a2", "after"], None)

    def test_rescue(self, inventory):
        """After an error, the rest of the ``block`` section is skipped, the \
                ``rescue`` section runs with the error's message in \
                ``reconstructed_error``, then ``always`` runs."""
        script = [
            {
                "action": "block",
                "block": [_step("b1"), _fail("boom {{ 1 + 1 }}"), _step("b2")],
                "rescue": [
                    _step("r1"),
                    {
                        "action": "set_fact",
                        "name": "error",
                        "value": "{{ reconstructed_error }}",
                    },
                ],
                "always": [_step("a1")],
            },
            _step("after"),
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["b1", "r1", "a1", "after"], None)
        assert _facts(inventory) == {"error": "boom 2"}

    @pytest.mark.parametrize("rescue", [None, []])
    def test_no_rescue(self, inventory, rescue):
        """Without a ``rescue`` section, the error is raised once ``always`` \
                has run."""
        record = {
            "action": "block",
            "block": [_step("b1"), _fail(), _step("b2")],
            "always": [_step("a1")],
        }
        if rescue is not None:
            record["rescue"] = rescue
        #
        result = _run(inventory, [record, _step("after")])
        #
        assert result == (["b1", "a1"], "boom")

    def test_error_in_rescue(self, inventory):
        """An error in the ``rescue`` section is raised once ``always`` has \
                run."""
        script = [
            {
                "action": "block",
                "block": [_fail("first")],
                "rescue": [_step("r1"), _fail("second"), _step("r2")],
                "always": [_step("a1")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["r1", "a1"], "second")

    def test_error_in_always(self, inventory):
        """An error in the ``always`` section is raised."""
        script = [
            {
                "action": "block",
                "block": [_step("b1")],
                "rescue": [_step("r1")],
                "always": [_fail(), _step("a1")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["b1"], "boom")

    def test_stop_in_block(self, inventory):
        """A ``stop`` in the ``block`` section skips the rest of the section \
                and of the script, but ``always`` still runs."""
        script = [
            {
                "action": "block",
                "block": [_step("b1"), {"action": "stop"}, _step("b2")],
                "rescue": [_step("r1")],
                "always": [_step("a1")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["b1", "a1"], None)

    def test_stop_in_rescue(self, inventory):
        """A ``stop`` in the ``rescue`` section skips the rest of the section \
                and of the script, but ``always`` still runs."""
        script = [
            {
                "action": "block",
                "block": [_fail()],
                "rescue": [_step("r1"), {"action": "stop"}, _step("r2")],
                "always": [_step("a1")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["r1", "a1"], None)

    @pytest.mark.parametrize(
        "block, rescue, expected",
        [
            ([_step("b1")], [_step("r1")], (["b1", "a1"], None)),
            ([_fail()], [_step("r1")], (["r1", "a1"], None)),
            ([_fail()], [], (["a1"], "boom")),
        ],
        ids=["success", "rescued", "unhandled"],
    )
    def test_stop_in_always(self, inventory, block, rescue, expected):
        """A ``stop`` in the ``always`` section skips the rest of the section \
                and of the script, but doesn't discard an error that \
                ``rescue`` didn't handle."""
        script = [
            {
                "action": "block",
                "block": block,
                "rescue": rescue,
                "always": [_step("a1"), {"action": "stop"}, _step("a2")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == expected

    def test_stop_in_nested_always(self, inventory):
        """A ``stop`` in a nested block's ``always`` section skips the rest of \
                the outer block's section and of the script, but the outer \
                ``always`` section still runs."""
        script = [
            {
                "action": "block",
                "block": [
                    {
                        "action": "block",
                        "block": [_step("inner")],
                        "always": [{"action": "stop"}],
                    },
                    _step("b2"),
                ],
                "always": [_step("outer_always")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["inner", "outer_always"], None)

    def test_nested_without_rescue(self, inventory):
        """An error in a nested block without ``rescue`` is handled by the \
                outer block, after the nested block's ``always`` section."""
        script = [
            {
                "action": "block",
                "block": [
                    {
                        "action": "block",
                        "block": [_fail("inner")],
                        "always": [_step("inner_always")],
                    },
                    _step("b2"),
                ],
                "rescue": [_step("outer_{{ reconstructed_error }}")],
                "always": [_step("outer_always")],
            }
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["inner_always", "outer_inner", "outer_always"], None)

    def test_nested_with_rescue(self, inventory):
        """An error handled by a nested block's ``rescue`` section doesn't \
                reach the outer block."""
        script = [
            {
                "action": "block",
                "block": [
                    {
                        "action": "block",
                        "block": [_fail("inner")],
                        "rescue": [_step("inner_rescue")],
                    },
                    _step("b2"),
                ],
                "rescue": [_step("outer_rescue")],
            }
        ]
        #
        assert _run(inventory, script) == (["inner_rescue", "b2"], None)

    def test_condition(self, inventory):
        """A block whose condition is false runs none of its sections."""
        script = [
            {
                "action": "block",
                "when": "false",
                "block": [_step("b1")],
                "always": [_step("a1")],
            },
            _step("after"),
        ]
        #
        assert _run(inventory, script) == (["after"], None)

    def test_loop(self, inventory):
        """A block with a loop runs all its sections for each item."""
        script = [
            {
                "action": "block",
                "loop": ["x", "y"],
                "loop_var": "v",
                "block": [_step("b_{{ v }}"), _fail(), _step("never")],
                "rescue": [_step("r_{{ v }}")],
                "always": [_step("a_{{ v }}")],
            }
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["b_x", "r_x", "a_x", "b_y", "r_y", "a_y"], None)

    def test_vars(self, inventory):
        """A block's variables are available to all its sections, and go out \
                of scope after it."""
        script = [
            {
                "action": "block",
                "vars": {"x": "{{ 'local' }}"},
                "block": [_step("b_{{ x }}"), _fail()],
                "rescue": [_step("r_{{ x }}")],
                "always": [_step("a_{{ x }}")],
            },
            _step("after_{{ x | default('none') }}"),
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["b_local", "r_local", "a_local", "after_none"], None)

    @known_bug("block-locals-ignored")
    def test_locals(self, inventory):
        """A block's local variables are available to all its sections, and \
                go out of scope after it."""
        script = [
            {
                "action": "block",
                "locals": {"x": "local"},
                "block": [_step("b_{{ x }}"), _fail()],
                "rescue": [_step("r_{{ x }}")],
                "always": [_step("a_{{ x }}")],
            },
            _step("after_{{ x | default('none') }}"),
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["b_local", "r_local", "a_local", "after_none"], None)

    @known_bug("block-scope-leak")
    def test_scope_of_variables(self, inventory):
        """Variables that the instructions of a block define go out of scope \
                after it, and the previous values are restored."""
        script = [
            {"action": "set_var", "name": "x", "value": "outer"},
            {
                "action": "block",
                "block": [
                    {"action": "set_var", "name": "x", "value": "block"},
                    {"action": "set_var", "name": "y", "value": "block"},
                    _fail(),
                ],
                "rescue": [{"action": "set_var", "name": "z", "value": "rescue"}],
                "always": [{"action": "set_var", "name": "t", "value": "always"}],
            },
            _step("x_{{ x }}"),
            _step("y_{{ y | default('none') }}"),
            _step("z_{{ z | default('none') }}"),
            _step("t_{{ t | default('none') }}"),
        ]
        #
        result = _run(inventory, script)
        #
        assert result == (["x_outer", "y_none", "z_none", "t_none"], None)

    @known_bug("block-scope-leak")
    def test_scope_of_error(self, inventory):
        """The error's message goes out of scope after the block."""
        script = [
            {"action": "block", "block": [_fail()], "rescue": [_step("rescued")]},
            _step("after_{{ reconstructed_error | default('none') }}"),
        ]
        #
        assert _run(inventory, script) == (["rescued", "after_none"], None)
