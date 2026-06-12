# 智慧校园视频笔记工具

将智慧校园平台（https://ncut.smartclass.cn/）的课程视频自动整理成结构化笔记。

## 功能

- 扫码登录智慧校园平台，无需账号密码
- 自动获取课程列表，支持批量选择课程和视频
- 优先提取平台已有字幕，无字幕时自动语音识别（ASR）
- LLM 深度整理：修正 ASR 错误、按知识结构组织、提取定义/公式/定理
- 导出为 Markdown 和 Word 文档
- 增量处理，已处理的视频自动跳过

## 环境要求

- Python 3.10+
- ffmpeg（需要单独安装并加入 PATH）

## 安装

```bash
# 克隆项目
git clone https://github.com/Sail-hk/smart-campus-video-notes_Ncut.git
cd smart-campus-video-notes_Ncut

# 安装 Python 依赖
pip install -r requirements.txt

# 安装 Playwright 浏览器（首次使用）
playwright install chromium
```

### 安装 ffmpeg

Windows 用户可从 https://ffmpeg.org/download.html 下载，将 `bin` 目录加入系统 PATH。

或使用 scoop：
```bash
scoop install ffmpeg
```

## 快速开始

```bash
# 交互模式运行
python -m src

# 只生成 Markdown
python -m src -f md

# 只生成 Word
python -m src -f docx

# 强制重新登录
python -m src --force-login

# 跳过 ASR，使用已有缓存或平台字幕
python -m src --skip-asr

# 用 LLM 重新整理已有转写缓存（无需登录）
python -m src --reformat
```

运行后会弹出浏览器窗口，用智慧校园 App 扫码登录，然后按提示选择课程和视频。

输出到 `docx/` 目录，按课程名创建子目录，同时生成 `.md` 和 `.docx` 两种格式。

---

## ASR 语音识别配置

通过 `config.yaml` 中的 `asr.backend` 切换识别后端，支持三种模式：

### 方案一：讯飞语音听写

使用讯飞开放平台的语音听写 API，国内直连无需代理。

**申请步骤：**

1. 注册讯飞开放平台：https://www.xfyun.cn/
2. 登录后进入控制台 → 创建应用 → 选择「语音听写」（普通话）
3. 创建完成后获取 **APPID**、**APIKey**、**APISecret**

**配置：**

编辑 `config.yaml`：

```yaml
asr:
  backend: "xfyun"
  xfyun_app_id: "你的APPID"
  xfyun_api_key: "你的APIKey"
  xfyun_api_secret: "你的APISecret"
```

也可通过环境变量设置（推荐，避免泄露）：

```powershell
# Windows PowerShell（永久生效）
[System.Environment]::SetEnvironmentVariable("XFYUN_APP_ID", "你的APPID", "User")
[System.Environment]::SetEnvironmentVariable("XFYUN_API_KEY", "你的APIKey", "User")
[System.Environment]::SetEnvironmentVariable("XFYUN_API_SECRET", "你的APISecret", "User")
```

```bash
# Linux/Mac
export XFYUN_APP_ID="你的APPID"
export XFYUN_API_KEY="你的APIKey"
export XFYUN_API_SECRET="你的APISecret"
```

---

### 方案二：云端 API（Groq / OpenAI）

使用 OpenAI 兼容接口的云端 ASR 服务。

**支持的服务商：**

| 服务商 | 注册地址 | 说明 |
|--------|---------|------|
| Groq | https://console.groq.com | 速度快，需海外访问 |
| OpenAI | https://platform.openai.com | 需要信用卡 |

**配置：**

```yaml
asr:
  backend: "api"
  api_provider: "groq"       # groq / openai
  api_key: "你的API Key"
  api_model: ""              # 留空使用默认模型
```

环境变量设置：

```powershell
# Groq
[System.Environment]::SetEnvironmentVariable("GROQ_API_KEY", "你的key", "User")

# OpenAI
[System.Environment]::SetEnvironmentVariable("OPENAI_API_KEY", "你的key", "User")
```

---

### 方案三：本地 Whisper 模型

使用 faster-whisper 在本地运行语音识别，需要 NVIDIA GPU。

**环境要求：**
- NVIDIA GPU + CUDA
- 显存 4GB+
- 需要额外安装 PyTorch 和 faster-whisper

**安装依赖：**

```bash
pip install faster-whisper>=0.10.0
# PyTorch 安装请参考：https://pytorch.org/get-started/locally/
```

**下载模型：**

从 Hugging Face 下载 faster-whisper-large-v3 模型到本地目录。

**配置：**

```yaml
asr:
  backend: "local"
  model: "D:/models/faster-whisper-large-v3"  # 模型本地路径
  device: "cuda"                               # auto / cpu / cuda
  compute_type: "float16"                      # int8 / float16 / float32
```

CPU 模式会自动降级为 `int8` 精度。

---

## LLM 笔记整理

使用大语言模型对 ASR 转写文本进行深度整理：
- 自动修正 ASR 识别错误（术语、人名、公式等）
- 按课程知识结构重新组织内容
- 提取定义、公式、定理等关键知识点
- 生成术语表和课程概要

### 配置 DeepSeek

1. 注册 DeepSeek 开放平台：https://platform.deepseek.com/
2. 获取 API Key
3. 编辑 `config.yaml`：

```yaml
llm:
  enabled: true
  provider: "deepseek"
  api_key: "你的DeepSeek Key"
  model: "deepseek-chat"      # deepseek-chat / deepseek-reasoner
```

环境变量设置：

```powershell
[System.Environment]::SetEnvironmentVariable("DEEPSEEK_API_KEY", "你的key", "User")
```

### 其他 LLM 服务商

也支持 OpenAI 兼容接口的其他服务商：

```yaml
llm:
  enabled: true
  provider: "openai"          # groq / openai / deepseek
  api_key: "你的key"
  model: "gpt-4o-mini"
  base_url: "https://api.openai.com/v1"  # 自定义 API 地址
```

如果 LLM 调用失败（网络问题、额度用尽），会自动回退到规则模式，不影响正常使用。

---

## 项目结构

```
smart-campus-video-notes_Ncut/
├── config.yaml           # 配置文件
├── requirements.txt      # Python 依赖
├── LICENSE               # MIT License
├── Readme.md             # 说明文档
├── src/
│   ├── __main__.py       # 入口
│   ├── main.py           # 主流程编排
│   ├── scraper/          # 平台爬取
│   │   ├── auth.py       # 扫码登录
│   │   ├── courses.py    # 课程/视频列表
│   │   ├── downloader.py # 视频流获取
│   │   └── subtitles.py  # 字幕提取
│   ├── asr/              # 语音识别
│   │   ├── __init__.py   # 工厂函数（自动选择后端）
│   │   ├── transcriber.py      # 本地 Whisper
│   │   ├── api_transcriber.py  # Groq/OpenAI 云端 API
│   │   ├── xfyun_transcriber.py # 讯飞语音听写
│   │   └── extractor.py  # 音频提取
│   ├── notes/            # 笔记生成
│   │   ├── cleaner.py    # 文本清洗
│   │   ├── formatter.py  # 规则结构化
│   │   ├── llm_formatter.py # LLM 深度整理
│   │   ├── markdown.py   # Markdown 导出
│   │   └── docx_writer.py # Word 导出
│   └── utils/            # 工具
│       ├── config.py     # 配置加载
│       └── logger.py     # 日志
├── data/                 # 运行时数据（自动生成，已 gitignore）
└── docx/                 # 笔记输出目录（已 gitignore）
```

## 常见问题

**Q: 扫码后浏览器没有反应？**
A: 确保使用智慧校园 App 扫码，扫码后在手机上确认登录。

**Q: 讯飞 ASR 识别效果不好？**
A: 工具会自动对低音量音频进行归一化处理。如果效果仍不理想，可切换到 `local` 模式使用本地 Whisper。

**Q: 可以只处理某个课程的部分视频吗？**
A: 可以，选择课程和视频时支持 `1,3,5`、`2-4`、`all` 等格式。

**Q: 之前处理过的视频会重复处理吗？**
A: 不会，处理状态保存在 `data/state.json`，已处理的视频会自动跳过。如需重新处理，删除该文件即可。

**Q: 想用 LLM 重新整理之前的笔记？**
A: 运行 `python -m src --reformat`，无需登录，直接用 LLM 整理已有的转写缓存。

**Q: 一个 2 小时视频处理要多久？**
A: 云端 ASR 约 3-8 分钟，LLM 整理约 10-30 秒，合计约 4-9 分钟。本地 Whisper 取决于 GPU 性能。

## License

MIT
