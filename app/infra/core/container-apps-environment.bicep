// Container Apps Environment
param name string
param location string = resourceGroup().location
param tags object = {}
param logAnalyticsWorkspaceId string
param infrastructureSubnetId string
param workloadSubnetId string
@description('Use an internal-only environment (private load balancer, no public IP). Required by subscriptions that forbid public IP addresses.')
param internal bool = false

resource containerAppsEnvironment 'Microsoft.App/managedEnvironments@2023-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    // Route platform logs via Azure Monitor Diagnostic Settings instead of the
    // legacy 'log-analytics' destination, which uses the retiring HTTP Data
    // Collector API and workspace shared keys.
    appLogsConfiguration: {
      destination: 'azure-monitor'
    }
    vnetConfiguration: {
      infrastructureSubnetId: infrastructureSubnetId
      internal: internal
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
    zoneRedundant: false
  }
}

resource diagnosticSettings 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: containerAppsEnvironment
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [
      {
        category: 'ContainerAppConsoleLogs'
        enabled: true
      }
      {
        category: 'ContainerAppSystemLogs'
        enabled: true
      }
    ]
  }
}

output id string = containerAppsEnvironment.id
output name string = containerAppsEnvironment.name
output defaultDomain string = containerAppsEnvironment.properties.defaultDomain
