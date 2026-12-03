param(
    [Parameter(Mandatory=$true)][string]$Registry,
    [Parameter(Mandatory=$true)][string]$Project,
    [string]$Tag = 'v0.1.0'
)
$ErrorActionPreference = 'Stop'
docker build -t "$Registry/$Project/mini-paas-frontend:$Tag" "$PSScriptRoot/../frontend"
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
docker build -t "$Registry/$Project/mini-paas-backend:$Tag" "$PSScriptRoot/../backend"
if ($LASTEXITCODE -ne 0) { throw 'Backend build failed' }
