# Creator Studio Suite

面向 AI 自媒体与内容创作者的一体化本地创作工作台套件，将 **文案与爆款拆解工作台**（Python + FastAPI）与 **Qwen Image 图像/视频无限画布工作室**（Node.js + Express + Vue 3 + Vite）整合到同一个 Monorepo，支持一键双开与界面顶部互跳联动。

## 目录结构

```text
creator-studio-suite/
├── start-all.bat                   # Windows 一键同时启动两个工作台并打开浏览器
├── start-all.ps1                   # PowerShell 统一管理脚本（start / stop / status）
├── apps/
│   ├── copy-workbench/             # 文案创作与爆款拆解工作台 (http://127.0.0.1:8765)
│   │   ├── server.py               # FastAPI 后端服务与媒体流路由
│   │   ├── cli.py                  # CLI 工具（scan / log-metrics / remix / note）
│   │   ├── kb_engine.py            # SQLite + Markdown 双读作品知识库与指标榜
│   │   ├── remix_engine.py         # 抖音/B站爆款视频下载、Whisper 逐句拆解与分镜拼图
│   │   ├── minimax_tts.py          # MiniMax Speech-2.8-HD 分段情绪纯干声合成
│   │   ├── feishu_sync.py          # 飞书云盘/文档同步（调用本地 lark-cli）
│   │   ├── colab_service.py        # Google Colab 大显存 GPU 算力监控与启停
│   │   ├── colab_h3_avatar.py      # MiniMax-H3 数字人生成 CLI
│   │   ├── colab_avatar.py         # Sonic / LatentSync 数字人生成 CLI
│   │   ├── web/                    # 原生 Web 审片与创作控制台（含顶部直达图像工作台）
│   │   ├── requirements.txt        # Python 依赖清单
│   │   └── .env.example            # 环境变量模板（请复制为 .env 填写个人配置）
│   └── qwen-image-studio/          # Qwen Image 图像与视频无限画布工作室 (http://127.0.0.1:3788)
│       ├── server.js               # Express 本地后端服务
│       ├── lib/                    # 本地 ComfyUI / API 生图 / Colab 视频与存储模块
│       ├── shared/                 # 前后端共享模型与视频时间线规则
│       ├── scripts/                # Colab MiniMax-H3 远程执行脚本
│       ├── src/                    # Vue 3 + Vite 前端（含顶部直达文案工作台）
│       ├── workflows/              # ComfyUI 工作流定义
│       └── tests/                  # 单元测试套件
```

## 核心功能一览

### 1. 文案创作工作台 (`apps/copy-workbench`, `:8765`)
- **个人作品知识库**：自动扫描本地选题目录，整理封面、脚本、成片与复盘笔记，生成 SQLite 与 Markdown 双读档案。
- **播放数据复盘与榜单**：支持手动录入、CLI 口令及后台导出表导入，沉淀高播作品参考篮。
- **爆款拆解与复刻引擎**：输入抖音/B 站链接或本地 MP4，自动调用 FFmpeg + Faster-Whisper 提取逐句时间轴口播稿并按句抽帧拼出分镜总览图。
- **配音与云端数字人辅助**：内置 MiniMax Speech-2.8-HD 纯干声分段合成脚本、飞书同步模块，以及 Colab 高显存 GPU 资源看板。

### 2. Qwen Image 工作室 (`apps/qwen-image-studio`, `:3788`)
- **双引擎生图**：同时支持本地 ComfyUI（Qwen Image 2.1）与外部生图 API（GPT Image 2 / 2.5 系列）。
- **无限画布与项目管理**：自由创建文字、图片与视频节点并连线传递参考图，支持多项目隔离与跨项目全局素材库。
- **视频与云端算力面板**：支持本地及 Colab MiniMax-H3 视频任务编排与预览。

## 快速开始

### 方式一：交给 Agent 安装

把下面整段发给能运行本机终端的 Agent。如果项目还没下载，把仓库地址一起发给它。

```text
请在 Windows 上实际安装并启动 Creator Studio Suite，不要只返回操作说明。

1. 找到包含 start-all.ps1 和 apps/ 的仓库根目录。如果本机没有源码，就从我提供的仓库地址克隆。没有地址时再问我。
2. 检查 Python 3.10+、Node.js 24.14+ 和 npm。缺少软件或版本不符时，通过系统可用的包管理器安装所需版本，再确认当前终端能用到正确版本。
3. 在 apps/copy-workbench 下，用符合版本要求的 Python 执行 python -m venv .venv（已有符合要求的 .venv 就复用），再执行 .\.venv\Scripts\python.exe -m pip install -r requirements.txt。仅当 .env 不存在时，将 .env.example 复制为 .env。
4. 在 apps/qwen-image-studio 下执行 npm ci，成功后执行 npm run build。
5. 回到仓库根目录，把 apps\copy-workbench\.venv\Scripts 的绝对路径加到当前 PowerShell 的 PATH 开头，再在同一个终端运行 .\start-all.ps1 start -NoBrowser。如果目标端口被其他应用占用，不要停止它，告诉我冲突情况。
6. 等待两个服务启动，确认 http://127.0.0.1:8765 和 http://127.0.0.1:3788 都返回对应的工作台首页。告诉我访问地址、验证结果，以及是否有哪一步未完成。

这次只验证两个工作台能启动。FFmpeg、ComfyUI、模型和 API 密钥留待按需配置，不调用云端生成服务，也不要输出已有的密钥。
```

### 方式二：手动安装

#### 环境要求

- **Python** `3.10+`（运行 `apps/copy-workbench`）
- **Node.js** `24.14+`（运行 `apps/qwen-image-studio`）
- **FFmpeg**（可选，用于爆款视频拆解与音视频处理）

#### 第一步：安装依赖与配置环境变量

```powershell
# 1. 配置文案工作台
cd apps\copy-workbench
pip install -r requirements.txt
copy .env.example .env
# 编辑 .env，按需填写 CREATOR_WORKSPACE_DIR、MINIMAX_API_KEY、MINIMAX_VOICE_ID 等

# 2. 安装 Qwen Image 工作室依赖并构建前端
cd ..\qwen-image-studio
npm ci
npm run build
```

#### 第二步：一键双开启动

在仓库根目录双击 `start-all.bat`，或使用 PowerShell 管理：

```powershell
# 启动两个工作台并自动打开浏览器
.\start-all.ps1 start

# 查看运行状态
.\start-all.ps1 status

# 一键停止两个本地服务
.\start-all.ps1 stop
```

启动后访问：
- 文案创作工作台：http://127.0.0.1:8765（顶栏点击 `图像工作台 ↗` 直达）
- Qwen Image 工作室：http://127.0.0.1:3788（顶栏点击 `文案工作台 ↗` 直达）

### 单独启动某个工作台

```powershell
# 仅启动文案工作台
cd apps\copy-workbench
python server.py

# 仅启动 Qwen Image 工作室
cd apps\qwen-image-studio
npm start
```

## 开发与校验

```powershell
# 校验文案工作台 Python 语法与 API 回归测试
cd apps\copy-workbench
python -m compileall -q -l .
python -m unittest discover -s tests

# 校验 Qwen Image 工作室代码、构建与测试
cd ..\qwen-image-studio
npm run check
npm run test:workspace
npm run test:image
npm run test:video
```

## 安全与隐私说明

本仓库仅包含纯源代码与配置模板，`.gitignore` 已默认屏蔽以下本地敏感与大体积目录：
- `.env`、`*.key`、`*.pem`、`*.local.json`、`cookies.txt`
- `apps/copy-workbench/data/`、`kb/`、`workspace/`、`assets/`（本地数据库、个人作品库与肖像/语音素材）
- `apps/qwen-image-studio/.data/`、`.run/`、`output/`、`deliverables/`（API 密钥缓存、生成图与视频产物）
- 所有模型权重与音视频大文件（`*.safetensors`、`*.gguf`、`*.mp4`、`*.wav`、`*.mp3`）

## License

MIT
