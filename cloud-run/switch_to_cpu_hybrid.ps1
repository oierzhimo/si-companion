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

Write-Host ">>> Switching $ServiceName to Phase B: Pure CPU (8 vCPU / 8Gi) + Gemini Vision Hybrid ..." -ForegroundColor Yellow
Write-Host ">>> (Run this ~2 days before your GCP Free Credit expires on 2027-02-17!)" -ForegroundColor Yellow

$envVars = "SI_API_KEY=$ApiKey,SI_ADMIN_TOKEN=$AdminToken,SI_VISION_ROUTE=gemini,SI_KEEP_ALIVE=5m,SI_DAILY_CAP=300"
if ($GeminiApiKey) { $envVars += ",GEMINI_API_KEY=$GeminiApiKey" }

& $gcloud run deploy "$ServiceName" `
    --project="$ProjectId" `
    --region="$Region" `
    --image="$image" `
    --execution-environment=gen2 `
    --clear-gpu `
    --cpu=8 `
    --memory=8Gi `
    --min-instances=0 `
    --max-instances=1 `
    --concurrency=4 `
    --timeout=300 `
    --allow-unauthenticated `
    --add-volume="name=si-models,type=cloud-storage,bucket=$BucketName" `
    --add-volume-mount="volume=si-models,mount-path=/models" `
    --set-env-vars="$envVars"
if ($LASTEXITCODE -ne 0) { throw "gcloud run deploy failed with exit code $LASTEXITCODE" }

Write-Host ">>> Switched to Pure CPU + Gemini Vision hybrid! Monthly cost now ~$0-$3 (covered by AI Pro $10/mo)." -ForegroundColor Green
