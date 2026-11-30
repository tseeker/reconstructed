"""Unit tests for the warning displayed when a host is skipped."""
from unittest import mock
from ansible.errors import AnsibleRuntimeError

from . import reconstructed


def _plugin(display_methods):
    """Create a plugin whose display only has the specified methods."""
    plugin = reconstructed.InventoryModule()
    plugin.display = mock.MagicMock(spec=display_methods)
    return plugin


def test_error_as_warning():
    """The error is passed as is when the display can show its causes."""
    plugin = _plugin(["warning", "error_as_warning"])
    error = AnsibleRuntimeError("message")
    #
    plugin.warn_host_error("host", error)
    #
    plugin.display.error_as_warning.assert_called_once_with(
        "reconstructed - error on host host", error
    )
    plugin.display.warning.assert_not_called()


def test_warning():
    """The error's message is appended to the warning when the display cannot \
            show the error itself."""
    plugin = _plugin(["warning"])
    #
    plugin.warn_host_error("host", AnsibleRuntimeError("message"))
    #
    plugin.display.warning.assert_called_once_with(
        "reconstructed - error on host host: message"
    )
