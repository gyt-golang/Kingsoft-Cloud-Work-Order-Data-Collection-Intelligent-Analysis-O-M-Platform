#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
星流平台 GLM-5.1 接入 + 多轮 Prompt + RAG 检索增强。

设计要点（对齐项目经历）：
  1. 通过星流平台 API 密钥接入 GLM-5.1（OpenAI 兼容的 /v1/chat/completions 协议）。
  2. 针对中文运维日志初始理解准确率不足 70% 的问题，设计多轮 Prompt 模板：
       - system：约束模型为"金山云运维故障分析专家"，强制优先匹配知识库相似案例；
       - round-1：给定故障现象 + 检索到的 Top-K 历史案例，要求输出结构化根因/解决方案/排查步骤；
       - round-2：自我校验轮，要求模型对照知识库案例复核根因，输出置信度与 Top3 候选。
  3. RAG：检索由 openclaw_bot.py 用 bge 完成，本模块只负责把检索结果编排进 Prompt 并调用 GLM。

环境变量：
  STARFLOW_API_BASE   星流平台 API 地址（如 https://starflow.example.com/v1）
  STARFLOW_API_KEY    星流平台 API 密钥（IAM 管控签发）
  GLM_MODEL           模型名，默认 glm-5.1
  GLM_TIMEOUT         单次调用超时秒数，默认 30
  GLM_MAX_TOKENS      补全最大 token，默认 1024
"""

import json
import logging
import os
from typing import Any

import requests

logger = logging.getLogger("glm_agent")

STARFLOW_API_BASE = os.environ.get("STARFLOW_API_BASE", "").rstrip("/")
STARFLOW_API_KEY = os.environ.get("STARFLOW_API_KEY", "")
GLM_MODEL = os.environ.get("GLM_MODEL", "glm-5.1")
GLM_TIMEOUT = int(os.environ.get("GLM_TIMEOUT", "30"))
GLM_MAX_TOKENS = int(os.environ.get("GLM_MAX_TOKENS", "1024"))
GLM_TEMPERATURE = float(os.environ.get("GLM_TEMPERATURE", "0.2"))  # 低温度保证根因匹配稳定


# ============================== Prompt 模板 ==============================

SYSTEM_PROMPT = """你是金山云售后运维故障分析专家，服务于星流训推平台运维机器人 OpenClaw。
你的核心职责是：对用户提交的故障现象，**优先从给定的历史工单知识库案例中匹配最相似故障**，并给出结构化的根因、可执行解决方案与分步排查流程。

硬性约束：
1. 必须优先依据【知识库案例】作答；仅当知识库中无相似案例时，才结合运维经验补充，并明确标注"知识库未命中，经验推断"。
2. 输出必须为严格 JSON，字段固定，禁止任何额外解释性文字。
3. 根因需可定位到具体组件/配置/资源维度（如安全组、EIP、KCE 实例、NAS 挂载、容器 OOM 等）。
4. 解决方案必须可执行，包含具体操作步骤，禁止笼统建议。
5. 中文运维术语需标准化（例如"防火墙"统一为"安全组"）。"""

ROUND1_USER_TMPL = """【故障现象】
{phenomenon}

【知识库 Top-{k} 相似案例】
{cases}

请基于上述案例匹配最相似故障，输出严格 JSON：
{{
  "matched_case_id": "命中的案例工单ID，无则填 null",
  "root_cause": "明确故障根因",
  "solution": "可执行解决方案（含操作步骤）",
  "troubleshooting_steps": ["步骤1", "步骤2"],
  "risk_notes": "风险与注意事项",
  "confidence": 0.0-1.0 的置信度
}}"""

ROUND2_USER_TMPL = """复核轮：请对照知识库案例重新校验你上一轮给出的根因。
1. 若根因与某案例一致，提升 confidence；
2. 给出 Top3 候选根因（按置信度降序），每个候选标注命中的 case_id；
3. 仅输出严格 JSON：
{{
  "top3": [
    {{"rank": 1, "root_cause": "...", "matched_case_id": "...", "confidence": 0.0}},
    {{"rank": 2, "root_cause": "...", "matched_case_id": "...", "confidence": 0.0}},
    {{"rank": 3, "root_cause": "...", "matched_case_id": "...", "confidence": 0.0}}
  ],
  "final_confidence": 0.0,
  "self_check": "校验说明"
}}"""


# ============================== GLM 客户端 ==============================

class StarflowGLMClient:
    """星流平台 GLM-5.1 客户端（OpenAI 兼容协议）。"""

    def __init__(self, api_base: str = STARFLOW_API_BASE, api_key: str = STARFLOW_API_KEY,
                 model: str = GLM_MODEL):
        self.api_base = api_base
        self.api_key = api_key
        self.model = model
        if not self.api_base or not self.api_key:
            logger.warning("星流平台 API 未配置（STARFLOW_API_BASE/STARFLOW_API_KEY），GLM 调用将走离线兜底。")

    @property
    def available(self) -> bool:
        return bool(self.api_base and self.api_key)

    def chat(self, messages: list[dict], **extra) -> str:
        """调用 /v1/chat/completions，返回助手回复文本。"""
        if not self.available:
            raise RuntimeError("星流平台 GLM 未配置，无法在线调用")
        url = f"{self.api_base}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": GLM_TEMPERATURE,
            "max_tokens": GLM_MAX_TOKENS,
            **extra,
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=GLM_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


# ============================== RAG 编排 ==============================

def format_cases_for_prompt(cases: list[dict]) -> str:
    """把 bge 检索到的 Top-K 案例编排成 Prompt 上下文。"""
    if not cases:
        return "（知识库未检索到相似案例）"
    blocks = []
    for i, c in enumerate(cases, 1):
        blocks.append(
            f"案例{i} [工单ID:{c.get('id','?')}] 相似度:{c.get('score','?')}\n"
            f"  故障名称: {c.get('standard_name','')}\n"
            f"  故障现象: {c.get('fault_phenomenon','')}\n"
            f"  根因: {c.get('root_cause','')}\n"
            f"  解决方案: {c.get('solution','')}\n"
            f"  分类: {c.get('category','')}"
        )
    return "\n".join(blocks)


def _safe_json_load(text: str) -> dict:
    """容错地从 GLM 输出中抽取 JSON（模型偶尔会包 ```json 代码块）。"""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except Exception:
                return {}
        return {}


def analyze_fault(phenomenon: str, top_cases: list[dict],
                  client: StarflowGLMClient | None = None) -> dict[str, Any]:
    """
    多轮 Prompt 分析故障：
      round-1：故障现象 + Top-K 案例 → 结构化根因/方案/步骤
      round-2：自我校验 → Top3 候选根因 + 置信度

    入参 top_cases 由 openclaw_bot.py 用 bge 检索并附带 score 后传入。
    返回 dict，含 round1 / round2 两轮结果；GLM 不可用时走离线兜底（直接回显 Top1 案例）。
    """
    client = client or StarflowGLMClient()
    cases_ctx = format_cases_for_prompt(top_cases)
    result: dict[str, Any] = {
        "phenomenon": phenomenon,
        "top_cases": top_cases,
        "round1": None,
        "round2": None,
        "offline": False,
    }

    if not client.available:
        # 离线兜底：直接以检索到的 Top1 案例作为匹配结果（知识库增强的最低保底）
        result["offline"] = True
        if top_cases:
            top = top_cases[0]
            result["round1"] = {
                "matched_case_id": top.get("id"),
                "root_cause": top.get("root_cause", ""),
                "solution": top.get("solution", ""),
                "troubleshooting_steps": top.get("troubleshooting_steps", []),
                "risk_notes": top.get("notes", ""),
                "confidence": float(top.get("score", 0.0)),
            }
        return result

    # round-1
    msgs = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": ROUND1_USER_TMPL.format(
            phenomenon=phenomenon, k=len(top_cases), cases=cases_ctx)},
    ]
    r1_text = client.chat(msgs)
    result["round1"] = _safe_json_load(r1_text)

    # round-2：自我校验，产出 Top3 候选根因（对齐"Top3 根因匹配准确率"指标）
    msgs.append({"role": "assistant", "content": r1_text})
    msgs.append({"role": "user", "content": ROUND2_USER_TMPL})
    r2_text = client.chat(msgs)
    result["round2"] = _safe_json_load(r2_text)
    return result


if __name__ == "__main__":
    # 自测：用一条示例故障现象 + 模拟检索案例
    demo_cases = [{
        "id": "WO-DEMO-001", "score": 0.91,
        "standard_name": "KCE 实例安全组未放行业务端口",
        "fault_phenomenon": "实例运行正常但业务端口不通",
        "root_cause": "安全组入方向未放行对应端口",
        "solution": "在安全组入方向规则中放行目标端口与来源IP",
        "category": "网络",
    }]
    phenomenon = "KCE 云服务器运行正常，但业务 8080 端口外部无法访问"
    out = analyze_fault(phenomenon, demo_cases)
    print(json.dumps(out, ensure_ascii=False, indent=2))
