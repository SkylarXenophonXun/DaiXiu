# DaiXiu 1.0（代修）

> **Apple-inspired Spatial Liquid Glass AI Image Studio · 全模型通用 AI 代修图与视觉生成工作台**

**DaiXiu 1.0**（谐音“代修图”）是一个**零前端框架依赖、支持全主流生图/改图协议、内置本地零跨域代理**的 AI 视觉工作台。既可以直接用浏览器打开单文件 [daixiu.html](daixiu.html)，也可以通过极简 Python (`pywebview`) 封装为独立桌面应用 `DaiXiu.exe`，彻底告别浏览器 CORS 跨域拦截。

---

## 核心亮点

- **Apple 式空间液态玻璃美学**：
  - 默认 **曜石黑暗房** + 一键切换 **陶瓷浅色**，随当前模型品牌实时变换环境极光。
  - 三区空间布局：左侧本地历史胶片轨 + 中央沉浸大画布（直接内置 **交互式左右滑块对比原图**）+ 右侧触感参数检视器（零原生丑陋下拉框）。
- **真正顺手的 P 图交互闭环**：
  - **版本时间线栈（`v1 → v2 → v3`）**：顶部 `↩ 撤回` / `↪ 重做`（支持 `Ctrl+Z` / `Ctrl+Shift+Z`），随时跳回任意历史修改步。
  - **防堆叠精修**：区分「继续精修（直接替换唯一底图 `图1`）」与「`+ 叠图参考`（追加 `图2 / 图3` 多图合成）」。
  - **一键删除 + 5 秒防误删撤销 + `↻ 重画`**：对不满意的结果随手删（同时同步清理本地历史记录），并支持 5 秒浮窗撤销。
- **小白友好：「✦ AI 导演转译」与「✦ 3 个灵感」**：
  - **AI 导演对比卡片**：将口语化想法转译为匹配当前生图模型的专业指令，支持 **VLM 识图参考**、中文修改摘要、关键词增强标签，预览满意再采纳生成。
  - **3 个灵感方向**：拆解出 3 套含配色板与中文摘要的审美方案，支持「填入微调」或「直接生成」。
  - **12 套分类工作流预设**：涵盖 `实用改图`（智能换背景、一键去路人、人像精修、苹果商业棚拍、局部换装、昼夜切换）、`摄影光影`、`艺术风格`，支持不覆盖原文的「画风叠加」。
- **桌面版内置零跨域本地代理**：
  - 通过 `127.0.0.1` 原生转发所有外部 `fetch` 请求，**火山豆包、OpenAI、Gemini、MiniMax、OpenRouter、硅基流动及私有中转站 100% 无视 CORS 拦截**。

---

## 支持的模型与协议适配器

| 协议适配器 | 适用平台 / 模型 | 说明 |
| :--- | :--- | :--- |
| `minimax-h3` | MiniMax `MiniMax-H3-Image` / `Highspeed` | 支持 1~16 张参考图、1K/2K/4K 与实时参考估价 |
| `openai-image` | OpenAI `gpt-image-1.5` / `1` / `mini`、`dall-e-3` | 文生图 JSON + 改图自动封装 `FormData`，支持透明背景与画质调节 |
| `gemini-native` | Google Gemini `3.1-flash-image` / `3-pro-image` / `2.5-flash-image` | 原生 `generateContent` 多模态生图与改图 |
| `volcengine-seedream` | 火山引擎 豆包 `Seedream 4.5` / `4.0` / `3.0` | 支持官方模型与自定义推理接入点 `ep-...` |
| `openai-chat-image` | OpenRouter 聚合多模态出图 | 走 `/chat/completions` (`modalities: ["image", "text"]`) |
| `openai-compat` | 硅基流动（Qwen-Image / FLUX / Kolors）、NewAPI / OneAPI | 支持自动拉取 `/models`、自定义改图封装、`Negative Prompt` 与 `Seed` |

---

## 快速开始

### 方式一：直接下载桌面版（推荐，Windows 零跨域）
1. 前往本仓库 **Releases** 下载最新版 `DaiXiu.exe`；
2. 双击运行，点击右上角 **设置** 填入任意供应商的 API Key 即可开画。
> 提示：若在 `DaiXiu.exe` 同级目录放置 `daixiu-custom.html`，启动时会自动优先加载该文件，方便本地自定义微调界面。

### 方式二：从源码运行或自行打包
```bash
git clone https://github.com/<your-username>/DaiXiu.git
cd DaiXiu
pip install -r requirements.txt

# 直接运行桌面窗口
python app.py

# 或运行一键脚本生成单文件 dist/DaiXiu.exe
build.bat
```

### 方式三：纯网页单文件体验
直接用 Chrome / Edge 双击打开 [daixiu.html](daixiu.html)（注：部分未开放前端 CORS 跨域头的云厂商官方接口请使用桌面版 `DaiXiu.exe`）。

---

## 隐私与安全声明

- 本项目**不包含任何硬编码密钥**，不设任何远端统计或中间服务器。
- 所有 API Key 仅保存在用户本机浏览器 / WebView2 存储中；历史作品仅保存在本地 IndexedDB。
- 导出配置时支持「脱敏导出（不含密钥）」，方便分享模型配置给朋友。

---

## 开源协议

基于 [MIT License](LICENSE) 开源。
