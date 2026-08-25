#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OpenClaw 故障分析机器人。

职责（对齐项目经历）：
  - 对接 Prometheus 采集到的核心运维指标告警 / 售后提交的故障现象；
  - 用 bge-small-zh-v1.5 在历史工单知识库中检索 Top3 相似故障案例；
  - 调用 glm_agent 多轮 Prompt 得到根因 / 解决方案 / 排查步骤；
  - 输出标准化故障处置流程，供 OpenClaw 平台直接派发执行。

依赖：sentence-transformers、numpy、requests（GLM 调用）、优化后的知识库 JSON
     （由 optimize_kb.py 产出，含 vector_enhancement 字段）。

环境变量：
  KB_FILE            优化后知识库 JSON 路径，默认 knowledge_base_optimized.json
  MODEL_CACHE_DIR    bge 模型缓存目录，默认 ./models
  RETRIEVE_TOPK      检索候选数，默认 3
"""

import json
import logging
import os
import sys
from typing import Optional

import numpy as np

import glm_agent
from glm_agent import analyze_fault

logger = logging.getLogger("openclaw_bot")

KB_FILE = os.environ.get("KB_FILE", "knowledge_base_optimized.json")
MODEL_CACHE_DIR = os.environ.get("MODEL_CACHE_DIR", "./models")
RETRIEVE_TOPK = int(os.environ.get("RETRIEVE_TOPK", "3"))
BGE_MODEL_NAME = "BAAI/bge-small-zh-v1.5"


class KnowledgeBase:
    """bge 本地向量知识库检索器。"""

    def __init__(self, kb_file: str = KB_FILE):
        self.entries: list[dict] = []
        self.embeddings: Optional[np.ndarray] = None
        self.model = None
        self.kb_file = kb_file

    def _doc_text(self, e: dict) -> str:
        """单条知识库的向量化文本：综合故障名/现象/关键字/向量增强字段。"""
        kw = e.get("keywords") or e.get("核心检索关键字") or []
        if isinstance(kw, str):
            kw = [kw]
        return " ".join(filter(None, [
            e.get("standard_name") or e.get("标准化故障名称", ""),
            e.get("fault_phenomenon") or e.get("完整故障现象", ""),
            " ".join(kw),
            e.get("vector_enhancement", ""),
            e.get("root_cause") or e.get("明确故障根因", ""),
        ]))

    def load(self):
        from sentence_transformers import SentenceTransformer
        with open(self.kb_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        # 兼容数组或 {entries:[...]} 两种结构
        if isinstance(data, dict) and "entries" in data:
            self.entries = data["entries"]
        elif isinstance(data, list):
            self.entries = data
        else:
            self.entries = list(data.values()) if isinstance(data, dict) else []
        logger.info("载入知识库 %d 条", len(self.entries))
        self.model = SentenceTransformer(BGE_MODEL_NAME, cache_folder=MODEL_CACHE_DIR)
        docs = [self._doc_text(e) for e in self.entries]
        self.embeddings = self.model.encode(docs, normalize_embeddings=True, show_progress_bar=False)
        self.embeddings = np.asarray(self.embeddings, dtype="float32")
        return self

    def retrieve(self, query: str, topk: int = RETRIEVE_TOPK) -> list[dict]:
        if self.embeddings is None or self.model is None:
            raise RuntimeError("知识库未加载，请先调用 load()")
        qv = self.model.encode([query], normalize_embeddings=True, show_progress_bar=False)
        qv = np.asarray(qv, dtype="float32")
        scores = (self.embeddings @ qv.T).ravel()  # 余弦相似度（已归一化）
        idx = np.argsort(-scores)[:topk]
        out = []
        for i in idx:
            e = dict(self.entries[i])
            e["score"] = float(scores[i])
            out.append(e)
        return out


# ============================== 标准化处置流程 ==============================

def build_runbook(analysis: dict) -> str:
    """把 GLM 分析结果渲染成 OpenClaw 可派发的标准化处置流程。"""
    r1 = analysis.get("round1") or {}
    r2 = analysis.get("round2") or {}
    top_cases = analysis.get("top_cases") or []
    offline = analysis.get("offline")

    lines = ["=" * 60, "OpenClaw 故障处置流程（标准化）", "=" * 60]
    lines.append(f"故障现象: {analysis.get('phenomenon','')}")
    lines.append(f"匹配案例: {r1.get('matched_case_id','未命中')}")
    lines.append(f"置信度: {r1.get('confidence','—')}")
    if offline:
        lines.append("[模式] 离线兜底（GLM 未在线，直接复用知识库 Top1 案例）")
    lines.append("")
    lines.append("【根因】")
    lines.append(r1.get("root_cause", "—"))
    lines.append("")
    lines.append("【解决方案】")
    lines.append(r1.get("solution", "—"))
    lines.append("")
    steps = r1.get("troubleshooting_steps") or []
    if steps:
        lines.append("【分步排查流程】")
        for i, s in enumerate(steps, 1):
            lines.append(f"  {i}. {s}")
        lines.append("")
    if r1.get("risk_notes"):
        lines.append("【风险与注意事项】")
        lines.append(r1["risk_notes"])
        lines.append("")
    top3 = r2.get("top3") or []
    if top3:
        lines.append("【Top3 候选根因（复核）】")
        for t in top3:
            lines.append(f"  #{t.get('rank')} {t.get('root_cause')}  "
                         f"(案例:{t.get('matched_case_id','-')}, 置信度:{t.get('confidence','-')})")
        lines.append("")
    lines.append("【检索来源（Top3 相似案例）】")
    for c in top_cases:
        lines.append(f"  - {c.get('standard_name','')} "
                     f"[{c.get('id','')}] 相似度={c.get('score',0):.3f}")
    return "\n".join(lines)


# ============================== 机器人入口 ==============================

def handle_fault(phenomenon: str, kb: KnowledgeBase,
                 client: glm_agent.StarflowGLMClient | None = None,
                 topk: int = RETRIEVE_TOPK) -> dict:
    """故障分析主入口：检索 → GLM 多轮分析 → 标准化 runbook。"""
    top_cases = kb.retrieve(phenomenon, topk=topk)
    analysis = analyze_fault(phenomenon, top_cases, client=client)
    analysis["runbook"] = build_runbook(analysis)
    return analysis


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(sys.argv) > 1:
        phenomenon = " ".join(sys.argv[1:])
    else:
        phenomenon = input("请输入故障现象: ").strip()
    if not phenomenon:
        print("未输入故障现象")
        return
    kb = KnowledgeBase().load()
    result = handle_fault(phenomenon, kb)
    print(result["runbook"])
    print("\n--- 原始分析 JSON ---")
    print(json.dumps({k: v for k, v in result.items() if k != "runbook"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
