import requests
import time
import json
import os
import sys

# 让控制台输出（含 emoji/中文）在 GBK 环境下也能正常编码，避免直接运行 wangluo.py 时
# 因 emoji 触发 UnicodeEncodeError。GUI 的 --windowed 打包模式下 stdout/stderr 为 None，会自动跳过。
for _stream in (sys.stdout, sys.stderr):
    try:
        if _stream is not None and getattr(_stream, "encoding", "") and _stream.encoding.lower() != "utf-8":
            _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ================== 配置区 ==================
BASE_URL = os.environ.get("TICKETHUB_API_BASE", "https://your-ticket-system.example.com/api")
TOKEN = os.environ.get("TICKETHUB_TOKEN", "YOUR_API_TOKEN_HERE")
DEFAULT_PRODUCT_LINE = os.environ.get("DEFAULT_PRODUCT_LINE", "")
PAGE_SIZE = 100
REQUEST_DELAY = 0.3
OUTPUT_DIR = "chat_messages"

# 重试与等待配置
RETRY_TIMES = 3          # GET消息最大重试次数
RETRY_WAIT = 1           # 重试等待秒数（实测 POST 已同步生成消息，重试几乎不触发）
UPDATE_WAIT = 0          # POST更新后等待秒数（实测 POST 返回前已同步完成，无需等待）
# ===========================================

HEADERS = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {TOKEN}",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": f"{BASE_URL.rsplit('/api', 1)[0]}/tickets/cases"
}

# 文件名中不允许出现的字符（Windows 非法字符 + 控制字符），统一替换为下划线
_FILENAME_INVALID = '<>:"/\\|?*' + "".join(chr(i) for i in range(32))
_FILENAME_TRANSLATE = str.maketrans({c: "_" for c in _FILENAME_INVALID})


def _sanitize_filename(name):
    """把关键词转成安全的文件名片段，移除 Windows 非法字符。"""
    safe = str(name).strip().translate(_FILENAME_TRANSLATE).strip().rstrip(".")
    return safe or "result"


def _interruptible_sleep(seconds, stop_check=None, interval=0.1):
    """可被 stop_check 中断的 sleep。stop_check() 为真时立即返回。"""
    if seconds <= 0:
        return
    if stop_check is None:
        time.sleep(seconds)
        return
    end = time.time() + seconds
    while True:
        if stop_check():
            return
        remaining = end - time.time()
        if remaining <= 0:
            return
        time.sleep(min(interval, remaining))


# 产品组列表缓存（/product-groups 一次拉取后复用）
_product_groups_cache = None


def get_product_groups(log=print):
    """获取全部产品组列表（GET /product-groups，无分页）。结果做模块级缓存。"""
    global _product_groups_cache
    if _product_groups_cache is not None:
        return _product_groups_cache
    log("📦 正在获取产品线列表（/product-groups）...")
    resp = requests.get(f"{BASE_URL}/product-groups", headers=HEADERS, timeout=15)
    resp.raise_for_status()
    data = resp.json().get("data", [])
    _product_groups_cache = data if isinstance(data, list) else []
    log(f"   共获取 {len(_product_groups_cache)} 个产品组")
    return _product_groups_cache


def get_product_line_tree(log=print):
    """
    返回产品线树：{产品线名(local_category_name): [{"id","name"}, ...]}，供 GUI 下拉选择用。
    local_category_name 对应网页上的产品线大类（云网络/容器/边缘计算/AI/数据库/大数据/计算/二线）。
    复用 get_product_groups() 缓存。按产品线名、子产品线名排序。
    """
    groups = get_product_groups(log=log)
    tree = {}
    for g in groups:
        cat = g.get("local_category_name")
        if not cat:
            continue
        tree.setdefault(cat, []).append({"id": g.get("id"), "name": g.get("name")})
    for cat in tree:
        tree[cat] = sorted(tree[cat], key=lambda x: (x["name"] or ""))
    return dict(sorted(tree.items()))


def resolve_product_group_ids(name, log=print):
    """
    把"产品线/子产品线中文名"解析成 product_group_ids 列表。按优先级取第一个非空结果：
      A) 精确匹配产品线（local_category_name）→ 该产品线下全部产品组 id
      B) 精确匹配子产品线（产品组 name）→ 该产品组 id
      C) 模糊包含（name 或 local_category_name 含输入，大小写不敏感）→ 命中产品组 id 并集
    返回 (ids:list[int], desc:str)；未命中时 ids 为空。
    """
    name = (name or "").strip()
    if not name:
        return [], "未输入名称"

    try:
        groups = get_product_groups(log=log)
    except requests.exceptions.RequestException as e:
        log(f"❌ 获取产品线列表失败: {e}")
        return [], f"获取产品线列表失败: {e}"

    # A：精确匹配产品线（大类 local_category_name）
    cat_match = [g for g in groups if g.get("local_category_name") == name]
    if cat_match:
        ids = sorted({g["id"] for g in cat_match if g.get("id") is not None})
        cats = sorted({g.get("local_category_name") for g in cat_match})
        return ids, f"产品线 {cats}，共 {len(ids)} 个产品组"

    # B：精确匹配子产品线（产品组名）
    name_match = [g for g in groups if g.get("name") == name]
    if name_match:
        ids = sorted({g["id"] for g in name_match if g.get("id") is not None})
        return ids, f"子产品线「{name}」，共 {len(ids)} 个产品组"

    # C：模糊包含（产品组名 或 产品线大类 local_category_name）
    low = name.lower()
    fuzzy = [g for g in groups
             if (g.get("name") and low in g.get("name", "").lower())
             or (g.get("local_category_name") and low in g.get("local_category_name", "").lower())]
    if fuzzy:
        ids = sorted({g["id"] for g in fuzzy if g.get("id") is not None})
        names = sorted({g.get("name") for g in fuzzy})[:10]
        suffix = " …" if len(fuzzy) > 10 else ""
        return ids, f"模糊匹配到 {len(fuzzy)} 个产品组：{names}{suffix}"

    # 未命中：给出可选产品线名提示
    cats = sorted({g.get("local_category_name") for g in groups if g.get("local_category_name")})
    log(f"⚠️ 未找到匹配的产品线/子产品线。可选产品线：{cats}")
    return [], "未匹配到任何产品线/子产品线"


def get_ticket_group_ids(product_group_ids, log=print, stop_check=None):
    """
    按 product_group_ids 分页 GET /tickets，提取每个工单的 wps_group_id（群聊ID），
    同时收集完整工单信息。
    wps_group_id 为空的工单（老工单无对应群）不进入 groups_map，但仍保留在 tickets 列表里。
    返回 (groups_map, total_tickets, tickets)：
      groups_map = {wps_group_id: {"ticket_count": int, "product_names": list}}
      tickets    = [完整工单 dict, ...]  # 每页工单原样累积
    """
    groups_map = {}
    tickets = []
    total_tickets = 0
    page = 1

    while True:
        scope = f"product_group_ids={product_group_ids}" if product_group_ids else "全量"
        log(f"🎫 正在获取工单列表第 {page} 页（{scope}）...")
        params = {"page": page, "page_size": PAGE_SIZE}
        if product_group_ids:  # 为空时不带该参数，即拉全量
            params["product_group_ids"] = product_group_ids
        try:
            resp = requests.get(f"{BASE_URL}/tickets", headers=HEADERS, params=params, timeout=15)
            resp.raise_for_status()
            data = resp.json().get("data", {})
            items = data.get("items", [])
            total = data.get("total", 0)

            if not items:
                break

            total_tickets = total
            for it in items:
                tickets.append(it)  # 收集完整工单信息
                wgid = it.get("wps_group_id")
                if not wgid:
                    continue
                pg_name = it.get("product_group_name")
                entry = groups_map.setdefault(str(wgid), {"ticket_count": 0, "product_names": []})
                entry["ticket_count"] += 1
                if pg_name and pg_name not in entry["product_names"]:
                    entry["product_names"].append(pg_name)

            log(f"   第 {page} 页 {len(items)} 个工单，累计 {len(groups_map)} 个唯一群聊ID")

            if len(items) < PAGE_SIZE:
                break

            if stop_check and stop_check():
                log("⏸ 获取工单列表时收到停止请求")
                break

            page += 1
            _interruptible_sleep(REQUEST_DELAY, stop_check)
        except requests.exceptions.RequestException as e:
            log(f"❌ 获取工单列表失败: {e}")
            break

    with_group = sum(v["ticket_count"] for v in groups_map.values())
    skipped = total_tickets - with_group
    log(f"✅ 工单总数 {total_tickets}，提取到 {len(groups_map)} 个唯一群聊ID，{skipped} 个工单无群聊已跳过")
    return groups_map, total_tickets, tickets

def update_group(group_id, log=print):
    """触发群聊消息更新（POST请求）"""
    try:
        resp = requests.post(
            f"{BASE_URL}/wps/groups/{group_id}/messages",
            headers=HEADERS,
            json={},  # 空JSON body
            timeout=10
        )
        resp.raise_for_status()
        log(f"  🔄 已触发群聊 {group_id} 更新")
        return True
    except requests.exceptions.RequestException as e:
        log(f"  ⚠️ 触发更新失败 {group_id}: {e}")
        return False

def add_robot(group_id, log=print, session=None):
    """给群聊添加机器人（POST /wps/chats/{id}/add_robot，空 body）。
    返回 (ok, code, msg)：ok=服务端返回 code==0（新增成功或"机器人已在群中"均算）。
    session：可选 requests.Session，用于复用连接（并发时显著提速）；为 None 则用 requests。
    """
    poster = session if session is not None else requests
    try:
        resp = poster.post(
            f"{BASE_URL}/wps/chats/{group_id}/add_robot",
            headers=HEADERS,
            json={},
            timeout=15
        )
        resp.raise_for_status()
        j = resp.json()
        code = j.get("code")
        msg = j.get("msg", "")
        ok = (code == 0)
        return ok, code, msg
    except requests.exceptions.RequestException as e:
        log(f"  ⚠️ 添加机器人失败 {group_id}: {e}")
        return False, None, f"请求异常: {e}"
    except (ValueError, AttributeError) as e:
        log(f"  ⚠️ 解析响应失败 {group_id}: {e}")
        return False, None, f"解析异常: {e}"

def get_group_messages_with_retry(group_id, log=print, stop_check=None):
    """
    获取指定群聊的所有消息（支持分页和重试）。stop_check 为真时尽快返回已获取内容。
    """
    all_messages = []
    page = 1

    while True:
        retry_count = 0
        items = None
        total = 0

        while retry_count < RETRY_TIMES:
            try:
                params = {"page": page, "page_size": PAGE_SIZE}
                resp = requests.get(f"{BASE_URL}/wps/groups/{group_id}/messages", headers=HEADERS, params=params, timeout=10)
                resp.raise_for_status()
                data = resp.json()

                messages_data = data.get('data', {}).get('messages')
                if messages_data is None:
                    log(f"  ⏳ 群聊 {group_id} 第 {page} 页数据尚未生成，等待 {RETRY_WAIT} 秒后重试 ({retry_count+1}/{RETRY_TIMES})")
                    _interruptible_sleep(RETRY_WAIT, stop_check)
                    if stop_check and stop_check():
                        return all_messages
                    retry_count += 1
                    continue

                items = messages_data.get('items', [])
                total = messages_data.get('total', 0)

                if page == 1 and not items and total == 0:
                    if retry_count < RETRY_TIMES - 1:
                        log(f"  ⏳ 群聊 {group_id} 第 {page} 页返回空消息，等待 {RETRY_WAIT} 秒后重试 ({retry_count+1}/{RETRY_TIMES})")
                        time.sleep(RETRY_WAIT)
                        retry_count += 1
                        continue
                    else:
                        log(f"  ⚠️ 群聊 {group_id} 多次重试后仍无消息，跳过")
                        return []
                else:
                    break

            except requests.exceptions.RequestException as e:
                log(f"  ❌ 请求失败: {e}，等待 {RETRY_WAIT} 秒后重试 ({retry_count+1}/{RETRY_TIMES})")
                _interruptible_sleep(RETRY_WAIT, stop_check)
                if stop_check and stop_check():
                    return all_messages
                retry_count += 1
                continue
            except (KeyError, AttributeError, TypeError) as e:
                log(f"  ⚠️ 解析数据异常: {e}，跳过该群聊")
                return []

        if items is None:
            log(f"  ⚠️ 群聊 {group_id} 获取失败，跳过")
            return []

        if not items:
            break

        all_messages.extend(items)
        log(f"  📨 群聊 {group_id} 第 {page} 页获取 {len(items)} 条（共 {total} 条）")

        if len(items) < PAGE_SIZE or len(all_messages) >= total:
            break

        if stop_check and stop_check():
            log(f"  ⏸ 群聊 {group_id} 已停止（已获取 {len(all_messages)} 条）")
            return all_messages

        page += 1
        _interruptible_sleep(REQUEST_DELAY, stop_check)

    return all_messages

def save_json_file(data, filename, output_dir=None, log=print, label="数据"):
    """通用保存：把 data 写成 JSON。返回保存的绝对路径。"""
    out_dir = output_dir if output_dir is not None else OUTPUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    filepath = os.path.abspath(os.path.join(out_dir, filename))
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log(f"💾 已保存{label}到 {filepath}，共 {len(data)} 条")
    return filepath


def save_all_messages(all_data, filename="all_messages.json", output_dir=None, log=print):
    """将所有群聊的消息数据保存为一个JSON文件。返回保存的绝对路径。"""
    return save_json_file(all_data, filename=filename, output_dir=output_dir, log=log, label="所有群聊消息")


def save_groups_to_file(groups, filename="groups_list.json", output_dir=None, log=print):
    """保存群聊列表（仅作为备份）。返回保存的绝对路径。"""
    return save_json_file(groups, filename=filename, output_dir=output_dir, log=log, label="群聊列表")

def run_pipeline(product_line, log=print, output_dir=None, stop_check=None, on_progress=None):
    """
    完整的三步抓取流程（产品线大法）：
      1) 把产品线/子产品线中文名解析成 product_group_ids → GET /tickets 提取每个工单的 wps_group_id（群聊ID）
      2) 对每个群ID POST 触发消息更新
      3) GET 拉取每个群的消息并保存为 JSON
    可在 GUI 工作线程中调用：异常会被捕获并记录，绝不调用 sys.exit。
    stop_check: 无参可调用，返回 True 时在当前群处理完后停止并保存已获取数据。
    on_progress: 可选回调 on_progress(idx, total, success, fail)，每群处理前调用。
    返回 dict: {all_data, output_path, groups_path, tickets_path, success_count, fail_count,
                group_count, product_line, total_tickets, processed, stopped}
    """
    result = {
        "all_data": [],
        "output_path": None,
        "groups_path": None,
        "tickets_path": None,
        "success_count": 0,
        "fail_count": 0,
        "group_count": 0,
        "product_line": product_line,
        "total_tickets": 0,
        "processed": 0,
        "stopped": False,
    }

    try:
        log("🚀 开始自动化爬取（产品线模式）...")

        # 用产品线名生成带标识的文件名，避免不同关键词的结果互相覆盖
        safe_kw = _sanitize_filename(product_line)

        # 第一步：解析产品线 → product_group_ids
        ids, desc = resolve_product_group_ids(product_line, log=log)
        log(f"📌 {desc}")
        if not ids:
            log("⚠️ 未解析到任何产品组，程序退出。")
            return result

        ids_str = ",".join(str(i) for i in ids)
        log(f"📋 product_group_ids = {ids_str}")

        # 第一步（续）：查工单，提取每个工单的 wps_group_id
        # 第一步（续）：查工单，提取每个工单的 wps_group_id（同时收集完整工单信息）
        groups_map, total_tickets, tickets = get_ticket_group_ids(ids_str, log=log, stop_check=stop_check)
        result["total_tickets"] = total_tickets
        if stop_check and stop_check():
            log("⏸ 查工单阶段已停止。")
            return result
        if not groups_map:
            log("⚠️ 这些产品组下没有提取到任何群聊ID，程序退出。")
            return result

        result["group_count"] = len(groups_map)

        # 保存完整工单信息为一个独立 JSON 文件
        tickets_path = save_json_file(
            tickets, filename=f"tickets_{safe_kw}.json", output_dir=output_dir, log=log, label="工单列表"
        )
        result["tickets_path"] = tickets_path

        # 保存要处理的群聊清单作为参考
        groups_list = [
            {"wps_group_id": wgid, "ticket_count": info["ticket_count"], "product_names": info["product_names"]}
            for wgid, info in groups_map.items()
        ]
        groups_path = save_groups_to_file(
            groups_list, filename=f"groups_list_{safe_kw}.json", output_dir=output_dir, log=log
        )
        result["groups_path"] = groups_path

        # 第二步 & 第三步：逐群 POST 更新 + GET 拉消息
        wps_ids = list(groups_map.keys())
        total = len(wps_ids)
        for idx, gid in enumerate(wps_ids, 1):
            # 停止检查：在处理新一群前生效
            if stop_check and stop_check():
                result["stopped"] = True
                log(f"\n⏸ 已停止：共处理 {result['processed']} 个群，保存已获取数据。")
                break

            # 进度回调
            if on_progress:
                try:
                    on_progress(idx, total, result["success_count"], result["fail_count"])
                except Exception:
                    pass

            log(f"\n📁 处理群聊ID: {gid}（{idx}/{total}）")

            # 第二步：触发更新（POST）。实测 POST 返回前服务端已同步生成消息，无需额外等待。
            update_group(gid, log=log)
            if UPDATE_WAIT > 0:
                log(f"  ⏳ 等待 {UPDATE_WAIT} 秒让数据同步...")
                _interruptible_sleep(UPDATE_WAIT, stop_check)
                if stop_check and stop_check():
                    result["stopped"] = True
                    log(f"\n⏸ 已停止：共处理 {result['processed']} 个群，保存已获取数据。")
                    break

            # 第三步：获取消息（GET，带重试）
            msgs = get_group_messages_with_retry(gid, log=log, stop_check=stop_check)

            # 记录结果，即使消息为空也记录（便于查看哪些群聊没有消息）
            result["all_data"].append({
                "group_id": gid,
                "group_name": "",
                "ticket_count": groups_map[gid]["ticket_count"],
                "product_names": groups_map[gid]["product_names"],
                "messages": msgs,
            })
            result["processed"] += 1

            if msgs:
                result["success_count"] += 1
                log(f"  ✅ 群聊 {gid} 获取到 {len(msgs)} 条消息")
            else:
                result["fail_count"] += 1
                log(f"  ⚠️ 群聊 {gid} 没有获取到消息（已跳过）")

            # GET 中途被停止：保存已获取内容
            if stop_check and stop_check():
                result["stopped"] = True
                log(f"\n⏸ 已停止：共处理 {result['processed']} 个群，保存已获取数据。")
                break

        # 保存所有数据到一个JSON文件
        output_path = save_all_messages(
            result["all_data"], filename=f"all_messages_{safe_kw}.json",
            output_dir=output_dir, log=log,
        )
        result["output_path"] = output_path

        if result["stopped"]:
            log(f"\n⏸ 已停止。共处理 {result['processed']}/{total} 个群，"
                f"成功 {result['success_count']}，无消息 {result['fail_count']}。已保存部分数据。")
        else:
            log(f"\n🎉 全部完成！工单 {total_tickets} 个，群聊 {total} 个，"
                f"成功获取 {result['success_count']} 个，无消息 {result['fail_count']} 个。")
    except Exception as e:
        log(f"❌ 运行过程中出现异常: {e}")

    return result


def main():
    """命令行入口：使用模块常量 DEFAULT_PRODUCT_LINE / OUTPUT_DIR 运行全流程。"""
    run_pipeline(DEFAULT_PRODUCT_LINE, log=print, output_dir=OUTPUT_DIR)

if __name__ == "__main__":
    main()
