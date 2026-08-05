import os
import sys
import queue
import threading

import customtkinter as ctk

import wangluo

APP_TITLE = "工单群聊消息抓取工具"
APP_SUBTITLE = "选择产品线与子产品线，一键拉取对应工单群的聊天消息并导出为 JSON"
PLACEHOLDER_LINE = "请选择产品线"
PLACEHOLDER_SUB = "请选择子产品线"
ALL_SUB = "全部（整条产品线）"

# 状态指示色
COLOR_READY = ("#5a6472", "#8b95a3")     # 就绪：灰
COLOR_RUNNING = "#d99020"               # 抓取中：橙
COLOR_STOPPING = "#3a6ea5"               # 停止中：蓝
COLOR_DONE = "#2e8b57"                   # 完成：绿
COLOR_STOPPED = "#3a6ea5"                # 已停止：蓝
COLOR_ERROR = "#c0392b"                  # 出错：红
COLOR_ACCENT = "#2e8b57"                 # 开始按钮：绿
COLOR_ACCENT_HOVER = "#246b44"
COLOR_STOP = "#c0392b"                    # 停止按钮：红
COLOR_STOP_HOVER = "#922b21"
COLOR_BAR = "#2e8b57"                     # 进度条

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")


def get_output_root():
    """稳定的输出目录：打包成 exe 时放在 exe 旁边，开发时放在脚本旁边。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "chat_messages")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("840x700")
        self.minsize(640, 560)

        self.result = None
        self.running = False
        self.log_queue = queue.Queue()
        self._stop = threading.Event()

        # 产品线树：{产品线名: [{"id","name"},...]}，启动时后台加载
        self.product_tree = {}

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._load_product_tree()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # 字体
        title_font = ctk.CTkFont(size=26, weight="bold")
        sub_font = ctk.CTkFont(size=13)
        field_font = ctk.CTkFont(size=15)
        menu_font = ctk.CTkFont(size=15)
        btn_font = ctk.CTkFont(size=16, weight="bold")
        small_btn_font = ctk.CTkFont(size=13)
        log_font = ctk.CTkFont(family="Consolas", size=12)
        status_font = ctk.CTkFont(size=13, weight="bold")
        count_font = ctk.CTkFont(size=12)

        # 主容器
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=24, pady=20)

        # ---- 头部 ----
        header = ctk.CTkFrame(container, fg_color="transparent")
        header.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(header, text="🛰", font=ctk.CTkFont(size=28)).pack(side="left", padx=(0, 10))
        title_wrap = ctk.CTkFrame(header, fg_color="transparent")
        title_wrap.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(title_wrap, text=APP_TITLE, font=title_font, anchor="w").pack(anchor="w")
        ctk.CTkLabel(title_wrap, text=APP_SUBTITLE, font=sub_font, anchor="w",
                      text_color=("gray40", "gray60")).pack(anchor="w")
        # 强调色分隔条
        ctk.CTkFrame(container, height=3, fg_color=COLOR_ACCENT, corner_radius=2).pack(fill="x", pady=(10, 16))

        # ---- 选择卡 ----
        sel_card = ctk.CTkFrame(container, corner_radius=14)
        sel_card.pack(fill="x", pady=(0, 14))
        sel_inner = ctk.CTkFrame(sel_card, fg_color="transparent")
        sel_inner.pack(fill="x", padx=18, pady=18)

        # 两列下拉
        cols = ctk.CTkFrame(sel_inner, fg_color="transparent")
        cols.pack(fill="x", pady=(0, 14))

        col1 = ctk.CTkFrame(cols, fg_color="transparent")
        col1.pack(side="left", padx=(0, 12), fill="x", expand=True)
        ctk.CTkLabel(col1, text="产品线", font=field_font, anchor="w").pack(anchor="w", padx=2, pady=(0, 6))
        self.product_line_menu = ctk.CTkOptionMenu(
            col1, height=40, font=menu_font, corner_radius=10,
            values=[PLACEHOLDER_LINE], command=self._on_product_line_change,
        )
        self.product_line_menu.pack(fill="x")
        self.product_line_menu.set(PLACEHOLDER_LINE)
        self.product_line_menu.configure(state="disabled")

        col2 = ctk.CTkFrame(cols, fg_color="transparent")
        col2.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(col2, text="子产品线", font=field_font, anchor="w").pack(anchor="w", padx=2, pady=(0, 6))
        self.sub_line_menu = ctk.CTkOptionMenu(
            col2, height=40, font=menu_font, corner_radius=10,
            values=[PLACEHOLDER_SUB], command=self._on_sub_line_change,
        )
        self.sub_line_menu.pack(fill="x")
        self.sub_line_menu.set(PLACEHOLDER_SUB)
        self.sub_line_menu.configure(state="disabled")

        # 大号 toggle 开始/停止按钮（居中）
        self.start_btn = ctk.CTkButton(
            sel_inner, text="开始抓取", height=44, font=btn_font, corner_radius=12,
            fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, command=self.start_click,
        )
        self.start_btn.pack(fill="x")
        self.start_btn.configure(state="disabled")

        # ---- 进度区 ----
        prog = ctk.CTkFrame(container, fg_color="transparent")
        prog.pack(fill="x", pady=(0, 10))
        self.progress_bar = ctk.CTkProgressBar(prog, progress_color=COLOR_BAR, height=10, corner_radius=5)
        self.progress_bar.set(0.0)
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.count_label = ctk.CTkLabel(prog, text="就绪", font=count_font, anchor="e", width=180)
        self.count_label.pack(side="left")

        # ---- 日志卡 ----
        log_card = ctk.CTkFrame(container, corner_radius=14)
        log_card.pack(fill="both", expand=True, pady=(0, 14))
        self.log_box = ctk.CTkTextbox(log_card, font=log_font, wrap="word", corner_radius=10)
        self.log_box.pack(fill="both", expand=True, padx=10, pady=10)

        # ---- 底部状态栏 + 操作按钮 ----
        bottom = ctk.CTkFrame(container, fg_color="transparent")
        bottom.pack(fill="x")
        self.status_label = ctk.CTkLabel(bottom, text="● 就绪", font=status_font, anchor="w",
                                         text_color=COLOR_READY)
        self.status_label.pack(side="left", fill="x", expand=True)
        self.open_dir_btn = ctk.CTkButton(
            bottom, text="打开输出目录", width=130, height=34, font=small_btn_font,
            corner_radius=10, fg_color=("gray75", "gray28"), hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray90"), command=self.open_output_dir,
        )
        self.open_dir_btn.pack(side="left", padx=(0, 10))
        self.open_file_btn = ctk.CTkButton(
            bottom, text="打开结果文件", width=130, height=34, font=small_btn_font,
            corner_radius=10, fg_color=("gray75", "gray28"), hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray90"), command=self.open_result_file, state="disabled",
        )
        self.open_file_btn.pack(side="left")

        self.set_status("就绪", COLOR_READY)
        self.append_log(f"提示：选择产品线与子产品线后点“开始抓取”，结果保存到：{get_output_root()}")
        self.append_log("产品线下拉选整条产品线；子产品线下拉可选具体子产品线或“全部（整条产品线）”。")
        self.append_log("文件名带所选名称标识，不同选择的结果不会互相覆盖。")

    # -------------------------------------------------------------- 状态指示
    def set_status(self, text, color):
        self.status_label.configure(text=f"● {text}", text_color=color)

    # -------------------------------------------------------------- 日志输出
    def append_log(self, msg):
        if not self.log_box.winfo_exists():
            return
        self.log_box.insert("end", str(msg) + "\n")
        self.log_box.see("end")

    # -------------------------------------------------------------- 取所选名称
    def get_selected_name(self):
        """返回当前要抓取的产品线/子产品线中文名。占位符或"全部"时用产品线名。"""
        line = self.product_line_menu.get()
        sub = self.sub_line_menu.get()
        if sub and sub not in (PLACEHOLDER_SUB, ALL_SUB):
            return sub
        return line

    # -------------------------------------------------------------- 开始/停止
    def start_click(self):
        if self.running:
            return
        if not self.product_tree:
            self.append_log("⚠️ 产品线列表尚未加载完成，请稍候。")
            return
        name = self.get_selected_name()
        if not name or name in (PLACEHOLDER_LINE, PLACEHOLDER_SUB):
            self.append_log("⚠️ 请先在下拉框选择产品线。")
            return

        # 清空旧日志、重置状态
        self.log_box.delete("1.0", "end")
        self.result = None
        self.open_file_btn.configure(state="disabled")
        self._stop.clear()
        self.set_running(True)
        self.set_status("抓取中…", COLOR_RUNNING)
        self.progress_bar.set(0.0)
        self.count_label.configure(text="准备中…")

        out_dir = get_output_root()
        self.append_log(f"🚀 启动抓取，产品线/子产品线：{name}")
        self.append_log(f"📁 输出目录：{out_dir}")

        t = threading.Thread(target=self._worker, args=(name, out_dir), daemon=True)
        t.start()
        self.after(100, self._drain)

    def stop_click(self):
        if not self.running:
            return
        self._stop.set()
        self.set_status("正在停止…", COLOR_STOPPING)
        self.append_log("⏹ 收到停止请求，将在当前群处理完后停止并保存已获取数据…")

    def _worker(self, name, out_dir):
        def log_sink(*args):
            self.log_queue.put(" ".join(str(a) for a in args))

        def on_progress(idx, total, success, fail):
            self.log_queue.put(("__PROG__", idx, total, success, fail))

        try:
            res = wangluo.run_pipeline(name, log=log_sink, output_dir=out_dir,
                                       stop_check=self._stop.is_set, on_progress=on_progress)
            self.log_queue.put(("__DONE__", res))
        except Exception as e:
            self.log_queue.put(("__ERROR__", repr(e)))

    def _drain(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                item = self.log_queue.get_nowait()
                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__DONE__":
                    self._on_done(item[1])
                    return
                if isinstance(item, tuple) and len(item) == 2 and item[0] == "__ERROR__":
                    self._on_error(item[1])
                    return
                if isinstance(item, tuple) and len(item) == 5 and item[0] == "__PROG__":
                    _, idx, total, s, f = item
                    self.progress_bar.set((idx / total) if total else 0)
                    self.count_label.configure(text=f"已处理 {idx}/{total} · 成功 {s} · 跳过 {f}")
                    continue
                self.append_log(item)
        except queue.Empty:
            pass
        if self.running:
            self.after(100, self._drain)

    def _on_done(self, res):
        self.result = res
        self.set_running(False)
        sc = res.get("success_count", 0)
        fc = res.get("fail_count", 0)
        op = res.get("output_path")
        total = res.get("group_count", 0)
        processed = res.get("processed", total)
        stopped = res.get("stopped", False)

        if stopped:
            self.set_status(f"已停止：成功 {sc} 跳过 {fc}", COLOR_STOPPED)
            self.progress_bar.set((processed / total) if total else 0)
            self.count_label.configure(text=f"已处理 {processed}/{total} · 成功 {sc} · 跳过 {fc}")
        else:
            self.set_status(f"完成：成功 {sc} 个，跳过 {fc} 个", COLOR_DONE)
            self.progress_bar.set(1.0 if total else 0)
            self.count_label.configure(text=f"完成 {total} 群 · 成功 {sc} · 跳过 {fc}")

        if op and os.path.exists(op):
            self.open_file_btn.configure(state="normal")

    def _on_error(self, errmsg):
        self.set_running(False)
        self.set_status("运行出错，请查看日志", COLOR_ERROR)
        self.count_label.configure(text="出错")
        self.append_log(f"\n❌ 发生错误：{errmsg}")

    # -------------------------------------------------------------- 状态切换
    def set_running(self, running):
        self.running = running
        if running:
            self.product_line_menu.configure(state="disabled")
            self.sub_line_menu.configure(state="disabled")
            self.start_btn.configure(text="停止抓取", fg_color=COLOR_STOP,
                                     hover_color=COLOR_STOP_HOVER, command=self.stop_click)
        else:
            self.start_btn.configure(text="开始抓取", fg_color=COLOR_ACCENT,
                                     hover_color=COLOR_ACCENT_HOVER, command=self.start_click)
            # 下拉恢复：产品线可选项恢复，子产品线仅当产品线已选时恢复
            self.product_line_menu.configure(state="normal")
            line = self.product_line_menu.get()
            if line and line != PLACEHOLDER_LINE and self.product_tree:
                self.sub_line_menu.configure(state="normal")
            else:
                self.sub_line_menu.configure(state="disabled")

    # -------------------------------------------------------------- 加载产品线树
    def _load_product_tree(self):
        def worker():
            try:
                tree = wangluo.get_product_line_tree(log=lambda *a: None)
                self.after(0, lambda: self._on_tree_loaded(tree))
            except Exception as e:
                self.after(0, lambda: self._on_tree_load_failed(e))
        threading.Thread(target=worker, daemon=True).start()

    def _on_tree_loaded(self, tree):
        self.product_tree = tree or {}
        if not self.product_tree:
            self._on_tree_load_failed("返回为空")
            return
        lines = sorted(self.product_tree.keys())
        self.product_line_menu.configure(values=lines)
        # 不设默认值，保留“请选择产品线”占位符
        self.product_line_menu.set(PLACEHOLDER_LINE)
        self.product_line_menu.configure(state="normal")
        self.start_btn.configure(state="normal")
        self.append_log(f"✅ 已加载 {len(lines)} 个产品线，请在下拉框选择。")

    def _on_tree_load_failed(self, err):
        self.append_log(f"❌ 加载产品线列表失败：{err}。请检查网络/Token后重启。")
        self.product_line_menu.configure(values=["加载失败"])
        self.product_line_menu.set("加载失败")

    # -------------------------------------------------------------- 级联
    def _on_product_line_change(self, choice):
        if choice in (PLACEHOLDER_LINE, "加载失败"):
            self.sub_line_menu.configure(values=[PLACEHOLDER_SUB])
            self.sub_line_menu.set(PLACEHOLDER_SUB)
            self.sub_line_menu.configure(state="disabled")
            return
        subs = [s["name"] for s in self.product_tree.get(choice, []) if s.get("name")]
        self.sub_line_menu.configure(values=[ALL_SUB] + subs)
        self.sub_line_menu.set(ALL_SUB)
        if not self.running:
            self.sub_line_menu.configure(state="normal")

    def _on_sub_line_change(self, choice):
        pass

    # -------------------------------------------------------------- 打开文件
    def open_output_dir(self):
        path = get_output_root()
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)
        except OSError as e:
            self.append_log(f"⚠️ 无法打开输出目录：{e}")

    def open_result_file(self):
        op = self.result.get("output_path") if self.result else None
        if not op or not os.path.exists(op):
            self.append_log("⚠️ 结果文件不存在")
            return
        try:
            os.startfile(op)
        except OSError as e:
            self.append_log(f"⚠️ 无法打开结果文件：{e}")

    # -------------------------------------------------------------- 关闭
    def _on_close(self):
        self.destroy()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
