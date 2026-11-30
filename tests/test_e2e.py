"""End-to-end tests: ``ansible-inventory`` loads the plugin from the collection \
and runs it on inventory sources."""
import json
import os
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
"""The root of the repository, which is also the root of the collection."""

SNAPSHOT = os.path.join(os.path.dirname(__file__), "data", "example-list.json")
"""The expected output of ``ansible-inventory --list`` for the example."""


@pytest.fixture
def run_inventory(tmp_path):
    """A function that runs ``ansible-inventory`` with the collection \
            installed, in an isolated environment, and returns its result."""
    collections = tmp_path / "collections"
    namespace = collections / "ansible_collections" / "tseeker"
    namespace.mkdir(parents=True)
    (namespace / "reconstructed").symlink_to(REPO_ROOT, target_is_directory=True)
    config = tmp_path / "ansible.cfg"
    config.write_text("")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANSIBLE_", "RECONSTRUCTED_"))
    }
    env.update(
        {
            "ANSIBLE_CONFIG": str(config),
            "ANSIBLE_HOME": str(tmp_path / "home"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
            "ANSIBLE_REMOTE_TEMP": str(tmp_path / "tmp"),
            "ANSIBLE_COLLECTIONS_PATH": str(collections),
            "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false",
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_VERBOSE_TO_STDERR": "true",
            "LC_ALL": "C.UTF-8",
        }
    )

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "ansible.cli.inventory", "--list"] + list(args),
            env=env,
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            check=True,
        )

    return run


def _load(output):
    """Load the output of ``ansible-inventory --list``, without the \
            differences between versions of ansible-core.

    ansible-core 2.19+ names its output profile, and marks the strings computed
    by templates as unsafe; before 2.19, templates that render a number return
    a string.
    """
    data = json.loads(output)
    data["_meta"].pop("profile", None)
    return _normalise(data)


def _normalise(data):
    """Unwrap unsafe strings and turn numbers into strings."""
    if isinstance(data, dict):
        if set(data) == {"__ansible_unsafe"}:
            return _normalise(data["__ansible_unsafe"])
        return {k: _normalise(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_normalise(v) for v in data]
    if isinstance(data, int) and not isinstance(data, bool):
        return str(data)
    return data


def _text(stream):
    """Join the lines of an output, which ansible-core may wrap."""
    return " ".join(stream.split())


# ------------------------------------------------------------------------------


def test_example(run_inventory):
    """The example inventory gives the expected result; the evil host is \
            reported in a warning."""
    result = run_inventory("-i", os.path.join(REPO_ROOT, "example", "inventory"))
    #
    with open(SNAPSHOT) as f:
        expected = json.load(f)
    assert _load(result.stdout) == expected
    assert "reconstructed - error on host evil-vm" in _text(
        result.stderr
    ) and "evil-vm is obviously evil, skipping." in _text(result.stderr)


def test_script(run_inventory, tmp_path):
    """With the collection's name in the source, the script's templates are \
            rendered, a failing host is skipped with a warning, hosts are \
            renamed, and the summary is displayed with ``-vv``."""
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    (inventory / "00-hosts.yml").write_text(
        yaml.safe_dump({"all": {"hosts": {"h1": {"n": 1}, "h2": {"n": 2}}}})
    )
    script = {
        "plugin": "tseeker.reconstructed.reconstructed",
        "instructions": [
            {"action": "create_group", "group": "g{{ n }}", "add_host": True},
            {"action": "fail", "msg": "{{ n }} is too big", "when": "n > 1"},
            {"action": "set_fact", "name": "f", "value": "{{ n * 10 }}"},
            {"action": "rename_host", "name": "{{ inventory_hostname }}x"},
        ],
    }
    (inventory / "01-script.yml").write_text(yaml.safe_dump(script))
    #
    result = run_inventory("-vv", "-i", str(inventory))
    #
    data = _load(result.stdout)
    assert sorted(data["_meta"]["hostvars"]) == ["h1x", "h2"]
    assert data["_meta"]["hostvars"]["h1x"] == {"n": "1", "f": "10"}
    assert data["g1"] == {"hosts": ["h1x"]}
    assert data["g2"] == {"hosts": ["h2"]}
    stderr = _text(result.stderr)
    assert "reconstructed - error on host h2" in stderr
    assert "2 is too big" in stderr
    assert (
        "reconstructed: 01-script.yml: 2 hosts, 2 groups created, 1 renamed, "
        "1 skipped" in stderr
    )
