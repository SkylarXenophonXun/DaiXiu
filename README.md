# DaiXiu 1.1（代修）

> Apple-inspired Spatial Liquid Glass AI Image Studio · 全模型通用 AI 代修图与视觉生成工作台

**DaiXiu**（谐音“代修图”）是一个零前端框架依赖、支持全主流生图/改图协议、内置本地零跨域代理的 Windows 桌面端 AI 视觉工作台（`DaiXiu.exe`，基于 Python `pywebview` + Edge WebView2 + 本地守护代理），彻底解决直连 API 的 CORS 跨域拦截问题，并内置音乐/联网检索后端。

---

## v1.1 核心更新

- **🖼️ 舞台完整自适应预览**：修复小窗口或长图/宽图在主舞台被裁切、必须点开全屏灯箱才能看全的问题；拖入或粘贴参考图即可直接在主舞台完整预览，点击成片即可一键打开全屏灯箱。
- **♪ 听歌修图（全 LLM 通用）**：
  - 支持输入歌名/歌手、粘贴网易云/QQ音乐分享文案，或直接拖入/上传本地音频（`MP3 / WAV / M4A / FLAC / OGG`）。
  - 桌面端内置 `/__music_lookup`（Apple iTunes CN + LRCLIB 公开词库）与浏览器端 Web Audio API 声学特征分析（波形渲染、估算 BPM、能量与音色亮度），转译为透明的「音画通感配方卡」，兼容 MiniMax、DeepSeek、Qwen、豆包、OpenAI、OpenRouter、Gemini 等任意语言模型。
  - 每次生成两套方案：**「🎨 克制调色版」**（严守原图主体与结构）与 **「🎬 意境重塑版」**（MV 电影级氛围），并可一键「⭐ 存为我的 DIY 预设」。
- **⭐ 我的 DIY 预设工坊**：
  - 支持手动创建 / 编辑 / 删除个人预设、隐藏或恢复内置预设、导入/导出 `.json` 预设包分享给他人。
  - **✦ AI 搜热梗一键造预设**：输入任何新流行视觉词汇（如「撕拉片质感」「梦核千禧」），可配合可选的博查（Bocha）或 Tavily 联网搜索 + 任意大模型一键生成配色、改图/文生图词与叠图后缀。
- **🔄 内置一键自动更新器**：基于 GitHub Releases（`SkylarXenophonXun/DaiXiu`）自动检查新版本、支持 `.exe` / `.zip` 发布包及可选下载镜像前缀，校验并重启替换为新版 `DaiXiu.exe`，同时完整保留本地所有 API 密钥、DIY 预设与历史记录。
- **💰 双轨账户余额与本地账本**：对 DeepSeek、硅基流动、OpenRouter、Kimi 及主流 OneAPI/NewAPI 中转站直接查询真实余额；对未开放查余接口的厂商支持 3 秒校准初始余额并按次自动扣减，附带一键直达官网账单页入口。

---

## 支持的图像与语言模型协议

- **MiniMax H3-Image**（`/v1/image_generation`，支持最多 16 张图融合参考）
- **Google Gemini 原生图像**（`generateContent`，如 Gemini Image 系列）
- **OpenAI Image / 兼容中转站**（`/v1/images/generations` & `/v1/images/edits`）
- **OpenAI Chat Vision / 混元 / 多模态出图格式**（`/v1/chat/completions`）

---

## 本地运行与打包（Windows）

```bash
pip install -r requirements.txt
python app.py
```

使用 PyInstaller 打包为单文件 `DaiXiu.exe`：

```bash
build.bat
# 或手动执行：
python -m PyInstaller --noconfirm --clean DaiXiu.spec
```

> 安全说明：所有 API Key、DIY 预设与本地图库历史均只保存在用户本机浏览器 / WebView2 存储中，不包含任何预置或硬编码密钥。

---

## License

[MIT](LICENSE)
