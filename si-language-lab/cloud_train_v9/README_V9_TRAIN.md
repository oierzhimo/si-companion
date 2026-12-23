# Si V9 (`Qwen3.5-9B` Unified Multimodal) 云端赠金训模指南

本目录包含面向 **NVIDIA L4 (24 GB)** 或 **A100 (40/80 GB)** 的一键式 BF16 LoRA SFT + DPO 训练与 GGUF 导出脚本包（预计耗时 **2–3 小时**，花销约 **`$5–$12` 试用赠金**，训完即毁、下载回本机 RX 6750 XT 永久零云费运行）。

## 1. 申请 GCP GPU 配额（仅需一次）
1. 打开 [GCP 配额页面](https://console.cloud.google.com/iam-admin/quotas?project=gen-lang-client-0351990683)。
2. 筛选 `NVIDIA_L4_GPUS`（Compute Engine，`us-central1`）或 `GPUS_ALL_REGIONS`，申请将配额从 `0` 提高到 `1`。

## 2. 上传 V9 统一数据集到 GCS（本机 PowerShell）
```powershell
$env:CLOUDSDK_CONFIG = 'F:\tools\gcloud-config'
& 'F:\tools\google-cloud-sdk\bin\gcloud.cmd' storage cp -r `
  "f:\si_accompany\si-language-lab\data\v9\*" `
  "gs://si-models-0351990683/v9_dataset/"
& 'F:\tools\google-cloud-sdk\bin\gcloud.cmd' storage cp -r `
  "f:\si_accompany\si-language-lab\cloud_train_v9\*" `
  "gs://si-models-0351990683/v9_scripts/"
```

## 3. 启一台临时 L4 训练机并执行训练（`g2-standard-8` · 1× L4 24GB）
```powershell
& 'F:\tools\google-cloud-sdk\bin\gcloud.cmd' compute instances create si-v9-trainer `
  --project=gen-lang-client-0351990683 --zone=us-central1-a `
  --machine-type=g2-standard-8 --accelerator=type=nvidia-l4,count=1 `
  --maintenance-policy=TERMINATE --boot-disk-size=120GB `
  --image-family=pytorch-latest-gpu --image-project=deeplearning-platform-release `
  --scopes=cloud-platform
```
SSH 进去后运行：
```bash
mkdir -p ~/v9_scripts && gcloud storage cp -r gs://si-models-0351990683/v9_scripts/* ~/v9_scripts/
chmod +x ~/v9_scripts/run_cloud_train_v9.sh
bash ~/v9_scripts/run_cloud_train_v9.sh
```

## 4. 下载 GGUF 回本机并立刻销毁训练机！
```powershell
# 下载导出结果到 F 盘（零 C 盘写入）
New-Item -ItemType Directory -Force "f:\si_accompany\qwen_lora_outputs\ollama_v9" | Out-Null
& 'F:\tools\google-cloud-sdk\bin\gcloud.cmd' storage cp -r `
  "gs://si-models-0351990683/v9_output/gguf_export/*" `
  "f:\si_accompany\qwen_lora_outputs\ollama_v9\"

# 立即销毁云端训练机停止计费！
& 'F:\tools\google-cloud-sdk\bin\gcloud.cmd' compute instances delete si-v9-trainer `
  --project=gen-lang-client-0351990683 --zone=us-central1-a --quiet
```

## 5. 本机导入 Ollama 并跑满 V9 验收
```powershell
Copy-Item "f:\si_accompany\si-language-lab\cloud_train_v9\Modelfile.v9.template" `
  "f:\si_accompany\qwen_lora_outputs\ollama_v9\Modelfile"
& 'E:\Ollama\ollama.exe' create si-qwen35-9b-v9 -f "f:\si_accompany\qwen_lora_outputs\ollama_v9\Modelfile"
& 'E:\create\si-desktop-pet\.venv\Scripts\python.exe' "f:\si_accompany\si-language-lab\eval_v9_suite.py" `
  --model si-qwen35-9b-v9 --tag v9_final
```
