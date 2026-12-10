param(
    [Parameter(Mandatory=$true)][string]$ProjectId,
    [Parameter(Mandatory=$true)][string]$BucketName,
    [string]$Region = "us-central1",
    [switch]$IncludeVision
)

$ErrorActionPreference = "Stop"
$langDir = "F:\si_accompany\qwen_lora_outputs\ollama_lang_v8"
$vlDir   = "F:\si_accompany\qwen_lora_outputs\ollama_vision_v6"

Write-Host ">>> Creating/verifying GCS bucket gs://$BucketName in $Region ..." -ForegroundColor Cyan
gcloud storage buckets create "gs://$BucketName" --project="$ProjectId" --location="$Region" --uniform-bucket-level-access 2>$null

Write-Host ">>> Uploading si-lang-v8 (1.80 GB) + Modelfile.lang ..." -ForegroundColor Cyan
gcloud storage cp "$langDir\si-lang-Q4_K_M.gguf" "gs://$BucketName/si-lang-Q4_K_M.gguf"
gcloud storage cp "$langDir\Modelfile"           "gs://$BucketName/Modelfile.lang"

if ($IncludeVision) {
    Write-Host ">>> Uploading si-vl-v6 (3.04 GB) + Modelfile.vision ..." -ForegroundColor Cyan
    gcloud storage cp "$vlDir\si-vl-Q4_K_M.gguf"     "gs://$BucketName/si-vl-Q4_K_M.gguf"
    gcloud storage cp "$vlDir\si-vl-mmproj-f16.gguf" "gs://$BucketName/si-vl-mmproj-f16.gguf"
    gcloud storage cp "$vlDir\Modelfile"             "gs://$BucketName/Modelfile.vision"
}

Write-Host ">>> Done! Bucket contents:" -ForegroundColor Green
gcloud storage ls -l "gs://$BucketName/"
