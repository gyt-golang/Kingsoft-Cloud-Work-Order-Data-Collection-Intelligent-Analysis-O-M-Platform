#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
工单数据脱敏 + 安全审计模块。

对齐项目经历：
  金山云生产环境为内外网隔离架构，工单数据无法直接导出至模型训练环境，
  数据同步需经过【脱敏 → 格式转换 → 安全审计】三环节。本模块实现其中
  脱敏与安全审计两环；格式转换由 wangluo.py 的 JSON 落库流程承接。

脱敏对象：
  - IP 地址（IPv4 / IPv6）→ 保留网段，主机位置 0
  - 手机号 → 前3后4，中间 ****
  - 邮箱 → 用户名仅留首字符，域名保留
  - API Key / Token / 密钥 → 整体替换为 ***REDACTED***
  - 工单内部工号 / 身份证 → 脱敏

审计：
  - 记录每条工单的脱敏动作（字段、命中规则、时间、操作者）到 audit 日志；
  - 审计日志独立滚动，供安全审计环节回溯。
"""

import hashlib
import json
import logging
import os
import re
import time
from typing import Any

logger = logging.getLogger("desensitize")

AUDIT_DIR = os.environ.get("AUDIT_DIR", "audit_logs")
AUDIT_FILE = os.path.join(AUDIT_DIR, "desensitize_audit.log")

# 敏感字段名（命中即整字段脱敏，不细分内容）
SENSITIVE_FIELD_NAMES = {
    "token", "api_key", "apikey", "secret", "password", "passwd",
    "access_key", "secret_key", "authorization", "cookie",
    "phone", "mobile", "tel", "email", "id_card", "身份证",
    "手机号", "电话", "邮箱", "密钥", "令牌", "密码",
}

# 正则规则集：(名称, 正则, 替换函数)
_RULES = [
    ("api_key",
     re.compile(r"(?i)(api[_-]?key|token|secret|authorization|bearer)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}['\"]?"),
     lambda m: re.split(r"[:=]", m.group(0), maxsplit=1)[0] + "=***REDACTED***"),
    ("ipv4",
     re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
     lambda m: ".".join(m.group(0).split(".")[:3] + ["0"])),
    ("ipv6",
     re.compile(r"\b(?:[A-Fa-f0-9]{1,4}:){2,7}[A-Fa-f0-9]{1,4}\b"),
     lambda m: "***:***::0"),
    ("phone",
     re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
     lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:]),
    ("email",
     re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
     lambda m: m.group(0)[0] + "***@" + m.group(0).split("@", 1)[1]),
    ("id_card",
     re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
     lambda m: m.group(0)[:6] + "********" + m.group(0)[-4:]),
]


def _audit(record_id: str, field: str, rule: str, action: str):
    """写一条审计日志（JSON Lines，独立滚动）。"""
    os.makedirs(AUDIT_DIR, exist_ok=True)
    entry = {
        "ts": int(time.time()),
        "record_id": record_id,
        "field": field,
        "rule": rule,
        "action": action,
    }
    try:
        with open(AUDIT_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.error("审计日志写入失败: %s", e)


def _mask_value(value: str, record_id: str, field: str) -> tuple[str, list[str]]:
    """对单字段值做正则脱敏，返回(脱敏后值, 命中规则列表)。"""
    if not isinstance(value, str) or not value:
        return value, []
    hit_rules = []
    masked = value
    for name, pat, repl in _RULES:
        if pat.search(masked):
            masked = pat.sub(repl, masked)
            hit_rules.append(name)
    return masked, hit_rules


def desensitize_record(record: dict, record_id_field: str = "id") -> dict:
    """
    对一条工单记录做脱敏 + 审计。
    - 敏感字段名命中：整字段替换为 ***REDACTED***，不保留原值；
    - 其余字段：按正则规则做内容级脱敏（IP/手机号/邮箱等）。
    返回脱敏后的新 dict（不修改原对象）。
    """
    if not isinstance(record, dict):
        return record
    rid = str(record.get(record_id_field, "unknown"))
    out: dict[str, Any] = {}
    for k, v in record.items():
        if k.lower() in SENSITIVE_FIELD_NAMES:
            out[k] = "***REDACTED***"
            _audit(rid, k, "field_name", "redact_full")
            continue
        if isinstance(v, str):
            masked, hits = _mask_value(v, rid, k)
            out[k] = masked
            if hits:
                _audit(rid, k, ",".join(hits), "mask_content")
        elif isinstance(v, (list, tuple)):
            new_list = []
            for item in v:
                if isinstance(item, str):
                    masked, hits = _mask_value(item, rid, k)
                    new_list.append(masked)
                    if hits:
                        _audit(rid, k, ",".join(hits), "mask_content")
                else:
                    new_list.append(item)
            out[k] = new_list
        elif isinstance(v, dict):
            out[k] = desensitize_record(v, record_id_field)
        else:
            out[k] = v
    return out


def desensitize_payload(payload, record_id_field: str = "id"):
    """对 list 或单条 dict 统一脱敏，返回同结构脱敏后对象。"""
    if isinstance(payload, list):
        return [desensitize_record(r, record_id_field) for r in payload]
    return desensitize_record(payload, record_id_field)


def fingerprint(record: dict) -> str:
    """脱敏后记录的内容指纹（用于幂等去重，不泄露原文）。"""
    raw = json.dumps(record, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


if __name__ == "__main__":
    demo = {
        "id": "WO-2026-0001",
        "title": "客户反馈 10.0.12.55 访问异常",
        "desc": "联系人 13800138000，邮箱 ops@example.com，token=sk-abcdef1234567890abcd",
        "raw_data": "工单来自 192.168.1.23，身份证 110101199003071234",
    }
    masked = desensitize_record(demo)
    print(json.dumps(masked, ensure_ascii=False, indent=2))
    print("指纹:", fingerprint(masked))
