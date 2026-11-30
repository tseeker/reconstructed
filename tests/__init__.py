"""Tests for the ``reconstructed`` plugin."""
import os
import re
import sys
from unittest import mock

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.release import __version__ as _ansible_version
from ansible.template import Templar

sys.path.insert(
    0,
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "plugins/inventory")),
)

import reconstructed

try:
    from ansible.template import trust_as_template
except ImportError:

    def trust_as_template(value):
        """ansible-core < 2.19 has no template trust: return the value as-is."""
        return value


ANSIBLE_VERSION = tuple(int(n) for n in re.findall(r"\d+", _ansible_version)[:2])
"""The major and minor versions of ansible-core, as a tuple of integers."""


def trusted(data):
    """Mark every string in a script as trusted, as the inventory loader does."""
    if isinstance(data, str):
        return trust_as_template(data)
    if isinstance(data, list):
        return [trusted(v) for v in data]
    if isinstance(data, dict):
        return {k: trusted(v) for k, v in data.items()}
    return data


def make_templar():
    """Create a real templar, with no variables."""
    return Templar(loader=DataLoader())


def parse_script(inventory, script):
    """Parse a script, after marking its strings as trusted.

    Args:
        inventory: the inventory the instructions act upon
        script: the list of instruction records

    Returns:
        the list of parsed instructions
    """
    templar = make_templar()
    display = mock.MagicMock()
    return [
        reconstructed.parse_instruction(inventory, templar, display, record)
        for record in trusted(script)
    ]


def run_instructions(instructions, host, host_vars=None, trace=reconstructed.NO_TRACE):
    """Run parsed instructions for a host, as ``InventoryModule.exec_for_host`` \
            does: execution stops after the first instruction that returns \
            ``False``.

    Args:
        instructions: the list of parsed instructions
        host: the name of the host, which must already be in the inventory
        host_vars: the host's variables, empty if ``None``
        trace: the tracer for the host

    Returns:
        the execution context
    """
    context = reconstructed.Context({} if host_vars is None else host_vars, trace)
    for instruction in instructions:
        if not instruction.run_for(host, context):
            break
    return context


def run_script(inventory, script, host, host_vars=None, trace=reconstructed.NO_TRACE):
    """Parse a script, then run it for a host.

    Args:
        inventory: the inventory, which must already contain the host
        script: the list of instruction records
        host: the name of the host
        host_vars: the host's variables, empty if ``None``
        trace: the tracer for the host

    Returns:
        the execution context
    """
    return run_instructions(parse_script(inventory, script), host, host_vars, trace)


ISSUES_URL = "https://git.nocternity.net/projects/reconstructed/issues/"
"""Base URL of the repository's issues."""

KNOWN_BUGS = {
    "null-value-assert": 8,
    "when-non-boolean": 9,
    "host-group-name-clash": 10,
    "group-self-child": 11,
    "block-locals-ignored": 12,
    "block-scope-leak": 13,
    "always-stop-ignored": 14,
    "create-group-add-host-unchecked": 15,
    "malformed-instruction-errors": 16,
    "rename-non-string": 17,
    "rename-chain": 18,
    "rename-duplicate-target": 19,
    "rename-case-only": 20,
    "rename-custom-address": 21,
    "skipped-host-rollback": 22,
    "group-names-stale": 23,
    "empty-group-name": 24,
    "rename-range-syntax": 25,
    "run-once-false-condition": 26,
    "deprecated-core-imports": 27,
    "rename-implicit-localhost": 28,
    "doc-rename-host-name-field": 29,
    "doc-strictness": 30,
    "doc-fail-message-field": 31,
}
"""Number of the issue that reports each known bug, by slug."""


def known_bug(slug):
    """Mark a test that fails because of a known bug in the plugin.

    The test asserts the correct behaviour, and is skipped until the bug is
    fixed. If the ``RECONSTRUCTED_RUN_KNOWN_BUGS`` environment variable is set
    to a non-empty value, the test runs as a strict expected failure instead,
    which checks that it still catches the bug; add ``--runxfail`` to see the
    failures themselves.

    Args:
        slug: the bug's identifier, a key of ``KNOWN_BUGS``
    """
    issue = KNOWN_BUGS[slug]
    reason = "known bug %s, #%d: %s%d" % (slug, issue, ISSUES_URL, issue)
    if os.environ.get("RECONSTRUCTED_RUN_KNOWN_BUGS"):
        return pytest.mark.xfail(strict=True, reason=reason)
    return pytest.mark.skip(reason=reason)
