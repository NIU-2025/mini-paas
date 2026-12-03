param(
    [Parameter(Mandatory=$true)][string]$Registry,
    [Parameter(Mandatory=$true)][string]$Project,
    [string]$Tag = 'v0.1.0'
)
$ErrorActionPreference = 'Stop'
docker push "$Registry/$Project/mini-paas-frontend:$Tag"
if ($LASTEXITCODE -ne 0) { throw 'Frontend push failed' }
docker push "$Registry/$Project/mini-paas-backend:$Tag"
if ($LASTEXITCODE -ne 0) { throw 'Backend push failed' }
