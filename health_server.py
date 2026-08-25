#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
健康检查与可观测服务：Flask /health 探活 + Prometheus /metrics 指标采集。

对齐项目经历：
  - 对接 Prometheus 采集核心运维指标（工单处理量、检索准确率、GLM 调用延迟、根因匹配命中数等）；
  - /health 供 KEC 推理节点健康探活与容器编排重试判断。

依赖：flask；prometheus_client（可选，缺失时 /metrics 退化为纯文本自实现格式）。
"""

import logging
import os
import threading
import time
from typing import Optional

from flask import Flask, jsonify, Response

logger = logging.getLogger("health_server")

app = Flask(__name__)

# ============================== 指标注册 ==============================
try:
    from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
    _PROM = True
except ImportError:
    _PROM = False
    logger.warning("prometheus_client 未安装，/metrics 退化为纯文本格式")

if _PROM:
    TICKETS_PROCESSED = Counter("starflow_tickets_processed_total", "已处理工单总数")
    RETRIEVE_ACCURACY = Gauge("starflow_retrieve_top3_accuracy", "Top3 根因匹配准确率(0-1)")
    GLM_LATENCY = Histogram("starflow_glm_latency_seconds", "GLM-5.1 调用延迟(秒)",
                            buckets=(0.5, 1, 2, 5, 10, 20, 30))
    KB_HITS = Counter("starflow_kb_hits_total", "知识库命中次数")
    KB_ENTRIES = Gauge("starflow_kb_entries", "知识库条目数")
else:
    # 纯文本兜底计数器
    _counters = {"tickets_processed": 0, "kb_hits": 0}
    _gauges = {"retrieve_top3_accuracy": 0.0, "kb_entries": 0}


# ============================== 业务埋点接口 ==============================

def record_ticket_processed():
    if _PROM:
        TICKETS_PROCESSED.inc()
    else:
        _counters["tickets_processed"] += 1


def record_kb_hit():
    if _PROM:
        KB_HITS.inc()
    else:
        _counters["kb_hits"] += 1


def observe_glm_latency(seconds: float):
    if _PROM:
        GLM_LATENCY.observe(seconds)
    else:
        _gauges.setdefault("glm_latency_last", 0.0)
        _gauges["glm_latency_last"] = seconds


def set_accuracy(value: float):
    if _PROM:
        RETRIEVE_ACCURACY.set(value)
    else:
        _gauges["retrieve_top3_accuracy"] = value


def set_kb_entries(n: int):
    if _PROM:
        KB_ENTRIES.set(n)
    else:
        _gauges["kb_entries"] = n


# ============================== 路由 ==============================

@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "starflow-ops-agent", "ts": int(time.time())})


@app.route("/metrics")
def metrics():
    if _PROM:
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)
    # 纯文本 Prometheus 格式兜底
    lines = [
        "# HELP starflow_tickets_processed_total 已处理工单总数",
        "# TYPE starflow_tickets_processed_total counter",
        f"starflow_tickets_processed_total {_counters['tickets_processed']}",
        "# HELP starflow_kb_hits_total 知识库命中次数",
        "# TYPE starflow_kb_hits_total counter",
        f"starflow_kb_hits_total {_counters['kb_hits']}",
        "# HELP starflow_retrieve_top3_accuracy Top3根因匹配准确率",
        "# TYPE starflow_retrieve_top3_accuracy gauge",
        f"starflow_retrieve_top3_accuracy {_gauges['retrieve_top3_accuracy']}",
        "# HELP starflow_kb_entries 知识库条目数",
        "# TYPE starflow_kb_entries gauge",
        f"starflow_kb_entries {_gauges['kb_entries']}",
    ]
    return Response("\n".join(lines) + "\n", mimetype="text/plain; version=0.0.4")


def run(host: str = "0.0.0.0", port: int = 9100):
    """启动健康检查 / 指标服务。"""
    logger.info("health_server 监听 %s:%s (health=/health, metrics=/metrics)", host, port)
    app.run(host=host, port=port, threaded=True)


def run_in_thread(host: str = "0.0.0.0", port: int = 9100):
    t = threading.Thread(target=run, args=(host, port), daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    port = int(os.environ.get("METRICS_PORT", "9100"))
    run(port=port)
