# Si (祀) Google Cloud Run 微调 Qwen 部署与后台控制台

将本地微调的 **`si-lang-v8`（1.80 GB `Qwen2.5-3B-Instruct` Q4_K_M）** 与 **`si-vl-v6`（3.04 GB `Qwen2.5-VL-3B` Q4_K_M）** 部署到 Google Cloud Run，并自带 **OpenAI 兼容推理接口** + **鉴权后台控制台（`/control`）**。

## 架构特点
- **零臃肿镜像**：GGUF 权重放在同区域 Cloud Storage 桶中，通过 **GCS FUSE (`/models`)** 直接挂载，镜像体积小、冷启动快（L4 GPU 约 8–12 秒 / 纯 CPU 约 5–8 秒）。
- **两阶段零自费路线**：
  1. **2026-12 ~ 2027-02-15（花 \$254.60 试用赠金）**：执行 `deploy_gpu_l4.ps1` 跑 **L4 GPU**，`si-lang-v8` + `si-vl-v6` 双模型全本地秒回（120–180 tok/s）。
  2. **2027-02-15 起（赠金到期前 2 天）**：执行 `switch_to_cpu_hybrid.ps1` 一键切回 **8 vCPU / 8GB 纯 CPU 跑 `si-lang-v8` + 看图自动切 Gemini API**，月费约 \$0–\$3，由 Google AI Pro 每月 \$10 额度全额覆盖。
- **后台控制台（`https://<你的域名>/control`）**：
  - 实时查看 GPU/CPU、VRAM/RAM、已加载模型、本实例运行时长与费用估算；
  - 一键 **预热模型（Warmup）** / **释放显存（Unload）** / **熔断暂停（Kill-Switch）** / **发送测速**；
  - 在线切换看图路由（`auto` / `local_vl` / `gemini`）、调整温度/上下文/保活时间/每日请求上限（持久化在 GCS `/models/runtime_config.json`，缩容到 0 后重启不丢失）。

## 快速部署步骤（安装 Google Cloud CLI 后执行）

```powershell
# 1. 登录并选定项目
gcloud auth login
gcloud config set project gen-lang-client-0351990683

# 2. 上传微调模型到同区域 GCS 桶（桶名全局唯一，可自行改后缀）
.\upload_models_gcs.ps1 -ProjectId gen-lang-client-0351990683 -BucketName si-models-0351990683 -IncludeVision

# 3. 阶段 A：部署 L4 GPU 版（强烈建议自定义强密码作为 ApiKey / AdminToken）
.\deploy_gpu_l4.ps1 `
  -ProjectId gen-lang-client-0351990683 `
  -BucketName si-models-0351990683 `
  -ApiKey "你的客户端调用密钥" `
  -AdminToken "你的后台管理员密钥" `
  -GeminiApiKey "你的Gemini_API_Key（可选，用于纯CPU看图兜底）"

# 4. 2027-02-15 赠金到期前 2 天：一键切换纯 CPU 混合版
.\switch_to_cpu_hybrid.ps1 `
  -ProjectId gen-lang-client-0351990683 `
  -BucketName si-models-0351990683 `
  -ApiKey "你的客户端调用密钥" `
  -AdminToken "你的后台管理员密钥" `
  -GeminiApiKey "你的Gemini_API_Key"
```

## 接入桌宠 / Mac mini / iOS
- **接口地址（Base URL）**：`https://<你的 Cloud Run 域名>/v1`
- **API Key**：填你部署时设置的 `SI_API_KEY`
- **模型名**：`si-lang-v8`（发图片时服务端会自动路由到 `si-vl-v6` 或 Gemini Vision）
- **后台管理面板**：浏览器访问 `https://<你的 Cloud Run 域名>/control`，右上角输入 `SI_ADMIN_TOKEN` 即可管理。
