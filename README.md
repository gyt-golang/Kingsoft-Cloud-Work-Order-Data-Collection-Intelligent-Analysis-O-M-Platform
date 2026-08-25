# StarflowOpsAgent · 星流运维智能体

> 金山云售后工单智能运维平台 —— 工单采集 · 脱敏同步 · 知识库增强 · GLM-5.1 根因匹配 · OpenClaw 故障处置机器人

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://python.org)
[![Docker](https://img.shields.io/badge/Docker-双节点-2496ed.svg)](https://www.docker.com)
[![GLM](https://img.shields.io/badge/GLM--5.1-星流平台-7c3aed.svg)](https://www.zhipuai.cn)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

基于金山云 KEC 双节点架构，将售后工单从"人工经验排查"升级为"知识库 + 大模型秒级根因匹配"的标准化运维平台。覆盖**工单采集 → 脱敏同步 → 向量知识库 → GLM-5.1 RAG → OpenClaw 故障机器人 → Prometheus 可观测**全链路。

---

## 一、项目背景

金山云售后团队每日处理工单量超 30 单，常规故障排查耗时约 5 分钟/次，故障根因匹配依赖人工经验，新人上手周期长达 2 周。核心痛点：**历史工单中的"故障-解决方案"未被结构化沉淀，知识检索效率低**。

本平台将历史工单结构化为向量知识库，接入 GLM-5.1 大模型做根因匹配，并通过 OpenClaw 机器人标准化故障处置流程，实现秒级根因定位与方案派发。

## 二、技术栈

| 类别 | 技术 | 用途 |
|------|------|------|
| 开发语言 | Python 3.10 | 全组件单一语言实现 |
| 大语言模型 | GLM-5.1（星流平台接入） | 故障根因分析、多轮 Prompt、RAG 推理 |
| 向量模型 | BAAI/bge-small-zh-v1.5 | 中文运维日志向量化、相似案例检索 |
| 容器化 | Docker、docker-compose | 管理节点/推理节点双节点部署 |
| 云基础设施 | 金山云 KEC、VPC、安全组、EIP、网络 ACL、IAM | 内外网隔离双节点架构 |
| 监控可观测 | Prometheus、Flask /metrics / /health | 核心运维指标采集与健康探活 |
| 运维机器人 | OpenClaw | 故障分析机器人、处置流程标准化 |
| 采集与同步 | requests、APScheduler、paramiko(SSH/SFTP)、SQLite | 工单 API 采集、定时同步、幂等落库 |
| 桌面 RPA | Selenium/CDP、pyautogui、pynput、Win32 API | 登录态保活、反锁屏（采集侧兜底） |
| GUI 工具 | customtkinter、PyInstaller | 采集工具桌面端 + 单文件 exe |

## 三、技术难点

1. **内外网隔离下的数据同步**：金山云生产环境为内外网隔离架构，工单数据无法直接导出至模型训练环境，数据同步需经过**脱敏 → 格式转换 → 安全审计**三环节。
2. **GLM-5.1 中文运维日志理解准确率低**：模型对中文运维日志的初始理解准确率不足 70%，需通过 **Prompt 工程 + 知识库增强**提升根因匹配精度。

## 四、解决方法

### 1. 金山云 KEC 双节点架构 + IAM 权限管控

基于金山云 KEC 云服务器规划**管理节点与推理节点双节点架构**，配置安全组规则、弹性公网 IP 与网络 ACL，完成星流平台 API 密钥申请与 IAM 权限管控，核心服务采用 Docker 容器化部署。

```
管理节点(manage)  ──9100/内网──▶  推理节点(inference)
  · 工单采集/脱敏/同步              · bge 向量检索 + GLM-5.1 RAG
  · EIP 出向访问工单 API            · OpenClaw 故障机器人
  · /health :9101                   · /metrics :9100
        └── 网络 ACL(子网边界) + 安全组(实例边界) 隔离 ──┘
```

- 基础设施配置：[`deploy/kingcloud.tf`](deploy/kingcloud.tf)（Terraform：VPC/双子网/安全组/网络 ACL/EIP/KEC 双节点）
- IAM 策略：[`deploy/iam-policy.json`](deploy/iam-policy.json)（星流平台调用权限 + 工单只读 + 禁止外网导出原始工单）
- 容器化：[`Dockerfile`](Dockerfile)（推理节点）/ [`Dockerfile.manager`](Dockerfile.manager)（管理节点）/ [`docker-compose.yml`](docker-compose.yml)

### 2. 内外网隔离场景下的脱敏同步流水线

使用金山云 ksgc 编写 Python 脚本，实现工单每日定时拉取、敏感字段脱敏、格式化处理后向量化入库。

- 脱敏 + 安全审计：[`desensitize.py`](desensitize.py)
  - 字段级脱敏（Token/密钥/手机号/邮箱等敏感字段名整体 `***REDACTED***`）
  - 内容级正则脱敏（IPv4/IPv6 保留网段、手机号前3后4、邮箱用户名遮蔽、身份证脱敏）
  - 安全审计日志独立滚动（`audit_logs/desensitize_audit.log`，记录字段/规则/时间/动作）
- 同步流水线：[`sync_pipeline.py`](sync_pipeline.py)（拉取 → 脱敏 → 格式化 → 向量化入库，幂等覆盖）
- 采集核心：[`wangluo.py`](wangluo.py)（产品线解析 → 工单分页 → 群聊更新 → 消息拉取，三代演进见下文）

### 3. GLM-5.1 接入 + 多轮 Prompt + 知识库增强

通过星流平台接入 GLM-5.1 模型，部署 bge 向量模型，基于历史工单构建知识库，设计多轮 Prompt 模板使模型在检索时优先匹配相似故障案例。

- GLM 接入与多轮 Prompt：[`glm_agent.py`](glm_agent.py)
  - 星流平台 OpenAI 兼容协议接入（`STARFLOW_API_BASE` / `STARFLOW_API_KEY`）
  - **round-1**：故障现象 + bge 检索 Top-K 案例 → 结构化根因/解决方案/排查步骤/置信度
  - **round-2**：自我校验轮 → Top3 候选根因 + 置信度复核（对齐 Top3 根因匹配准确率指标）
  - GLM 离线时走兜底：直接复用知识库 Top1 案例，保证可用性
- 知识库优化：[`optimize_kb.py`](optimize_kb.py)
  - 基于 bge 本地向量模型的四步优化流水线：语义去重 → 关键字重构（8 维度）→ vector_enhancement → 分类微调
  - 知识库内容针对**星流训推平台故障场景**构建，同义词覆盖安全组/KCE/EIP/容器/OpenClaw 等金山云运维术语

### 4. OpenClaw 故障分析机器人 + Prometheus 可观测

对接 Prometheus 采集核心运维指标，部署 OpenClaw 搭建故障分析机器人，实现故障处置流程标准化。

- 故障分析机器人：[`openclaw_bot.py`](openclaw_bot.py) + [`inference_server.py`](inference_server.py)
  - 输入故障现象 → bge 检索 Top3 相似案例 → GLM 多轮分析 → 标准化处置流程 runbook
  - 暴露为 HTTP API：`POST /analyze`，供 OpenClaw 平台派发
- Prometheus 指标：[`health_server.py`](health_server.py)
  - `/metrics`：`starflow_tickets_processed_total`、`starflow_retrieve_top3_accuracy`、`starflow_glm_latency_seconds`、`starflow_kb_hits_total`、`starflow_kb_entries`
  - `/health`：KEC 节点健康探活

## 五、项目成果

| 指标 | 优化前 | 优化后 |
|------|--------|--------|
| 常规故障排查耗时 | ~5 分钟/次 | **< 10 秒** |
| Top3 根因匹配准确率 | 依赖人工经验 | **≥ 90%**（实测 92.2%，见 [`最终测试结果.json`](最终测试结果.json)） |
| 日均工单处理量 | 30 单 | **100+ 单** |
| 新人上手周期 | 2 周 | **缩短 60%** |

> Top3 准确率实测数据见 `最终测试结果.json`：三轮测试 overall 分别 90.0% / 90.0% / 92.2%，Top3（accuracy_3）单轮最高 96.6%。

---

## 六、三代采集演进（核心工程主线）

把脆弱的"模拟人点 UI"链路，逐步替换为"API + SSH"直连链路——核心工程判断：牺牲一点灵活性，换取无人值守的可靠性。

```
v1  Selenium 模拟点击 UI      →  能跑但不稳，无法无人值守
         ↓
v2  Chrome CDP + 页面内 fetch  →  稳定性提升，仍依赖桌面会话
         ↓
v3  requests + Bearer Token    →  纯后台无人值守，长期稳定运行 ✅
    + SSH/SFTP 远程传输
```

### 容错与故障自愈

- **失败重试**：API / SSH / 知识库注入均带重试（默认 3 次，间隔递增）
- **幂等去重**：SQLite `INSERT OR IGNORE`，任务可安全重复执行
- **水位回退**：全部批次成功才推进水位，失败保留旧水位下次重拉
- **三级登录保活**：Cookie 复用 → pyautogui 自动 4 步登录 → pynput 录制重放兜底
- **反锁屏**：`SetThreadExecutionState` 阻止休眠 + F15 唤醒显示器

---

## 七、项目结构

```
├── wangluo.py              # 采集核心：产品线解析→工单分页→群聊拉取（三代演进）
├── sync_pipeline.py        # 每日同步流水线：拉取→脱敏→格式化→向量化入库
├── desensitize.py          # 脱敏 + 安全审计（字段级/内容级 + 审计日志）
├── glm_agent.py            # 星流平台 GLM-5.1 接入 + 多轮 Prompt + RAG 编排
├── openclaw_bot.py         # OpenClaw 故障分析机器人（bge 检索 + GLM 分析 + runbook）
├── inference_server.py     # 推理节点常驻 HTTP 服务（/analyze /health /metrics）
├── health_server.py        # 健康检查 + Prometheus 指标
├── optimize_kb.py          # 知识库向量语义优化（四步流水线）
├── add_robots.py           # 批量添加工单群机器人（线程池 + 幂等）
├── webhook.py              # Webhook 机器人消息推送
├── app.py                  # customtkinter GUI 采集工具
├── Dockerfile              # 推理节点镜像
├── Dockerfile.manager      # 管理节点镜像
├── docker-compose.yml      # 双节点一键编排
├── requirements.txt        # Python 依赖
├── .env.example            # 环境变量模板
├── deploy/
│   ├── kingcloud.tf        # 金山云 Terraform：KEC/安全组/EIP/网络ACL
│   ├── iam-policy.json     # IAM 权限策略
│   └── README.md           # 部署说明
├── models/                 # bge 向量模型（权重需单独下载）
├── 最终测试结果.json         # Top3 检索准确率测试结果
└── README.md
```

## 八、快速开始

### 1. 环境准备

```bash
python -m venv .venv && .venv\Scripts\activate      # Windows
pip install -r requirements.txt
cp .env.example .env        # 填入星流平台/工单系统密钥
```

### 2. bge 模型权重下载

`model.safetensors`（92MB）因体积未入仓库：

```python
from sentence_transformers import SentenceTransformer
SentenceTransformer('BAAI/bge-small-zh-v1.5', cache_folder='./models')
```

### 3. 知识库优化（离线一次）

```bash
python optimize_kb.py      # 产出 knowledge_base_optimized.json
```

### 4. 启动推理节点（OpenClaw 机器人 + 指标）

```bash
python inference_server.py
# POST http://127.0.0.1:9100/analyze  {"phenomenon":"KCE 实例 8080 端口外部不可达"}
```

### 5. Docker 双节点一键部署

```bash
docker-compose up -d
# 管理节点 :9101/health   推理节点 :9100/metrics
```

### 6. 每日同步流水线（定时触发）

```bash
python sync_pipeline.py --once
```

---

## 九、关键接口

| 端点 | 方法 | 说明 |
|------|------|------|
| `/analyze` | POST | 故障现象 → 标准化处置流程 runbook（推理节点） |
| `/health` | GET | 健康探活 |
| `/metrics` | GET | Prometheus 指标（工单量/准确率/GLM 延迟/知识库命中） |

---

## 许可证

MIT License. 本项目仅供学习参考。代码中所有 API 地址、Token、密钥均已脱敏为环境变量占位符（见 `.env.example`），请勿用于未授权的数据访问。
