param(
    [Parameter(Mandatory=$true)][string]$ProjectId,
    [Parameter(Mandatory=$true)][string]$BucketName,
    [Parameter(Mandatory=$true)][string]$ApiKey,
    [Parameter(Mandatory=$true)][string]$AdminToken,
    [string]$GeminiApiKey = "",
    [string]$ServiceName = "si-qwen-cloud",
    [string]$Region = "us-central1"
)

$ErrorActionPreference = "Continue"
$gcloud = if (Get-Command gcloud.cmd -ErrorAction SilentlyContinue) { "gcloud.cmd" } else { "gcloud" }
$image = "$Region-docker.pkg.dev/$ProjectId/si-repo/$ServiceName`:latest"

Write-Host ">>> [1/3] Ensuring Artifact Registry repo exists ..." -ForegroundColor Cyan
& $gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com --project="$ProjectId"
if ($LASTEXITCODE -ne 0) { throw "gcloud services enable failed with exit code $LASTEXITCODE" }
& $gcloud artifacts repositories create si-repo --repository-format=docker --location="$Region" --project="$ProjectId" 2>$null

Write-Host ">>> [2/3] Building lean gateway image ($image) ..." -ForegroundColor Cyan
& $gcloud builds submit "$PSScriptRoot" --tag="$image" --project="$ProjectId"
if ($LASTEXITCODE -ne 0) { throw "gcloud builds submit failed with exit code $LASTEXITCODE" }

Write-Host ">>> [3/3] Deploying Phase A: Cloud Run NVIDIA L4 GPU (min=0, max=1, GCS FUSE /models) ..." -ForegroundColor Cyan
$envVars = "SI_API_KEY=$ApiKey,SI_ADMIN_TOKEN=$AdminToken,SI_VISION_ROUTE=auto,SI_KEEP_ALIVE=5m,SI_DAILY_CAP=300"
if ($GeminiApiKey) { $envVars += ",GEMINI_API_KEY=$GeminiApiKey" }

& $gcloud run deploy "$ServiceName" `
    --project="$ProjectId" `
    --region="$Region" `
    --image="$image" `
    --execution-environment=gen2 `
    --gpu=1 `
    --gpu-type=nvidia-l4 `
    --no-gpu-zonal-redundancy `
    --cpu=4 `
    --memory=16Gi `
    --min-instances=0 `
    --max-instances=1 `
    --concurrency=4 `
    --timeout=300 `
    --allow-unauthenticated `
    --add-volume="name=si-models,type=cloud-storage,bucket=$BucketName" `
    --add-volume-mount="volume=si-models,mount-path=/models" `
    --set-env-vars="$envVars"
if ($LASTEXITCODE -ne 0) { throw "gcloud run deploy failed with exit code $LASTEXITCODE" }

Write-Host ">>> Deployed! Open <SERVICE_URL>/control with your SI_ADMIN_TOKEN to manage." -ForegroundColor Green
