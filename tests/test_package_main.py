"""Tests for the package-level command entry point."""

import runpy
from unittest.mock import Mock

from code_mode_gateway.transport import gateway


def test_package_main_dispatches_only_when_run_as_a_script(monkeypatch):
    """Call the gateway command only for the true ``__main__`` branch."""
    command = Mock()
    monkeypatch.setattr(gateway, "main", command)

    runpy.run_module("code_mode_gateway.__main__", run_name="code_mode_gateway.test_main")
    command.assert_not_called()

    runpy.run_module("code_mode_gateway.__main__", run_name="__main__")
    command.assert_called_once_with()
