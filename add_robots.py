"""
批量给所有工单群添加机器人（一次性脚本任务，并发版）。

流程：
  1) GET /tickets 全量（约 6000+ 条）提取所有唯一 wps_group_id
  2) 并发（WORKERS 个线程，各自复用连接）对每个群 POST /wps/chats/{id}/add_robot（空 body）
     已加群服务端幂等返回"机器人已在群中"
  3) 保存报告 robot_report.json 与完整工单 tickets_全量.json

用法：
  .venv/Scripts/python.exe add_robots.py        # 全量并发执行
  Ctrl+C 中断也会等待进行中的请求完成并保存已处理部分。

报告口径：
  - already_in: code==0 且 msg 含"已在群中"
  - added:      code==0 且其它（新增成功等）
  - failed:     code!=0 或请求/解析异常
"""
import os
import sys
import threading
import signal
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

import wangluo

OUTPUT_DIR = "chat_messages"
WORKERS = 20            # 并发线程数；若服务端限流(429)出现失败增多，调小此值
ALREADY_KEYWORD = "已在群中"

# 线程本地 Session：每个工作线程复用自己的连接，避免每次请求都做 TLS 握手
_tls = threading.local()


def _get_session():
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        _tls.session = s
    return s


def _add_one(group_id):
    """工作线程入口：用线程本地 Session 调 add_robot，返回 (gid, ok, code, msg)。"""
    ok, code, msg = wangluo.add_robot(group_id, log=lambda *a: None, session=_get_session())
    return group_id, ok, code, msg


def run_add_robots(log=print, output_dir=None, stop_check=None, on_progress=None, workers=WORKERS):
    """全量拉工单 → 去重 wps_group_id → 并发 add_robot → 保存报告。返回报告 dict。"""
    out_dir = output_dir if output_dir is not None else OUTPUT_DIR
    report = {
        "total_tickets": 0,
        "unique_groups": 0,
        "added": 0,
        "already_in": 0,
        "failed": 0,
        "processed": 0,
        "stopped": False,
        "workers": workers,
        "items": [],
    }

    try:
        log(f"🤖 开始批量添加机器人（全量工单，并发 {workers} 线程）...")

        # 第一步：拉全量工单（串行，快）
        groups_map, total_tickets, tickets = wangluo.get_ticket_group_ids(
            None, log=log, stop_check=stop_check
        )
        report["total_tickets"] = total_tickets
        if stop_check and stop_check():
            log("⏸ 拉取工单阶段已停止。")
            report["stopped"] = True
            return report

        # 保存完整工单信息
        tickets_path = wangluo.save_json_file(
            tickets, filename="tickets_全量.json", output_dir=out_dir, log=log, label="完整工单列表"
        )

        wps_ids = list(groups_map.keys())
        report["unique_groups"] = len(wps_ids)
        log(f"📌 工单总数 {total_tickets}，唯一群聊ID {len(wps_ids)} 个")

        if not wps_ids:
            log("⚠️ 没有提取到任何群聊ID，结束。")
            return report

        # 第二步：并发添加机器人
        total = len(wps_ids)
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {ex.submit(_add_one, gid): gid for gid in wps_ids}
            try:
                for fut in as_completed(futures):
                    if stop_check and stop_check():
                        report["stopped"] = True
                        log("⏸ 已停止，等待进行中的请求完成并保存报告...")
                        for f in futures:
                            f.cancel()
                        break

                    gid = futures[fut]
                    try:
                        _, ok, code, msg = fut.result()
                    except Exception as e:
                        ok, code, msg = False, None, f"异常: {e}"

                    # 分类
                    if ok and ALREADY_KEYWORD in (msg or ""):
                        report["already_in"] += 1
                        tag = "已在群中"
                    elif ok:
                        report["added"] += 1
                        tag = "✅ 新增"
                    else:
                        report["failed"] += 1
                        tag = "❌ 失败"

                    report["items"].append({"group_id": gid, "code": code, "msg": msg, "ok": ok})
                    report["processed"] += 1
                    done += 1

                    if on_progress:
                        try:
                            on_progress(done, total, report["added"], report["already_in"], report["failed"])
                        except Exception:
                            pass

                    if done % 100 == 0 or done == total:
                        log(f"  进度 {done}/{total}（{done*100//total}%）| 新增 {report['added']} "
                            f"已在 {report['already_in']} 失败 {report['failed']}")
                    else:
                        log(f"  [{done}/{total}] 群 {gid} → {tag}（{msg}）")
            except KeyboardInterrupt:
                report["stopped"] = True
                for f in futures:
                    f.cancel()
            # with 块退出时 shutdown(wait=True)：已取消的不跑，进行中的跑完（很快）

        # 保存报告（无论是否停止）
        report_path = wangluo.save_json_file(
            report, filename="robot_report.json", output_dir=out_dir, log=log, label="机器人添加报告"
        )
        report["report_path"] = report_path
        report["tickets_path"] = tickets_path

        if report["stopped"]:
            log(f"\n⏸ 已停止。处理 {report['processed']}/{total} 群："
                f"新增 {report['added']}，已在 {report['already_in']}，失败 {report['failed']}。")
        else:
            log(f"\n🎉 完成！共 {total} 个群：新增 {report['added']}，已在 {report['already_in']}，失败 {report['failed']}。")
            log(f"💾 报告：{report_path}")
    except Exception as e:
        log(f"❌ 运行过程中出现异常: {e}")

    return report


def main():
    # Ctrl+C 优雅停止：设 stop flag，等当前进行中的请求完成后保存报告
    stop_event = threading.Event()

    def on_sigint(signum, frame):
        if not stop_event.is_set():
            print("\n⏹ 收到中断信号，等待进行中的请求完成后停止并保存报告（再按一次强制退出）...")
            stop_event.set()
        else:
            print("\n⏹ 强制退出。")
            os._exit(1)

    signal.signal(signal.SIGINT, on_sigint)

    run_add_robots(log=print, output_dir=OUTPUT_DIR, stop_check=stop_event.is_set)


if __name__ == "__main__":
    main()
