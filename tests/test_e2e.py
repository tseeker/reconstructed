"""End-to-end tests: ``ansible-inventory`` loads the plugin from the collection \
and runs it on inventory sources."""
import json
import os
import subprocess
import sys

import pytest
import yaml

from . import ANSIBLE_VERSION, known_bug

REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
"""The root of the repository, which is also the root of the collection."""

SNAPSHOT = os.path.join(os.path.dirname(__file__), "data", "example-list.json")
"""The expected output of ``ansible-inventory --list`` for the example."""


@pytest.fixture(scope="module")
def run_inventory(tmp_path_factory):
    """A function that runs ``ansible-inventory`` with the collection \
            installed, in an isolated environment, and returns its result."""
    root = tmp_path_factory.mktemp("e2e")
    collections = root / "collections"
    namespace = collections / "ansible_collections" / "tseeker"
    namespace.mkdir(parents=True)
    (namespace / "reconstructed").symlink_to(REPO_ROOT, target_is_directory=True)
    config = root / "ansible.cfg"
    config.write_text("")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANSIBLE_", "RECONSTRUCTED_"))
    }
    env.update(
        {
            "ANSIBLE_CONFIG": str(config),
            "ANSIBLE_HOME": str(root / "home"),
            "ANSIBLE_LOCAL_TEMP": str(root / "tmp"),
            "ANSIBLE_REMOTE_TEMP": str(root / "tmp"),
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
            cwd=str(root),
            capture_output=True,
            text=True,
            check=True,
        )

    return run


@pytest.fixture(scope="module")
def example_run(run_inventory):
    """The result of ``ansible-inventory`` on the example inventory."""
    return run_inventory("-i", os.path.join(REPO_ROOT, "example", "inventory"))


@pytest.fixture(scope="module")
def script_run(run_inventory, tmp_path_factory):
    """The result of ``ansible-inventory -vv`` on a source that names the \
            plugin with the collection's name, and fails for one of its two \
            hosts."""
    inventory = tmp_path_factory.mktemp("inventory")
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
    return run_inventory("-vv", "-i", str(inventory))


def _load(data):
    """Remove the differences between versions of ansible-core from the \
            output of ``ansible-inventory --list``, or from what is expected.

    ansible-core 2.19+ names its output profile, and its ``inventory_legacy``
    profile marks the strings that templates compute as unsafe; before 2.19,
    the lists of hosts and child groups are in a different order, and
    templates that render a number return a string, so numbers are compared
    as strings.

    Args:
        data: the JSON output, or the expected data
    """
    if isinstance(data, str):
        data = json.loads(data)
    data["_meta"].pop("profile", None)
    return _normalise(data)


def _normalise(data, key=None):
    """Unwrap unsafe strings, sort lists of hosts and groups, and turn numbers \
            into strings before ansible-core 2.19."""
    if isinstance(data, dict):
        if set(data) == {"__ansible_unsafe"}:
            return _normalise(data["__ansible_unsafe"])
        return {k: _normalise(v, k) for k, v in data.items()}
    if isinstance(data, list):
        values = [_normalise(v) for v in data]
        if key in ("hosts", "children"):
            values.sort()
        return values
    if (
        ANSIBLE_VERSION < (2, 19)
        and isinstance(data, int)
        and not isinstance(data, bool)
    ):
        return str(data)
    return data


def _text(stream):
    """Join the lines of an output, which ansible-core may wrap."""
    return " ".join(stream.split())


# ------------------------------------------------------------------------------


def test_example(example_run):
    """The example inventory gives the expected result; the evil host is \
            reported in a warning."""
    with open(SNAPSHOT) as f:
        expected = json.load(f)
    #
    assert _load(example_run.stdout) == _load(expected)
    stderr = _text(example_run.stderr)
    assert "reconstructed - error on host evil-vm" in stderr
    assert "evil-vm is obviously evil, skipping." in stderr


def test_script(script_run):
    """With the collection's name in the source, the script's templates are \
            rendered, a failing host is skipped with a warning, hosts are \
            renamed, and the summary is displayed with ``-vv``."""
    data = _load(script_run.stdout)
    #
    assert sorted(data["_meta"]["hostvars"]) == ["h1x", "h2"]
    assert data["_meta"]["hostvars"]["h1x"] == _normalise({"n": 1, "f": 10})
    assert data["g1"] == {"hosts": ["h1x"]}
    assert data["g2"] == {"hosts": ["h2"]}
    stderr = _text(script_run.stderr)
    assert "reconstructed - error on host h2" in stderr
    assert "2 is too big" in stderr
    assert (
        "reconstructed: 01-script.yml: 2 hosts, 2 groups created, 1 renamed, "
        "1 skipped" in stderr
    )


@known_bug("deprecated-core-imports")
@pytest.mark.parametrize("run", ["example_run", "script_run"])
def test_no_deprecation(request, run):
    """Loading the plugin causes no deprecation warning.

    The deprecations only exist from ansible-core 2.22 on: the test is skipped
    on older versions, where it would pass whether the bug is fixed or not.
    """
    if ANSIBLE_VERSION < (2, 22):
        pytest.skip("ansible-core < 2.22 deprecates none of the plugin's imports")
    result = request.getfixturevalue(run)
    #
    assert "DEPRECATION" not in result.stderr
