# Zhihu-KB · 知乎本地知识库、AI 受控分类与 Google 风格伴读阅读器

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLite%20FTS5-009688)
![Frontend](https://img.shields.io/badge/Frontend-React%2018%20%2B%20TypeScript%20%2B%20M3-1A73E8)
![Privacy](https://img.shields.io/badge/Privacy-100%25%20Local--First-137333)
![License](https://img.shields.io/badge/License-MIT-5F6368)

一套 **100% 本地化部署** 的知乎收藏夹归档、科学 AI 再分类与沉浸式可视化伴读工具。

> **为什么做这个项目？**  
> 知乎收藏夹按线性时间从新到旧堆积，但人的回忆是非线性的——常常只记得某篇文章里的一个案例、一个公式或一句比喻，却怎么也想不起什么时候看过、收藏在哪个夹里。`Zhihu-KB` 将你的收藏完整离线归档到本地，用融合图书分类学与内容平台标签治理的**受控三层分面体系**防止标签膨胀，并提供毫秒级中英混合检索与单篇严格隔离的 DeepSeek 伴读体验。

---

## 功能全景与界面展示

### 1. 四层解耦架构全景
本地扫码增量同步 → 方案 A1 全局去重归档 → DeepSeek 受控三层分类 → Google M3 本地可视化伴读，所有隐私数据严格留在本机。

![四层解耦架构全景](docs/images/01_project_architecture.png)

### 2. 科学受控三层分面再分类（防标签膨胀 + 非线性记忆检索）
拒绝“让 AI 每篇自由打 Tag”带来的同义词分裂与碎片化灾难：采用**冷启动建表锁定 → 闭集两级领域 → 同义词归一 & 候选池满 3 篇转正 → 记忆锚点 + SQLite FTS5 秒搜**。

![科学受控三层分面再分类体系](docs/images/02_controlled_taxonomy_search.png)

### 3. Google Material Design 3 阅读工作台（`render/` 真实 UI）
顶部居中胶囊搜索栏支持中英文混合秒搜；左侧聚合 AI 受控两级领域树、高频 Topic 词云、内容分面与知乎原收藏夹；知识卡片直接展示一句话核心结论与记忆锚点。

![Google M3 阅读工作台与多维检索](docs/images/03_reader_workspace_overview.png)

### 4. 高保真离线阅读器 × DeepSeek 严格单篇隔离伴读（`render/` 真实 UI）
完整保留原文排版、本地高清图片（支持灯箱缩放）、离线 KaTeX 数学公式与代码高亮一键复制；支持正文**划词浮动“问 AI”**，右侧伴读抽屉强制绑定单篇 `article_uid`，支持同篇文章管理多组独立历史对话及 `deepseek-reasoner`（R1）思考链折叠展示。

![高保真原文阅读器与 DeepSeek 单篇伴读](docs/images/04_reader_article_ai_companion.png)

### 5. 三套阅读主题、自动目录大纲（TOC）与精细排版（`render/` 真实 UI）
支持**纯净亮白 / 护眼暖纸 / 柔和深色**三套 Material Design 3 主题、文章多级标题目录跳转、字号/行高/版心宽度/衬线体实时微调。

![三套阅读主题与排版体验](docs/images/05_reader_themes_ergonomics.png)

---

## 核心特性

- **持久化浏览器登录与安全增量同步**：复用本机已安装的 Chrome/Edge 完成扫码登录（零密码接触，会话仅存本地 `.auth/`）；首次全量同步支持逐页断点续传，后续同步启用「连续命中 5 条已知条目自动早停」，且本地**只增不删**（远端删文或取消收藏不影响本地归档）。
- **方案 A1 去重存储与高清图片本地化**：唯一文章实体存放在 `resource/_articles/<uid>/`（原始 HTML、Markdown 与本地 `assets/`），各收藏夹目录保留轻量 `index.json` 查询表；自动优先抓取高清原图、支持多候选降级回退，并将无法下载的图片精确归类为源站无效占位符、源站 404 或可重试网络故障。
- **DeepSeek 受控三层分面分类（`topic/`）**：采用「头 65% + 中 20% + 尾 15%」长文智能采样大幅节约 API Token；`topic/domains/*.json` 与 `topic/tags/*.json` 仅存轻量索引指针，不重复拷贝正文；配套 `zhihu topic audit` 与 `zhihu topic merge-tag` 标签治理工具。
- **SQLite FTS5 中英混合毫秒检索**：内置 CJK Bigram + 英文词混合分词与加权 BM25 排序（标题 ×10、标签与记忆锚点 ×8、一句话摘要 ×6、作者 ×4、正文 ×1），零外部数据库依赖，数千篇文章毫秒级响应。
- **单篇严格隔离的多会话 AI 伴读**：每篇文章的对话物理隔离存储于 `conversations/<article_uid>/<session_id>.json`，后端与存储层双重校验 `article_uid`，绝不跨文章混入上下文。

---

## 快速开始

### 环境要求

- **Python** `>= 3.10`（推荐使用 [`uv`](https://docs.astral.sh/uv/) 或 `venv`）
- **Node.js** `>= 18`（仅用于首次构建 `render/` 前端静态产物）
- **浏览器**：本机已安装 Google Chrome 或 Microsoft Edge（若无，可执行 `playwright install chromium`）
- **DeepSeek API Key**（可选：仅在使用 AI 再分类与伴读对话时需要；浏览、归档与全文检索完全离线免费）

### 第一步：安装后端依赖

```powershell
# 克隆并进入仓库目录
git clone https://github.com/RRRyan-sudo/Zhihu-KB.git zhihu-kb
cd zhihu-kb

# 创建虚拟环境并安装（以 Windows PowerShell 为例，推荐 uv）
uv venv .venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
```

<details>
<summary>macOS / Linux 或使用标准 venv + pip</summary>

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

</details>

### 第二步：构建本地阅读器前端（`render/`）

```powershell
cd render
npm install
npm run build
cd ..
```

> 构建完成后产物位于 `render/dist/`，此后运行 `zhihu serve` 会由 FastAPI 单命令直接托管，无需额外启动前端服务。

### 第三步：登录知乎并增量同步收藏夹

```powershell
# 1. 打开本地 Chrome 窗口扫码登录知乎（不接触密码，登录态仅存 .auth/）
zhihu login

# 2. 同步你的全部知乎收藏夹（自动下载原文与离线图片，支持断点续传与后续增量早停）
zhihu sync

# 3. 查看本地知识库健康度与图片诊断
zhihu status --show-failures

# 4. 如有个别因网络波动失败的图片，可随时一键补齐
zhihu repair-assets
```

### 第四步：配置 DeepSeek 并运行受控再分类（可选）

复制 `.env.example` 为 `.env`，填入你的 `DEEPSEEK_API_KEY`（也可以先跳过，启动阅读器后在右上角设置弹窗中填写）：

```powershell
# 阶段 1（二选一）：建立并锁定个人受控分类树 `topic/taxonomy.json`
zhihu topic bootstrap       # 推荐：扫描你的全部收藏，Map-Reduce 定制专属两级领域树
zhihu topic init-default    # 零 Token：直接使用预设的 10 大领域受控词表

# 阶段 2：增量闭集分类（建议先试跑 30 篇确认效果，满意后直接跑全量，支持断点续跑）
zhihu topic classify -n 30
zhihu topic classify

# 标签治理体检与近义标签合并
zhihu topic audit
zhihu topic merge-tag 旧标签 标准标签
```

### 第五步：启动 Google 风格本地阅读器

```powershell
zhihu serve
```

浏览器将自动打开 `http://127.0.0.1:8765`，即可开始毫秒级全文检索、离线精读与单篇隔离 AI 伴读。

---

## 常用 CLI 命令速查

| 命令 | 说明 |
| :--- | :--- |
| `zhihu login` | 打开本机可见浏览器扫码登录知乎，保存登录态至 `.auth/` |
| `zhihu whoami` | 验证本地保存的知乎登录态是否仍然有效 |
| `zhihu sync` | 增量同步收藏夹与离线图片（支持 `-c <ID>`、`--include-following`、`--force-full`） |
| `zhihu status [-f]` | 查看收藏夹进度、文章/图片统计与失败图片归因明细（无需联网） |
| `zhihu repair-assets` | 基于原 HTML 多候选链重新补齐可重试失败图片并更新离线文件 |
| `zhihu topic init-default` | 零 Token 生成预设 10 大领域受控分类树 `topic/taxonomy.json` |
| `zhihu topic bootstrap` | 调用 DeepSeek Map-Reduce 基于你的真实收藏定制专属分类树 |
| `zhihu topic classify [-n N]` | 基于锁定词表对未分类文章做闭集增量分类并生成 `topic/` 轻量索引 |
| `zhihu topic audit` | 体检分类覆盖率、过载子类、接近晋升的候选标签与疑似重复标签 |
| `zhihu topic merge-tag A B` | 将标签 `A` 折叠合并至标准标签 `B` 并写入同义词表防止复发 |
| `zhihu index` | 重建 SQLite FTS5 中英混合全文检索索引（`data/search.db`） |
| `zhihu serve` | 启动本地 FastAPI 服务与 Google M3 阅读器（默认 `127.0.0.1:8765`） |

---

## 项目目录结构

```text
zhihu-kb/
├── pyproject.toml              # Python 工程配置与 `zhihu` CLI 入口
├── .env.example                # 配置模板（真实 `.env` 已被 `.gitignore` 忽略）
├── .gitignore                  # 严格排除个人登录态、密钥、归档数据与对话记录
├── LICENSE                     # MIT 开源协议
├── docs/images/                # README 展示图片（100% 脱敏演示数据渲染）
├── src/zhihu_kb/               # 核心后端与采集源码
│   ├── cli.py                  # Typer + Rich 命令行入口
│   ├── config.py               # Pydantic Settings 配置管理
│   ├── models/                 # 文章、收藏夹、分类体系与对话数据模型
│   ├── scraper/                # 持久化浏览器登录、双策略采集、增量同步引擎
│   ├── storage/                # 方案 A1 存储、HTML/公式处理、图片本地化、FTS5 检索、单篇对话存储
│   ├── ai/                     # DeepSeek 异步客户端（结构化 JSON + SSE 流式 + R1 思考链）
│   ├── taxonomy/               # 受控三层分面分类引擎、同义词归一与标签治理
│   └── server/                 # FastAPI 本地 Web API 与前端静态托管
├── render/                     # Google Material Design 3 阅读器前端源码（React + TS + Vite）
│   └── src/components/         # 可复用可视化组件库（搜索栏、导航树、阅读器、AI 伴读抽屉等）
├── tests/                      # pytest 自动化测试套件（全离线可跑）
│
│   # 以下目录仅在用户本机运行时自动生成，绝不提交至代码仓库：
├── .auth/                      # [隐私] 本地浏览器会话上下文
├── resource/                   # [隐私] 知乎原文章实体 (_articles/) 与收藏夹查询表
├── topic/                      # [本地] 受控分类树 taxonomy.json 与 domains/、tags/ 轻量表
├── conversations/              # [隐私] 按 article_uid 隔离的 AI 多回合对话历史
└── data/                       # [本地] 可重建 SQLite FTS5 索引与阅读标星状态
```

---

## 隐私声明与免责说明

1. **严格本地优先（Local-First）**：本仓库不包含任何后端遥测或云同步逻辑。你的知乎 Cookie（`.auth/`）、DeepSeek API Key（`.env`）、收藏原文与图片（`resource/`）以及伴读对话（`conversations/`）均默认被 `.gitignore` 忽略，完全留在个人设备本地。
2. **合规使用**：本工具仅用于个人已收藏内容的本地备份、知识整理与离线阅读学习；请遵守知乎平台用户协议，尊重原创作者版权，切勿将归档内容用于未经授权的二次分发或商业用途，并请保持合理的默认请求间隔。

## 开发与测试

```powershell
# 运行全套后端单元测试与集成测试（完全离线，无需联网与真实账号）
pytest -v

# 阅读器前端热更新开发（同时需另起终端运行 `zhihu serve --no-browser`）
cd render
npm run dev
```

## License

本项目采用 [MIT License](LICENSE) 开源。
