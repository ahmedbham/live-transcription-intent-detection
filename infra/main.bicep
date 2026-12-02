targetScope = 'subscription'

@description('Existing resource group containing the Foundry and Search services.')
param resourceGroupName string

@description('Region for the new storage account.')
param location string

@description('Globally unique storage account name dedicated to the demo.')
param storageAccountName string

@description('Name of the private Blob container for demo assets.')
param storageContainerName string = 'synthetic-demo'

@description('Existing Foundry resource name.')
param foundryAccountName string

@description('Existing Azure AI Search service name.')
param searchServiceName string

@description('Name of the embedding model deployment to create or update.')
param embeddingDeploymentName string = 'ltid-embedding-small'

resource demoGroup 'Microsoft.Resources/resourceGroups@2024-03-01' existing = {
  name: resourceGroupName
}

module demo 'resources.bicep' = {
  name: 'live-transcription-demo'
  scope: demoGroup
  params: {
    location: location
    storageAccountName: storageAccountName
    storageContainerName: storageContainerName
    foundryAccountName: foundryAccountName
    searchServiceName: searchServiceName
    embeddingDeploymentName: embeddingDeploymentName
  }
}

output FOUNDRY_ENDPOINT string = demo.outputs.foundryEndpoint
output SEARCH_ENDPOINT string = demo.outputs.searchEndpoint
output STORAGE_ENDPOINT string = demo.outputs.storageEndpoint
output EMBEDDING_DEPLOYMENT string = embeddingDeploymentName
output STORAGE_CONTAINER string = storageContainerName
