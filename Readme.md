# 智慧校园视频笔记工具

将智慧校园平台（https://ncut.smartclass.cn/）的课程视频自动整理成结构化笔记。

## 功能

- 可选择扫码登录或北方工业大学统一身份认证登录；学校密码只在官方页面输入
- 自动获取课程列表，支持批量选择课程和视频
- 优先提取平台已有字幕，无字幕时自动语音识别（ASR）
- LLM 深度整理：修正 ASR 错误、按知识结构组织、提取定义/公式/定理
- 导出为 Markdown 和 Word 文档
- 增量处理，已处理的视频自动跳过

## 环境要求

- Python 3.10+
- ffmpeg（无平台字幕时用于提取音频，需要加入 PATH）
- 扫码登录需要可用的手机扫码方式；统一身份认证登录需要学校账号，并可能需要校园网或学校 VPN

## 安装

```bash
# 克隆项目
git clone https://github.com/Sail-hk/smart-campus-video-notes_Ncut.git
cd smart-campus-video-notes_Ncut

# 安装 Python 依赖
python -m pip install -r requirements.txt

# 安装 Playwright 浏览器（首次使用）
python -m playwright install chromium
```

### 安装 ffmpeg

Windows 用户可从 https://ffmpeg.org/download.html 下载，将 `bin` 目录加入系统 PATH。

或使用 scoop：
```bash
scoop install ffmpeg
```

安装完成后重新打开终端，再启动程序。

### 首次运行检查

运行以下命令检查 Python 依赖、ffmpeg、Playwright 浏览器和配置：

```bash
python -m src --check
```

缺少必需项目时，检查结果会指出安装方法。ASR 凭证未配置时会显示提醒；如果课程视频有平台字幕，仍可先使用字幕生成笔记。

## 快速开始

```bash
# 交互模式运行
python -m src

# 只生成 Markdown
python -m src -f md

# 只生成 Word（每节课分别生成学习讲义和时间戳笔记）
python -m src -f docx

# 强制重新登录并重新选择登录方式
python -m src --force-login

# 只检查运行环境和配置
python -m src --check

# 跳过 ASR，使用已有缓存或平台字幕
python -m src --skip-asr

# 用 LLM 重新整理已有转写缓存（无需登录）
python -m src --reformat
```

首次运行或登录状态失效时，终端会提示选择 `1. 扫码登录` 或 `2. 学校统一身份认证登录`。选择统一身份认证后，程序会打开智慧课堂提供的学校认证入口；请在浏览器中的北方工业大学官方页面自行输入账号密码。认证返回智慧课堂并确认登录成功后，程序才会继续选择课程和视频。已有有效登录状态时无需再次选择；想切换方式可运行 `python -m src --force-login`。

学校网信中心的[智慧课堂使用说明](https://cic.ncut.edu.cn/info/1132/2552.htm)注明，统一身份认证账号登录仅限校园网内。如果认证页无法访问或等待超时，请检查校园网络或学校 VPN，也可以重新运行并选择扫码登录。程序不会保存学校账号密码，但 `data/browser_state.json` 含登录会话，请勿分享或提交该文件。

默认同时输出 Markdown 和 Word。Word 在 `docx/` 的课程子目录中为每节课生成 `<视频标题>_学习讲义.docx` 与 `<视频标题>_时间戳笔记.docx` 两份文件：前者只包含课程概览和按主题顺序组织的讲解，不生成术语表或复习题；后者用于按真实时间范围回看视频。两份 Word 都不附原始转写，Markdown 保持原有输出。讲义里明确标记的 LaTeX 公式会写成可编辑的 Word 原生公式；安装更新后的依赖请运行 `pip install -r requirements.txt`。完整讲义会额外调用 LLM，增加请求时间和费用；没有 LLM 密钥或整理失败时输出明确标注的“简版导学”。如果公式不能转换，程序会报错并保留已有讲义文件。

## 隐私、数据与费用

- 登录密码由智慧校园或学校官方认证页面处理，程序不读取、不保存密码。登录后的浏览器会话保存在本机 `data/browser_state.json`，该文件相当于登录凭据，请勿分享或上传。
- 课程字幕、转写、缓存和笔记默认保存在本机 `data/` 与 `docx/`。转写缓存有效后，程序默认删除较大的 WAV 音频；可在本机 `config.local.yaml` 设置 `asr.keep_audio: true` 保留音频。
- 选择云端 ASR 时，音频会发送给所配置的识别服务商；启用 LLM 时，转写文本及课程/视频等提示信息会发送给所配置的模型服务商。学习讲义还会额外调用 LLM。项目不提供共享 API Key 或集中处理服务器，调用使用你自己配置的服务和凭证；费用、数据保留期限及服务商条款以对应服务商为准。若不希望转写发送到 LLM，可在 `config.local.yaml` 设置 `llm.enabled: false`，此时使用规则整理。
- 仅处理你有权访问并获准处理的课程内容。公开分享生成的笔记前，请先确认课程资料、录音和转写内容的使用权限。
- `config.local.yaml`、`data/` 和 `docx/` 已加入 Git 忽略规则。分享问题日志前，请检查日志中是否包含课程信息或本机路径。

---

## ASR 语音识别配置

通过 `config.yaml` 中的 `asr.backend` 切换识别后端，支持三种模式：

默认情况下，转写成功且转写缓存有效后会自动删除体积较大的 WAV，只保留转写 JSON。以前留下的 WAV 也会在下次正常启动时清理；没有有效转写缓存的音频不会删除。若需调试或保留音频，在本机 `config.local.yaml` 中设置 `asr.keep_audio: true`。

### 方案一：讯飞语音听写

使用讯飞开放平台的语音听写 API，国内直连无需代理。

**申请步骤：**

1. 注册讯飞开放平台：https://www.xfyun.cn/
2. 登录后进入控制台 → 创建应用 → 选择「语音听写」（普通话）
3. 创建完成后获取 **APPID**、**APIKey**、**APISecret**

**配置：**

推荐使用环境变量保存密钥。也可写入项目根目录的 `config.local.yaml`；该本机覆盖文件会覆盖 `config.yaml` 中对应配置，并已加入 `.gitignore`。不要把密钥写入或提交到公开仓库中的 `config.yaml`。

```powershell
[System.Environment]::SetEnvironmentVariable("XFYUN_APP_ID", "你的APPID", "User")
[System.Environment]::SetEnvironmentVariable("XFYUN_API_KEY", "你的APIKey", "User")
[System.Environment]::SetEnvironmentVariable("XFYUN_API_SECRET", "你的APISecret", "User")
```

也可新建 `config.local.yaml`：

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

**配置：**（以下内容写入 `config.local.yaml`，不要写入公开的 `config.yaml`）

```yaml
asr:
  backend: "api"
  api_provider: "groq"       # groq / openai
  api_key: "你的API Key"
  api_model: ""              # 留空使用默认模型
```

推荐通过环境变量保存 API Key：

```powershell
[System.Environment]::SetEnvironmentVariable("GROQ_API_KEY", "你的key", "User")
# 或 OPENAI_API_KEY / DEEPSEEK_API_KEY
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
- 根据课程名称、视频标题与讲授内容组织笔记，不预设具体学科
- 提取定义、公式、定理等关键知识点
- 生成术语表和课程概要
- 长视频自动按片段分块整理，按来源时间顺序保留各块笔记，不再额外请求全课合并
- Markdown 和 Word 时间戳笔记章节会标注来源时间范围，方便在播放器中手动定位；Word 学习讲义不带时间戳

`llm.max_chunk_chars` 控制每块输入上限，默认 `18000`。通常无需修改；调大可能触及模型上下文限制，调小则会增加请求次数。没有时间戳的旧版纯文本缓存仍可整理，但不会显示推测时间。

### 配置 DeepSeek

1. 注册 DeepSeek 开放平台：https://platform.deepseek.com/
2. 获取 API Key
3. 设置 `DEEPSEEK_API_KEY` 环境变量，或在本机 `config.local.yaml` 中填写：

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
以下配置写入本机 `config.local.yaml`，未写字段继续使用 `config.yaml` 中的默认值。

```yaml
llm:
  enabled: true
  provider: "openai"          # groq / openai / deepseek
  api_key: "你的key"
  model: "gpt-4o-mini"
  base_url: "https://api.openai.com/v1"  # 自定义 API 地址
```

如果个别笔记整理分块的 LLM 调用失败，Markdown 仍会在对应位置保留带时间范围的原始转写，供排查和重试；Word 不会逐字写入这些原始片段，只显示未整理提示与时间范围。各块笔记始终按原顺序汇集，独立学习讲义仍会额外调用 LLM 整理。未配置 LLM 时使用规则整理，学习讲义文件会标为“简版导学”。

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
│   │   ├── auth.py       # 扫码 / 学校统一身份认证登录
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
│   │   ├── study_guide.py # 独立学习讲义生成与降级
│   │   ├── markdown.py   # Markdown 导出
│   │   └── docx_writer.py # Word 导出
│   └── utils/            # 工具
│       ├── config.py     # 配置加载
│       ├── preflight.py  # 环境与配置检查
│       ├── state.py      # 断点状态读写
│       ├── cache.py      # 视频缓存命名
│       └── logger.py     # 日志
├── data/                 # 运行时数据（自动生成，已 gitignore）
└── docx/                 # 笔记输出目录（已 gitignore）
```

## 常见问题

**Q: 扫码后浏览器没有反应？**
A: 确保使用智慧校园 App 扫码并在手机上完成授权。程序会自动检测；若等待超时，可重新运行 `python -m src --force-login`。

**Q: 选择学校统一身份认证后无法进入智慧课堂？**
A: 请确认在学校官方认证页面完成登录，并检查校园网或学校 VPN 是否可用。只有返回智慧课堂且平台登录验证通过，程序才会保存会话并继续；超时后可用 `python -m src --force-login` 重试或改选扫码。

**Q: 讯飞 ASR 识别效果不好？**
A: 工具会自动对低音量音频进行归一化处理。如果效果仍不理想，可切换到 `local` 模式使用本地 Whisper。

**Q: 可以只处理某个课程的部分视频吗？**
A: 可以，选择课程和视频时支持 `1,3,5`、`2-4`、`all` 等格式。

**Q: 之前处理过的视频会重复处理吗？**
A: 处理状态保存在 `data/state.json`，已有笔记文件仍存在的视频会自动跳过。失败的视频下次运行会重试。需要强制重做时，可备份后删除对应状态记录；不要直接删除整个状态文件，除非确认要重新处理全部视频。

**Q: 程序提示状态文件损坏怎么办？**
A: 程序会保留原文件，不会自动覆盖。先备份 `data/state.json`，再根据提示修复或移走损坏文件。

**Q: 同名课程视频的缓存会互相覆盖吗？**
A: 字幕和转写缓存会使用视频标识区分。有效转写缓存对应的 WAV 会在下次正常启动时清理；设置 `asr.keep_audio: true` 可保留新旧 WAV。

**Q: 想用 LLM 重新整理之前的笔记？**
A: 先配置 LLM API Key，再运行 `python -m src --reformat -f docx` 重新生成两份 Word。运行前关闭已打开的同名 Word 文件，并执行 `python -m pip install -r requirements.txt` 安装公式转换依赖。该命令会重新调用 LLM，长课可能产生较多付费请求；缺少密钥时会停止，无需重新登录。

**Q: 一个 2 小时视频处理要多久？**
A: 取决于音频提取、ASR 服务速度和 LLM 分块数量。选择 Word 时还会额外生成学习讲义，长课可能需要多轮 LLM 请求，因此会比只导出 Markdown 更久；本地 Whisper 还取决于 GPU 性能。

## License

MIT
