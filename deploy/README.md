# 金山云基础设施与部署说明

本目录承载星流运维智能体在金山云生产环境的部署配置，对应项目经历中"基于金山云 KEC 云服务器规划管理节点与推理节点双节点架构，配置安全组规则、弹性公网 IP 与网络 ACL，完成星流平台 API 密钥申请与 IAM 权限管控"部分。

## 目录内容

| 文件 | 用途 |
|------|------|
| `kingcloud.tf` | Terraform 配置：VPC / 双子网 / 网络 ACL / 安全组 / EIP / KEC 双节点 |
| `iam-policy.json` | IAM 自定义策略：星流平台 GLM-5.1 调用权限、工单只读权限、KEC 实例管理权限、禁止外网导出原始工单 |

## 双节点架构

```
                 ┌─────────────── VPC: starflow-vpc (10.0.0.0/16) ───────────────┐
                 │                                                               │
   ┌─ 管理子网 10.0.1.0/24 ─┐                         ┌─ 推理子网 10.0.2.0/24 ─┐ │
   │                        │                         │                         │ │
   │  KEC: starflow-manage  │  --9100/内网-->         │  KEC: starflow-inference│ │
   │  · 工单采集(内网)       │ ─────────────────────▶  │  · bge 向量检索         │ │
   │  · 脱敏 + 安全审计      │                         │  · GLM-5.1 RAG 推理     │ │
   │  · 定时同步守护         │                         │  · OpenClaw 机器人      │ │
   │  EIP(出向访问工单API)   │                         │  /metrics :9100         │ │
   └────────────────────────┘                         └─────────────────────────┘ │
                 │                  网络 ACL 子网边界隔离                          │
                 └────── 安全组实例边界端口级管控 ──────────────────────────────────┘
```

## 部署步骤

1. **IAM 密钥申请**：在金山云 IAM 控制台创建子账号，绑定 `iam-policy.json` 中的策略，签发星流平台 API 密钥（AccessKey）。
2. **基础设施**：`terraform init && terraform apply` 创建 VPC / 子网 / 安全组 / 网络 ACL / EIP / KEC 实例。
3. **容器化部署**：两台 KEC 实例预装 Docker 后，分别在仓库目录执行：
   ```bash
   # 管理节点
   docker build -f Dockerfile.manager -t starflow-manage .
   docker run -d --env-file .env -p 9101:9101 starflow-manage

   # 推理节点
   docker build -f Dockerfile -t starflow-inference .
   docker run -d --env-file .env -p 9100:9100 starflow-inference
   ```
   或直接 `docker-compose up -d` 一键拉起双节点。
4. **Prometheus 采集**：将推理节点 `:9100/metrics` 接入 Prometheus 抓取任务。
