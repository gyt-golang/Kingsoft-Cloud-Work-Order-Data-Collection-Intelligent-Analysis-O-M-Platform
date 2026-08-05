import os
import requests
import json

# ========== 你的webhook机器人地址 ==========
WEBHOOK_URL = os.environ.get("WPS_WEBHOOK_URL", "YOUR_WEBHOOK_URL_HERE")

# ========== 发文本消息 ==========
payload = {
    "msg_type": "text",
    "content": {
        "text": "🔔 工单派发机器人测试：你好，我上线了！"
    }
}

resp = requests.post(
    WEBHOOK_URL,
    headers={"Content-Type": "application/json"},
    json=payload,
    timeout=10
)

print(f"状态码: {resp.status_code}")
print(f"返回: {resp.text}")