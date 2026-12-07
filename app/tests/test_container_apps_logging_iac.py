"""Container Apps platform logging must use Azure Monitor, not the retiring HTTP Data Collector API.

The legacy Container Apps logging destination (``destination: 'log-analytics'``
with ``customerId`` + ``primarySharedKey``) uses the retiring Azure Monitor
HTTP Data Collector API and writes to ``ContainerAppConsoleLogs_CL`` and
``ContainerAppSystemLogs_CL``.

These checks lock the IaC and application source to the supported Azure Monitor
Diagnostic Settings path:
- ``Microsoft.App/managedEnvironments`` uses ``destination: 'azure-monitor'``
  with no ``logAnalyticsConfiguration`` or workspace shared key.
- A ``Microsoft.Insights/diagnosticSettings`` resource scoped to the managed
  environment routes ``ContainerAppConsoleLogs`` and
  ``ContainerAppSystemLogs`` to the Log Analytics workspace.
- No Python application code calls ``ods.opinsights.azure.com`` directly.

Run:
    python -m pytest app/tests/test_container_apps_logging_iac.py --noconftest -v
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
INFRA = APP / "infra"


def _cae_module() -> dict:
    main = json.loads((INFRA / "main.json").read_text())
    for resource in main.get("resources", []):
        if (
            resource.get("type") == "Microsoft.Resources/deployments"
            and resource.get("name") == "container-apps-environment"
        ):
            return resource["properties"]["template"]
    pytest.fail("no 'container-apps-environment' module in app/infra/main.json")


def _managed_environment(module: dict) -> dict:
    envs = [
        r
        for r in module.get("resources", [])
        if r.get("type") == "Microsoft.App/managedEnvironments"
    ]
    assert len(envs) == 1, f"expected 1 managedEnvironment, found {len(envs)}"
    return envs[0]


def test_managed_environment_uses_azure_monitor_destination() -> None:
    env = _managed_environment(_cae_module())
    app_logs = env.get("properties", {}).get("appLogsConfiguration", {})
    assert app_logs.get("destination") == "azure-monitor", (
        "Container Apps environment must use destination 'azure-monitor' "
        "rather than the legacy 'log-analytics' destination (retiring HTTP "
        "Data Collector API)."
    )
    assert "logAnalyticsConfiguration" not in app_logs, (
        "logAnalyticsConfiguration (customerId + sharedKey) must be removed "
        "when using the azure-monitor logging destination."
    )


def test_container_apps_env_module_has_no_workspace_shared_key() -> None:
    raw = json.dumps(_cae_module())
    assert "primarySharedKey" not in raw
    assert "listKeys(" not in raw


def test_diagnostic_setting_routes_console_and_system_logs_to_workspace() -> None:
    module = _cae_module()
    diag_settings = [
        r
        for r in module.get("resources", [])
        if r.get("type") == "Microsoft.Insights/diagnosticSettings"
    ]
    assert len(diag_settings) == 1, (
        "expected a Microsoft.Insights/diagnosticSettings resource in "
        "container-apps-environment.bicep so logs still reach Log Analytics"
    )
    diag = diag_settings[0]
    assert "Microsoft.App/managedEnvironments" in diag.get("scope", "")
    props = diag.get("properties", {})
    assert props.get("workspaceId") == "[parameters('logAnalyticsWorkspaceId')]"

    enabled_categories = {
        entry.get("category")
        for entry in props.get("logs", [])
        if entry.get("enabled") is True
    }
    assert {"ContainerAppConsoleLogs", "ContainerAppSystemLogs"}.issubset(
        enabled_categories
    ), f"expected console and system log categories, got {enabled_categories}"


def test_no_direct_http_data_collector_api_calls_in_app_code() -> None:
    offenders: list[str] = []
    for root in (APP / "backend", APP / "frontend"):
        for py_file in root.rglob("*.py"):
            text = py_file.read_text(errors="ignore")
            if "ods.opinsights.azure.com" in text:
                offenders.append(str(py_file.relative_to(APP)))
    assert not offenders, (
        f"direct HTTP Data Collector API URL found in app code: {offenders}"
    )
