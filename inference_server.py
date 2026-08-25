#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
推理节点常驻服务：把 OpenClaw 故障分析机器人暴露为 HTTP API + Prometheus 指标。

  POST /analyze   {"phenomenon": "..."}  -> 标准化处置流程 runbook + 分析 JSON
  GET  /health    健康探活
  GET  /metrics   Prometheus 指标

供 KEC 推理节点容器化部署使用（见 Dockerfile）。
"""

import json
import logging
import os
import time

from flask import Flask, jsonify, request

import health_server
from openclaw_bot import KnowledgeBase, handle_fault
import glm_agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("inference_server")

app = Flask(__name__)

# 启动时一次性加载知识库
_kb: KnowledgeBase | None = None
_client: glm_agent.StarflowGLMClient | None = None


def _ensure_loaded():
    global _kb, _client
    if _kb is None:
        _kb = KnowledgeBase().load()
        _client = glm_agent.StarflowGLMClient()
        health_server.set_kb_entries(len(_kb.entries))
        # 启动时上报历史 Top3 准确率基线（来自 最终测试结果.json）
        try:
            with open("最终测试结果.json", "r", encoding="utf-8") as f:
                baseline = json.load(f)
            health_server.set_accuracy(float(baseline.get("best_overall", 0.0)) / 100.0)
        except Exception:
            pass
    return _kb, _client


@app.route("/health")
def health():
    return jsonify({"status": "ok", "node": "inference"})


@app.route("/analyze", methods=["POST"])
def analyze():
    body = request.get_json(silent=True) or {}
    phenomenon = (body.get("phenomenon") or "").strip()
    if not phenomenon:
        return jsonify({"error": "phenomenon required"}), 400
    kb, client = _ensure_loaded()
    t0 = time.time()
    result = handle_fault(phenomenon, kb, client=client)
    elapsed = time.time() - t0
    # 埋点
    health_server.record_ticket_processed()
    health_server.observe_glm_latency(elapsed)
    if result.get("top_cases"):
        health_server.record_kb_hit()
    logger.info("analyze done in %.2fs, matched=%s", elapsed,
                (result.get("round1") or {}).get("matched_case_id"))
    return jsonify({
        "runbook": result.get("runbook"),
        "analysis": {k: v for k, v in result.items() if k != "runbook"},
        "latency_seconds": elapsed,
    })


@app.route("/metrics")
def metrics():
    from flask import Response
    if health_server._PROM:
        from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)
    return health_server.metrics()


if __name__ == "__main__":
    _ensure_loaded()
    port = int(os.environ.get("INFERENCE_PORT", "9100"))
    logger.info("inference_server 监听 :%s", port)
    app.run(host="0.0.0.0", port=port, threaded=True)
