# 小祀 · Si Companion（跨设备桌面 & 随身伙伴 v2.13.0）

> 官网与 iOS 独立 PWA 入口：**https://oierzhimo.github.io/si-companion/**
> 下载发布页（Windows / Mac mini / iOS / Android）：**https://github.com/oierzhimo/si-companion/releases/tag/v2.13.0**

小祀是以《明日方舟：终末地》角色「祀」为形象的非官方开源同人伙伴项目，支持 **Windows**、**Mac mini（Apple Silicon / Intel）**、**iOS（iPhone / iPad 独立 PWA 与 SwiftUI 原生工程）**、**Android 预览版** 及 **HarmonyOS 5 工程预览**。**v2.13.0** 全面集成 **Agent L1–L4 双工作区、SSE 流式打字机与分句语音、QuickAskBar、离线 SQLite 长期记忆库、5 阶羁绊与陪伴编年史 UI、多部位触摸与 Flow Veo 动作**，并将本地默认模型升级为统一多模态 **`si-qwen35-9b-tuned`**（纯正第一人称“我”直聊 + `reasoning_effort="none"` 防思考加速）。

---

## 全平台支持一览（v2.13.0）

| 平台 | 运行形式 | 核心特性与入口 |
|---|---|---|
| **Windows 10/11 (x64)** | 绿色便携压缩包 (`SiDesktopPet-2.13.0-Windows-x64.zip`) | 解压即用；Agent L1–L4 任务模式（Chat/Task 双工作区）+ 零 MCP 四目标桥接；SSE 流式打字机 + 分句 TTS + `Alt+S` 悬浮快问；离线 SQLite 长期记忆库与陪伴编年史；5 阶羁绊、活力节律、5 种零食与水墨微动效；多部位触摸/悬停抚摸/脚底锚定缩放；默认本机统一多模态 `si-qwen35-9b-tuned`（保留 3B 双模型回滚路由） |
| **Mac mini / macOS 13+** | [`SiDesktopPet-2.13.0-macOS-Source.zip`](https://github.com/oierzhimo/si-companion/releases/download/v2.13.0/SiDesktopPet-2.13.0-macOS-Source.zip)（双击 [`start_macos.command`](si-desktop-pet/start_macos.command) 或用 `tools/build_macos.sh` 生成 `.app`/`.dmg`） | Cocoa 置顶、PingFang SC 字体、`AppleInterfaceStyle` 深浅色自适应、`system_profiler` 耳机检测、`afplay` 语音播放、`LaunchAgents` 登录自启；存档于 `~/Library/Application Support/SiDesktopPet/data` |
| **iOS (iPhone / iPad)** | ① Safari 添加到主屏幕独立 PWA（[`si-web/`](si-web/)）<br>② SwiftUI 原生工程（[`SiCompanion-iOS-2.13.0-Source.zip`](https://github.com/oierzhimo/si-companion/releases/download/v2.13.0/SiCompanion-iOS-2.13.0-Source.zip) / [`mobile/ios/`](si-desktop-pet/mobile/ios/)） | 刘海屏/灵动岛全屏适配、手指拖动 16 向视线跟随、绑定 Mac mini / Windows 实时节点双向聊天，或开启内存级 Key 直连 DeepSeek / Ollama API |
| **Android 原生版** | [`SiCompanion-Android-2.13.0.apk`](https://github.com/oierzhimo/si-companion/releases/download/v2.13.0/SiCompanion-Android-2.13.0.apk)（7.2 MB，[使用说明](si-desktop-pet/mobile/android/README.md)） | 已同步 31 帧旗舰 2D 手绘动作素材、5 阶羁绊与 5 种零食互动、系统分享预填邀请、应用内陪伴/悬浮窗及局域网 TLS 配对同步（与 0.1.3 同签名证书，可保留数据覆盖升级） |
| **HarmonyOS 5 工程预览** | `0.1.0` ArkTS/ArkUI 工程 ([`mobile/harmony/`](si-desktop-pet/mobile/harmony/)) | 原生页面、设备账本与 TypeScript `sync-v1` 协议实现 |
| **QQ 多模态原型** | [`si-qq-bot/`](si-qq-bot/) | OneBot 适配、多模态图文/媒体收发与本地混合 RAG 参考实现 |

---

## 快速开始（Windows / Mac mini / iOS）

1. **Windows**：
   - 下载 Release 中的 `SiDesktopPet-2.13.0-Windows-x64.zip` 完整解压后双击 `Si-DesktopPet.exe` 即可运行。
   - 快捷键：`Ctrl + Alt + S` 找回桌宠，`Alt + S` 呼出 QuickAsk 悬浮快问条。
2. **Mac mini / macOS**：
   - 下载 `SiDesktopPet-2.13.0-macOS-Source.zip` 解压后双击 `start_macos.command` 自动创建 `.venv` 启动；或运行 `bash tools/build_macos.sh` 打包为 `.app` / `.dmg`（包内已包含完整 `tests/` 测试集）。
   - 若打包 `.app` 首次打开遇 Gatekeeper 提示「无法验证开发者」，执行 `xattr -cr /Applications/SiDesktopPet.app` 或在「系统设置 → 隐私与安全性」点击「仍要打开」。
3. **iPhone / iPad (iOS)**：
   - **零编译方式（推荐）**：用 Safari 打开 **https://oierzhimo.github.io/si-companion/** → 点击底部「分享」→「添加到主屏幕」，即可离线/全屏运行。
   - **Xcode 真机编译**：用 Mac mini 打开 `si-desktop-pet/mobile/ios/`（支持 `xcodegen generate` 与 `swift test`），选择个人 Apple ID Team 后运行到真机。

---

## 本地模型 `si-qwen35-9b-tuned`（可选）

基于 `qwen3.5:9b-q4_K_M` 打造的零额外磁盘占用统一多模态 Modelfile 位于 [`si-language-lab/Modelfile.qwen35_9b_tuned`](si-language-lab/Modelfile.qwen35_9b_tuned)：

```bash
ollama create si-qwen35-9b-tuned -f si-language-lab/Modelfile.qwen35_9b_tuned
```

---

## 开发与测试命令

```bash
# Windows / macOS 运行全量 Python 单元测试（offscreen 无头模式）
cd si-desktop-pet
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py"

# macOS 本地构建 .app / .dmg（Apple Silicon M 系列 / Intel 均适用）
bash tools/build_macos.sh

# Swift Core 单元测试（macOS / Xcode 15+）
cd mobile/ios && swift test -v
```

---

## 署名与许可

- 本项目代码采用 **GPL-3.0** 协议，行为设计参考 [isHarryh/Ark-Pets](https://github.com/isHarryh/Ark-Pets)。
- 角色「祀」及《明日方舟：终末地》相关权利归原权利人所有；素材署名与第三方许可见 [si-desktop-pet/THIRD_PARTY_NOTICES.md](si-desktop-pet/THIRD_PARTY_NOTICES.md)。
