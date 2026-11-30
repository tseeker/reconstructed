"""Tests for the ``reconstructed`` plugin."""
import os
import sys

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
