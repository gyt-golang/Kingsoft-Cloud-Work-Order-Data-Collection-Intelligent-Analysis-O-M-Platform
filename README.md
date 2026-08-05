# TicketOps

> 工单运维平台 —— 从模拟人工到无人值守的自动化采集 · 定时同步 · 分类分析 · 知识库构建 端到端 DevOps 平台

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**TicketOps** = **Ticket**（工单）+ **Ops**（运维），以 *Ops 风格命名，直白表达"工单 × 运维自动化"的定位。

---

## 项目定位

**自动化运维 / DevOps 方向**。本项目是一个完整的运维自动化平台，核心解决"工单数据无人值守采集与持续同步"这一运维痛点，覆盖从数据采集、定时调度、远程传输、容错自愈到知识库构建的完整运维链路。

### 运维价值

| 运维痛点 | 解决方案 | 效果 |
|---------|---------|------|
| 人工巡检耗时易漏 | APScheduler 定时调度 + API 自动采集 | 无人值守，每日自动执行 |
| 登录态频繁失效 | 三级分层登录保活（Cookie→自动点击→录制重放） | 逐级降级，保证可用 |
| UI 不稳定导致采集失败 | 三代演进，从 Selenium UI 到纯 API 直连 | 稳定性从"能跑但不稳"到"纯后台长期运行" |
| 远程传输依赖桌面会话 | SSH/SFTP 稳定通道 + 自动建远程目录 | 摆脱桌面/分辨率依赖 |
| 数据重复/遗漏 | SQLite 幂等去重 + 水位式增量同步 | 不重不漏，可安全重复执行 |
| 故障无法自愈 | 失败重试 + 超时熔断 + 健康检查探活 | 瞬时故障自动恢复 |

---

## 三代演进（核心主线）

这是本项目最具工程价值的部分——把脆弱的"模拟人点 UI"链路，逐步替换为"API + SSH"直连链路：

```
v1  Selenium 模拟点击 UI     →  能跑但不稳，无法无人值守
         ↓
v2  Chrome CDP + 页面内 fetch  →  稳定性提升，仍依赖桌面会话
         ↓
v3  requests + Bearer Token    →  纯后台无人值守，长期稳定运行 ✅
    + SSH/SFTP 远程传输
```

**核心工程判断**：牺牲一点灵活性，换取无人值守的可靠性——"能跑"到"稳跑"。

---

## 系统架构

```
┌─────────────────────── 在线同步链路（无人值守主线）──────────────────────┐
│                                                                        │
│  工单系统 API ──Token──▶ 本地工单服务器 ──SQLite 幂等落库──┐           │
│                            │  整点对齐调度              │           │
│                            ▼                            │           │
│  推送系统 v3 ──APScheduler──▶ 时间窗计算 ──SSH/SFTP──▶ 远端服务器   │
│                            │  自动建远程目录              │           │
│                            ▼                            │           │
│  同步客户端 ──主动拉取──▶ 分批注入知识库 ──成功才推进水位┘           │
│                            │                                        │
│                            ▼                                        │
│            向量化入库 ──▶ 重启检索服务 ──▶ 智能问答                    │
│                                                                        │
│  ┌─ 容错自愈 ──────────────────────────────────────────┐              │
│  │  失败重试(3次) │ SQLite幂等 │ 水位回退 │ /health探活 │              │
│  └─────────────────────────────────────────────────────┘              │
│                                                                        │
│  ┌─ 登录保活（三级降级）───────────────────────────────┐              │
│  │  Cookie 复用 → 自动4步点击(pyautogui) → 录制重放(pynput) │          │
│  └─────────────────────────────────────────────────────┘              │
└────────────────────────────────────────────────────────────────────────┘

┌─────────────────────── 离线分析链路（沉淀产物）──────────────────────┐
│  GUI 采集工具(产品线大法) ──▶ 原始 JSON                               │
│        │                                                              │
│        ▼                                                              │
│  时间筛选 ──▶ JSON→XLSX ──▶ 4级分类(标题优先+向量融合)               │
│        │                                                              │
│        ▼                                                              │
│  Excel 分析报告(L2/L3)  +  BGE 向量知识库                             │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 核心运维能力

### 1. 无人值守定时调度

- **本地服务器**：守护线程"整点对齐"调度——任务完成后自动计算到下一整点的秒数并 sleep，零外部依赖，避免累计漂移
- **推送系统**：APScheduler cron 注册定时作业，后台线程运行，捕获信号优雅关闭
- **多模式启动**：`--once`（单次执行）/ `--test`（测试）/ `--daemon`（常驻+内置调度），可由任务计划程序调用
- **时间窗自动划分**：按推送时点自动计算取数范围，既不重复也不遗漏

### 2. 三级登录态保活

| 层级 | 策略 | 实现 |
|------|------|------|
| 一级 | Cookie 持久化复用 | CDP `Network.getAllCookies` 获取全域名 Cookie，注入后命中即跳过 |
| 二级 | 自动 4 步登录 | pyautogui 按预设坐标完成 SSO 授权，Chrome 调试端口 9222 复用登录态 |
| 三级 | 录制重放兜底 | pynput 录制一次人工登录（坐标+按键+时间戳），后续按间隔重放 |

### 3. 反锁屏与桌面保活

- `SetThreadExecutionState` 阻止系统休眠与屏幕关闭
- `keybd_event` F15 唤醒已休眠显示器
- 推送完成后恢复省电策略

### 4. 容错与故障自愈

- **失败重试**：API / SSH / 知识库注入均带重试（默认 3 次，间隔递增）
- **幂等去重**：SQLite `INSERT OR IGNORE`，任务可安全重复执行
- **水位回退**：全部批次成功才推进水位，失败保留旧水位下次重拉
- **超时与熔断**：统一超时控制 + 分页安全上限

### 5. 远程传输双通道

- **主通道**：paramiko SSH/SFTP，自动建远程目录，优先密钥认证
- **回退通道**：WPS 桌面自动化（EnumWindows + SetForegroundWindow + 剪贴板注入）
- **通道演进**：v3 主用 SSH，彻底摆脱桌面/分辨率依赖

### 6. 健康检查与可观测

- Flask `/health` 探活接口
- RotatingFileHandler 按 10MB 滚动、保留 5 份
- 日志分层：运行日志 / 全量日志 / 推送日志 / 同步日志各自独立
- 启动时自动检测并安装缺失依赖

---

## 技术栈

| 类别 | 技术 | 用途 |
|------|------|------|
| 开发语言 | Python 3 | 全部组件单一语言实现 |
| 定时调度 | APScheduler、自实现整点对齐循环 | cron 定时 + 守护线程 |
| 远程传输 | paramiko（SSH/SFTP） | 无人值守主通道 |
| 网络接口 | requests、Flask | API 调用 + 健康检查 |
| 浏览器自动化 | Selenium、Chrome DevTools Protocol | 登录态复用（v2） |
| 桌面 RPA | pyautogui、pynput、ctypes Win32 API | 自动登录 + 反锁屏 |
| 数据存储 | SQLite、pandas、openpyxl | 幂等落库 + 数据处理 |
| GUI 桌面 | customtkinter、PyInstaller | 采集工具 + 单文件 exe |
| 向量与检索 | BAAI/bge-small-zh-v1.5、NumPy | 知识库向量化 + 余弦检索 |
| 可观测性 | RotatingFileHandler、日志分层 | 滚动日志 + 分离排障 |

---

## 项目结构

```
├── wangluo.py              # 采集核心：产品线解析→工单分页→群聊更新→消息拉取
├── app.py                  # customtkinter GUI 桌面工具
├── add_robots.py           # 并发批量添加机器人（线程池 + 幂等）
├── optimize_kb.py          # 知识库向量语义优化（四步流水线）
├── webhook.py              # Webhook 机器人消息推送
├── build.bat               # PyInstaller 一键打包
├── 工单群聊抓取.spec        # PyInstaller spec 配置
├── 最终测试结果.json         # 知识库检索准确率测试结果
├── models/                 # BGE 向量模型配置（权重需单独下载）
│   └── models--BAAI--bge-small-zh-v1.5/
│       └── snapshots/.../
│           ├── config.json / tokenizer.json / vocab.txt
│           └── model.safetensors  ← 92MB，见下方下载说明
├── README.md
└── .gitignore
```

---

## 快速开始

### 1. 环境准备

```bash
python -m venv .venv
.venv\Scripts\activate       # Windows
pip install requests customtkinter darkdetect pyinstaller
pip install sentence-transformers numpy scikit-learn
pip install paramiko flask apscheduler
pip install openpyxl pandas selenium pyautogui pynput
```

### 2. 配置环境变量

```bash
# 工单系统 API（必需）
export TICKETHUB_API_BASE="https://your-ticket-system.example.com/api"
export TICKETHUB_TOKEN="your_bearer_token_here"

# 知识库优化（可选）
export KB_INPUT_FILE="knowledge_base_input.json"
export KB_OUTPUT_FILE="knowledge_base_optimized.json"

# Webhook 通知（可选）
export WPS_WEBHOOK_URL="your_webhook_url_here"
```

### 3. 运行采集工具

```bash
# GUI 模式
python app.py

# 或使用打包好的 exe
dist\工单群聊抓取.exe
```

### 4. 运行知识库优化

```bash
python optimize_kb.py
```

### 5. 打包为 exe

```bash
build.bat
```

### 6. BGE 模型权重下载

`model.safetensors`（92MB）因体积限制未包含在仓库中：

```python
from sentence_transformers import SentenceTransformer
model = SentenceTransformer('BAAI/bge-small-zh-v1.5', cache_folder='./models')
```

或从 [HuggingFace](https://huggingface.co/BAAI/bge-small-zh-v1.5) 手动下载，放入 `models/models--BAAI--bge-small-zh-v1.5/snapshots/<hash>/`。

---

## 知识库优化流水线

`optimize_kb.py` 基于 BGE 本地向量模型，执行四步优化，将检索准确率从 92.2% 提升至预估 ≥95.5%：

| 步骤 | 动作 | 贡献 |
|------|------|------|
| 语义去重 | 余弦相似度 ≥ 0.88 的条目合并，保留最新条目并合并独有信息 | +1% |
| 关键字重构 | 8 维度覆盖（产品/故障/报错/同义词/口语化/技术术语/环境/原始），7→16 个/条 | +2-3% |
| vector_enhancement | 生成五维语义浓缩字段，提升向量匹配精度 | +1-2% |
| 分类微调 | 向量聚类计算分类质心，修正分类偏差 | +0.5% |

---

## 关键技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 取数方式 | 直连 API | 稳定、可后台化，支撑无人值守 |
| 推送通道 | SSH/SFTP | 无 GUI 依赖、可远程 |
| 登录保活 | 分层降级 | Cookie→自动4步→录制重放，逐级兜底 |
| 同步方向 | 推送+拉取双向 | 规避内网不可达 |
| 去重策略 | DB 唯一约束 | 幂等下沉到存储层，最可靠 |
| 调度实现 | APScheduler + 整点对齐 | 精细 cron + 零依赖兜底 |
| 向量模型 | BGE 本地推理 | 不依赖外部 API，可离线运行 |

---

## 适配岗位

| 岗位 | 突出能力 | 项目证据 |
|------|---------|---------|
| **自动化运维 / DevOps（主匹配）** | 无人值守调度、登录保活、反锁屏、容错自愈、水位同步、远程传输 | v3 全链路自动化 |
| 运维开发 / SRE | 自动化脚本、健康检查、日志可观测、安全红线 | /health 探活、滚动日志 |
| RPA / 桌面自动化 | Selenium/CDP、pyautogui、pynput、Win32 API | 三级登录兜底、反锁屏 |
| Python 开发 | requests、APScheduler、paramiko、Flask、CLI | ~2200 行核心代码 |
| AI/LLM 应用（RAG） | BGE 向量化、向量知识库、Agent/skill | 四步优化、检索服务 |

---

## 许可证

MIT License. 本项目仅供学习参考。代码中所有 API 地址和 Token 已脱敏为环境变量占位符，请勿用于未授权的数据访问。
