"""Tests for the cache of compiled templates."""
import copy
import types
from unittest import mock

import jinja2
import pytest
from ansible.errors import AnsibleError
from ansible.utils.display import Display

from . import ANSIBLE_VERSION, make_templar, reconstructed, trusted

TEMPLATE = "{{ name | upper }}"
"""A template that depends on the variables."""

WARNING = (
    "reconstructed: cannot cache compiled templates with this version of "
    "ansible-core; scripts will run more slowly"
)
"""The warning displayed when the cache can't be enabled."""


@pytest.fixture
def compiled(monkeypatch):
    """The list of the sources that Jinja compiles."""
    sources = []
    original = jinja2.Environment.compile

    def compile(self, source, *args, **kwargs):
        sources.append(source)
        return original(self, source, *args, **kwargs)

    monkeypatch.setattr(jinja2.Environment, "compile", compile)
    return sources


@pytest.fixture
def templar():
    """A templar whose environment caches templates."""
    templar = make_templar()
    display = mock.MagicMock()
    reconstructed.enable_template_cache(templar, display)
    display.warning.assert_not_called()
    return templar


def render(templar, template, **variables):
    """Render a trusted template with some variables."""
    templar.available_variables = variables
    return templar.template(trusted(template))


def test_no_deprecation():
    """Enabling the cache on a real templar displays no deprecation."""
    with mock.patch.object(Display, "deprecated") as deprecated:
        reconstructed.enable_template_cache(make_templar(), mock.MagicMock())
    deprecated.assert_not_called()


@pytest.mark.skipif(
    ANSIBLE_VERSION >= (2, 19),
    reason="ansible-core 2.19+ uses the template engine's environment",
)
def test_environment_property():
    """When ``Templar.environment`` is a property, the environment behind \
            it is used, and the property is not read."""

    class FakeTemplar:
        @property
        def environment(self):
            raise AssertionError("the deprecated property was read")

    fake = FakeTemplar()
    fake._environment = jinja2.Environment()
    assert reconstructed.template_environment(fake) is fake._environment


def test_without_cache(compiled):
    """Without the cache, a template is compiled each time it is rendered."""
    templar = make_templar()
    assert render(templar, TEMPLATE, name="a") == "A"
    assert render(templar, TEMPLATE, name="b") == "B"
    assert compiled.count(TEMPLATE) == 2


def test_compiled_once(templar, compiled):
    """With the cache, a template is compiled once, and rendered with the \
            current variables."""
    assert render(templar, TEMPLATE, name="a") == "A"
    assert render(templar, TEMPLATE, name="b") == "B"
    assert compiled.count(TEMPLATE) == 1


def test_overlay(templar):
    """A template whose header changes the environment's settings is not \
            compiled by the environment that caches."""
    source = "<< name >>{{ '' }}"
    header = "#jinja2:variable_start_string:'<<', variable_end_string:'>>'\n"
    assert render(templar, source, name="a") == "<< name >>"
    assert render(templar, header + source, name="a") == "a{{ '' }}"


def test_other_environments(templar, compiled):
    """Only the environment the cache was enabled on uses it."""
    env = reconstructed.template_environment(templar)
    env.compile(TEMPLATE)
    env.compile(TEMPLATE)
    copy.copy(env).compile(TEMPLATE)
    env.overlay().compile(TEMPLATE)
    assert compiled.count(TEMPLATE) == 3


def test_templar_copy(templar, compiled):
    """A copy of the templar with a new environment doesn't use the cache."""
    other = templar.copy_with_new_env()
    for t in (templar, templar, other, other):
        assert render(t, TEMPLATE, name="a") == "A"
    assert compiled.count(TEMPLATE) == 3


def test_copied_environment(templar, compiled):
    """The cache can be enabled on an environment copied from one that \
            caches: it gets its own cache, and keeps its class."""
    env = reconstructed.template_environment(templar)
    env.compile(TEMPLATE)
    clone = copy.copy(env)
    other = types.SimpleNamespace(
        environment=clone, _engine=types.SimpleNamespace(environment=clone)
    )
    reconstructed.enable_template_cache(other, mock.MagicMock())
    assert type(clone) is type(env)
    clone.compile(TEMPLATE)
    clone.compile(TEMPLATE)
    assert compiled.count(TEMPLATE) == 2


def test_enable_twice(templar, compiled):
    """Enabling the cache again keeps the environment's class and cache."""
    env = reconstructed.template_environment(templar)
    env_class = type(env)
    env.compile(TEMPLATE)
    reconstructed.enable_template_cache(templar, mock.MagicMock())
    assert type(env) is env_class
    env.compile(TEMPLATE)
    assert compiled.count(TEMPLATE) == 1


@pytest.mark.skipif(
    ANSIBLE_VERSION >= (2, 19), reason="ansible-core 2.19+ ignores disable_lookups"
)
def test_disable_lookups(templar, monkeypatch):
    """Disabling lookups for one rendering of a template doesn't disable \
            them for the next ones."""
    monkeypatch.setenv("RECONSTRUCTED_TEST", "value")
    source = trusted("{{ lookup('env', 'RECONSTRUCTED_TEST') }}")
    templar.available_variables = {}
    with pytest.raises(AnsibleError):
        templar.template(source, disable_lookups=True)
    assert templar.template(source) == "value"


def test_backslashes(templar):
    """A template with a backslash renders as it does without the cache, \
            whether the templar escapes backslashes or not."""
    source = r'{{ "a\nb" }}'

    def renders(templar):
        templar.available_variables = {}
        return [
            templar.template(trusted(source), escape_backslashes=escape)
            for escape in (True, False, True)
        ]

    expected = renders(make_templar())
    assert expected[0] != expected[1]
    assert renders(templar) == expected


@pytest.mark.parametrize(
    "fake",
    (
        types.SimpleNamespace(),
        types.SimpleNamespace(
            environment="env", _engine=types.SimpleNamespace(environment="env")
        ),
    ),
    ids=("missing", "not-jinja"),
)
def test_no_environment(fake):
    """When the templar's environment can't be found or isn't a Jinja \
            environment, a warning is displayed."""
    display = mock.MagicMock()
    reconstructed.enable_template_cache(fake, display)
    display.warning.assert_called_once_with(WARNING)


def test_class_change_fails(monkeypatch):
    """When the environment's class can't be changed, a warning is \
            displayed and the environment is left as it was."""
    templar = make_templar()
    env = reconstructed.template_environment(templar)
    env_class = type(env)
    display = mock.MagicMock()
    monkeypatch.setattr(reconstructed, "caching_environment_class", lambda _: int)
    reconstructed.enable_template_cache(templar, display)
    display.warning.assert_called_once_with(WARNING)
    assert type(env) is env_class
    assert reconstructed.TEMPLATE_CACHE_ATTR not in env.__dict__
