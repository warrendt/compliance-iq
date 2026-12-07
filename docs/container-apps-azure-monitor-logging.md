# Migrating Container Apps Logging off the HTTP Data Collector API

## Summary & Root Cause

The Azure Monitor HTTP Data Collector API (`*.ods.opinsights.azure.com/api/logs`)
is retiring (support ended 14 September 2026). An audit of the ComplianceIQ
codebase and the Log Analytics workspace confirmed:

1. **No direct HTTP Data Collector API calls exist in application code.**
   - `app/backend` exports traces, metrics, and `app.*` logs to Application
     Insights via the Microsoft OpenTelemetry Distro
     (`app/backend/app/monitoring/app_insights.py`).
   - `app/backend` writes audit trails to Cosmos DB
     (`app/backend/app/services/audit_service.py`).
   - `app/backend`, `app/frontend`, `website`, and `app/runner` write console
     logs to `stdout`/`stderr`.
2. **The sole writer using the retiring API is the Azure Container Apps
   Environment.**
   - `app/infra/core/container-apps-environment.bicep` configured
     `appLogsConfiguration.destination = 'log-analytics'` with
     `customerId` and `listKeys(...).primarySharedKey`.
   - Per [Microsoft Learn — Change Azure Container Apps logging from Log
     Analytics to Azure Monitor](https://learn.microsoft.com/en-us/azure/container-apps/migrate-logs-azure-monitor),
     the legacy `log-analytics` destination uses the HTTP Data Collector API
     under the hood and writes to `ContainerAppConsoleLogs_CL` and
     `ContainerAppSystemLogs_CL` (the only two `_CL` tables present in the
     workspace).

## Why Azure Monitor Diagnostic Settings (Not DCE/DCR)

Microsoft's Logs Ingestion API (Data Collection Endpoint + Data Collection Rule
+ custom `_CL` table + `Monitoring Metrics Publisher` RBAC) is for applications
that **directly** POST custom payloads to `*.ods.opinsights.azure.com/api/logs`.

For Azure Container Apps platform logging (`stdout`/`stderr` console logs and
platform system logs), Microsoft's supported migration is to switch the
Container Apps Environment's `appLogsConfiguration.destination` to
`'azure-monitor'` and attach a `Microsoft.Insights/diagnosticSettings` resource
routing `ContainerAppConsoleLogs` and `ContainerAppSystemLogs` to the existing
Log Analytics workspace:

- Eliminates the retiring HTTP Data Collector API path completely.
- Removes `listKeys(logAnalyticsWorkspaceId, ...).primarySharedKey` from the
  IaC (no workspace shared key required).
- Requires **no** application code changes, no DCE/DCR, and no custom
  `Monitoring Metrics Publisher` role assignment.

```mermaid
flowchart LR
  subgraph Before["Before (Retiring HTTP Data Collector API)"]
    CA1[Container Apps stdout/stderr + System] --> CAE1[Container Apps Env<br/>destination: log-analytics<br/>workspace primarySharedKey]
    CAE1 -->|HTTP Data Collector API| CL1[Log Analytics<br/>ContainerAppConsoleLogs_CL<br/>ContainerAppSystemLogs_CL]
  end

  subgraph After["After (Azure Monitor Diagnostic Settings)"]
    CA2[Container Apps stdout/stderr + System] --> CAE2[Container Apps Env<br/>destination: azure-monitor<br/>no shared key]
    CAE2 --> DS[Diagnostic Setting<br/>to-log-analytics]
    DS --> NAT[Log Analytics<br/>ContainerAppConsoleLogs<br/>ContainerAppSystemLogs]
  end
```

## IaC & Verification Changes

- `app/infra/core/container-apps-environment.bicep`:
  - Changed `appLogsConfiguration` to `{ destination: 'azure-monitor' }`.
  - Removed `logAnalyticsConfiguration` (`customerId` and `primarySharedKey`).
  - Added `Microsoft.Insights/diagnosticSettings@2021-05-01-preview`
    (`to-log-analytics`) scoped to `containerAppsEnvironment`, sending
    `ContainerAppConsoleLogs` and `ContainerAppSystemLogs` to
    `logAnalyticsWorkspaceId`.
- `app/infra/main.json`: recompiled from `app/infra/main.bicep`.
- `app/tests/test_container_apps_logging_iac.py`: regression lock verifying
  both the compiled ARM template and absence of direct HTTP Data Collector API
  calls in application code; wired into `.github/workflows/ci.yml`.
- `website/README.md`: updated table reference from
  `ContainerAppConsoleLogs_CL` to `ContainerAppConsoleLogs`.

## Table & Column Schema Changes

Historical logs remain queryable in the legacy `_CL` tables for the workspace
retention period (90 days). New logs after cutover land in the standard
resource-specific tables without typed `_s` / `_g` suffixes:

| Legacy `_CL` table | Resource-specific table |
| --- | --- |
| `ContainerAppConsoleLogs_CL` | `ContainerAppConsoleLogs` |
| `ContainerAppSystemLogs_CL` | `ContainerAppSystemLogs` |

Common column renames:

| Legacy column | New column |
| --- | --- |
| `ContainerAppName_s` | `ContainerAppName` |
| `RevisionName_s` | `RevisionName` |
| `ContainerName_s` | `ContainerName` |
| `ContainerGroupName_s` | `ContainerGroupName` |
| `Stream_s` | `Stream` |
| `Log_s` | `Log` |
| `Reason_s` (system logs) | `Reason` |

No alerts in `app/infra/core/alerts.bicep` query `_CL` tables (alerts are
metric alerts on Application Insights and currently disabled).

## Live Cutover Steps (Requires Approval)

Because `Deploy to Azure` only deploys container images on merge (infra changes
are intentionally gated), applying this to a live environment requires an
explicit operator action:

1. **Ensure `Microsoft.Insights` is registered** in the target subscription:
   ```bash
   az provider register --namespace Microsoft.Insights --wait
   ```
2. **Switch the Container Apps Environment and immediately attach the
   diagnostic setting** (either via `azd provision` after reviewing `what-if`,
   or directly with Azure CLI):
   ```bash
   ENV_ID=$(az containerapp env show \
     --name <ENVIRONMENT_NAME> \
     --resource-group <RESOURCE_GROUP_NAME> \
     --query id --output tsv)

   WS_ID=$(az monitor log-analytics workspace show \
     --resource-group <RESOURCE_GROUP_NAME> \
     --workspace-name <WORKSPACE_NAME> \
     --query id --output tsv)

   az containerapp env update \
     --name <ENVIRONMENT_NAME> \
     --resource-group <RESOURCE_GROUP_NAME> \
     --logs-destination azure-monitor

   az monitor diagnostic-settings create \
     --name to-log-analytics \
     --resource "$ENV_ID" \
     --logs '[{"category":"ContainerAppConsoleLogs","enabled":true},{"category":"ContainerAppSystemLogs","enabled":true}]' \
     --workspace "$WS_ID"
   ```
3. **Validate routing** (diagnostic settings can take up to 90 minutes to
   activate; console logs generated right after cutover are buffered and
   backfilled):
   ```kusto
   ContainerAppConsoleLogs
   | where TimeGenerated > ago(2h)
   | project TimeGenerated, ContainerAppName, RevisionName, ContainerName, Stream, Log
   | order by TimeGenerated desc
   | take 20
   ```
