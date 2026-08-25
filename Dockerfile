# 推理节点（inference node）：bge 向量检索 + GLM-5.1 RAG + OpenClaw 故障分析机器人
# 职责：接收故障现象 → bge 检索 Top3 → GLM 多轮 Prompt 分析 → 标准化处置流程。
FROM python:3.10-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# bge 向量模型缓存目录（权重按 README 下载后挂载或预置）
RUN mkdir -p /app/models /app/audit_logs

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9100/health', timeout=3)" || exit 1

EXPOSE 9100

# 启动推理节点：OpenClaw 故障分析 HTTP 服务 + Prometheus 指标（9100）
CMD ["python", "inference_server.py"]
