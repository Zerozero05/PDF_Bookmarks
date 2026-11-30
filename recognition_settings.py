"""Application-wide recognition defaults and the on-demand settings view."""
import tkinter as tk
from tkinter import ttk
from functools import cached_property

from config_manager import save_config, settings_path
from vision_credentials import WindowsKey


LAYOUTS = {"自动": "auto", "单栏": "single", "双栏": "double"}
NUMBERING = {"章.节（1.1 标题）": "chapter_section", "每章节号（1. 标题）": "section",
             "保留识别编号": "preserve"}


def label_for(options, value):
    return next((label for label, code in options.items() if code == value), next(iter(options)))


class RecognitionPreferences:
    def __init__(self, settings, path=None):
        self.path = path
        self.layout = settings.get("recognition_layout", "auto")
        self.numbering = settings.get("recognition_numbering", "chapter_section")
        self.base = settings.get("vision_endpoint", "")
        self.model = settings.get("vision_model", "")
        self.remember = settings.get("vision_remember_key", False)
        self.session_key = ""

    @cached_property
    def vault(self):
        return WindowsKey(settings_path(self.path))

    def credentials(self):
        if self.remember and self.base and not self.session_key:
            from vision_review import chat_endpoint
            self.session_key = self.vault.read(chat_endpoint(self.base))
        return self.base, self.model, self.session_key

    def save(self, layout, numbering, service=None):
        if layout not in LAYOUTS.values() or numbering not in NUMBERING.values():
            raise ValueError("请选择有效的目录栏数和标题编号。")
        updates = {"recognition_layout": layout, "recognition_numbering": numbering}
        if service is None:
            save_config(updates, self.path)
        else:
            from vision_review import chat_endpoint
            base, model, key, remember = service
            endpoint = chat_endpoint(base) if base or model or key else ""
            if endpoint and not model:
                raise ValueError("请填写服务商提供的视觉模型名称。")
            if key and (not key.isascii() or not key.isprintable()):
                raise ValueError("API Key 包含无效字符。")
            if remember and not key:
                raise ValueError("请填写要记住的密钥，或取消勾选。")
            try:
                previous_endpoint = chat_endpoint(self.base) if self.remember and self.base else ""
            except ValueError:
                previous_endpoint = ""
            previous_key = self.vault.read(previous_endpoint) if previous_endpoint else ""
            updates.update(vision_endpoint=base, vision_model=model, vision_remember_key=remember)
            if remember:
                self.vault.write(endpoint, key)
            elif self.remember:
                self.vault.forget()
            try:
                save_config(updates, self.path)
            except OSError:
                if previous_key:
                    self.vault.write(previous_endpoint, previous_key)
                elif remember:
                    self.vault.forget()
                raise
            self.base, self.model, self.session_key, self.remember = service
        self.layout, self.numbering = layout, numbering

    def forget(self):
        if self.remember:
            self.vault.forget()
        self.session_key = ""
        self.remember = False
        save_config({"vision_remember_key": False}, self.path)


class SettingsPage(ttk.Frame):
    def __init__(self, parent, profile, on_finish, *, section="rules", continuing=False):
        super().__init__(parent, padding=(24, 16))
        self.profile, self.on_finish = profile, on_finish
        self.continuing = continuing
        body = ttk.Frame(self)
        body.pack(anchor="n", pady=(14, 0))
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="识别设置", style="SettingsTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.tabs = ttk.Notebook(body, style="SettingsPanel.TNotebook")
        self.tabs.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        rules = ttk.Frame(self.tabs, padding=(24, 20), style="Sheet.TFrame")
        service = ttk.Frame(self.tabs, padding=(24, 20), style="Sheet.TFrame")
        self.pages = {"rules": rules, "service": service}
        self.tabs.add(service, text="AI 服务")
        self.tabs.add(rules, text="目录规则")
        rules.columnconfigure(1, weight=1)
        ttk.Label(rules, text="新书的默认规则", style="PaperHeading.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.layout = tk.StringVar(self, label_for(LAYOUTS, profile.layout))
        self.numbering = tk.StringVar(self, label_for(NUMBERING, profile.numbering))
        for i, (name, variable, options) in enumerate((("目录栏数", self.layout, LAYOUTS),
                                                     ("标题编号", self.numbering, NUMBERING)), 1):
            ttk.Label(rules, text=name, style="PaperDetail.TLabel").grid(
                row=i, column=0, sticky="w", pady=7, padx=(0, 16))
            ttk.Combobox(rules, textvariable=variable, values=list(options), state="readonly", width=26,
                         style="Sheet.TCombobox").grid(
                row=i, column=1, sticky="ew")
        ttk.Label(rules, text="可在目录校对页为单本书调整。已有目录与草稿沿用原规则。",
                  style="PaperDetail.TLabel", wraplength=460).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.status = tk.StringVar(self)
        try:
            base, model, key = profile.credentials()
        except (ValueError, OSError):
            base, model, key = profile.base, profile.model, ""
            self.status.set("无法读取已保存的凭据。可以重新填写或点「忘记密钥」。")
        self.base, self.model, self.key = (tk.StringVar(self, value) for value in (base, model, key))
        self.remember = tk.BooleanVar(self, profile.remember)
        self.initial_service = self.service_values()
        service.columnconfigure(1, weight=1)
        ttk.Label(service, text="连接视觉模型", style="PaperHeading.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.service_fields = []
        for i, (label, variable) in enumerate((("HTTPS 服务地址", self.base), ("视觉模型名称", self.model), ("API Key", self.key)), 1):
            ttk.Label(service, text=label, style="PaperDetail.TLabel").grid(
                row=i, column=0, sticky="w", padx=(0, 16), pady=6)
            field = ttk.Entry(service, textvariable=variable, width=38, style="Sheet.TEntry",
                              show="•" if variable is self.key else "")
            field.grid(row=i, column=1, sticky="ew")
            self.service_fields.append(field)
        self.base_trace = self.base.trace_add("write", self._address_changed)
        ttk.Checkbutton(service, text="在此设备记住密钥（Windows 凭据管理器）", variable=self.remember,
                        style="Paper.TCheckbutton").grid(row=4, column=1, sticky="w")
        probe_actions = ttk.Frame(service, style="Sheet.TFrame")
        probe_actions.grid(row=5, column=1, sticky="w", pady=5)
        self.probe_button = ttk.Button(probe_actions, text="用示例图测试连接", command=self.test_service,
                                       style="Sheet.TButton")
        self.probe_button.pack(side="left")
        ttk.Button(probe_actions, text="忘记密钥", command=self.forget, style="Sheet.TButton").pack(side="left", padx=6)
        self._probe_cancel = self._probe_after = None
        ttk.Label(service, text="使用支持图像的 Chat Completions 接口。密钥默认仅在本次打开时有效。",
                  style="PaperDetail.TLabel", wraplength=460).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(body, textvariable=self.status, style="Muted.TLabel", wraplength=460).grid(
            row=2, column=0, sticky="ew", pady=(4, 0))
        actions = ttk.Frame(body)
        actions.grid(row=3, column=0, sticky="e", pady=(2, 0))
        self.save_button = ttk.Button(actions, text="保存并继续复核" if continuing else "保存并返回",
                                      style="Accent.TButton", command=self.apply)
        self.save_button.pack(side="right")
        ttk.Button(actions, text="取消", command=lambda: self.on_finish(False)).pack(side="right", padx=(0, 8))
        self._size_after = None
        self.tabs.bind("<<NotebookTabChanged>>", self._queue_fit)
        self.tabs.bind("<<ThemeChanged>>", self._queue_fit)
        self.tabs.bind("<Map>", self._queue_fit)
        self.tabs.select(self.pages[section])

    def _queue_fit(self, _event=None):
        if self._size_after is None:
            self._size_after = self.after_idle(self._fit_section)

    def _fit_section(self):
        self._size_after = None
        current = self.tabs.select()
        if current:
            self.tabs.configure(height=self.tabs.nametowidget(current).winfo_reqheight())

    def service_values(self):
        return self.base.get().strip(), self.model.get().strip(), self.key.get().strip(), self.remember.get()

    def test_service(self):
        from queue import Empty, Queue
        from threading import Event, Thread
        from vision_review import chat_endpoint, probe_service
        if self._probe_cancel is not None:
            return
        base, model, key, _ = self.service_values()
        try:
            chat_endpoint(base)
            if not model or not key or not key.isascii() or not key.isprintable():
                raise ValueError("请填写视觉模型和有效的 API Key。")
        except ValueError as error:
            self.status.set(str(error))
            return
        cancel = self._probe_cancel = Event()
        results = Queue(maxsize=1)
        self.probe_button.state(["disabled"])
        self.status.set("正在向所填服务发送一张内置目录示例图…")

        def work():
            try:
                message = probe_service(base, model, key, cancel)
            except ValueError as error:
                message = str(error)
            except Exception:
                message = "示例图测试未完成，请检查服务配置。"
            results.put(message)

        def poll():
            try:
                message = results.get_nowait()
            except Empty:
                self._probe_after = self.after(100, poll)
                return
            self._probe_after = self._probe_cancel = None
            self.probe_button.state(["!disabled"])
            self.status.set(message if (base, model, key) == self.service_values()[:3]
                            else "配置已变化，请用当前配置重新测试。")

        Thread(target=work, daemon=True, name="vision-sample").start()
        self._probe_after = self.after(100, poll)

    def _address_changed(self, *_):
        self.key.set("")
        self.remember.set(False)

    def forget(self):
        try:
            self.profile.forget()
        except OSError:
            self.status.set("忘记操作未能完整保存，请检查 Windows 凭据与设置目录后重试。")
            return
        self.key.set("")
        self.remember.set(False)
        self.initial_service = self.profile.base, self.profile.model, "", False
        self.status.set("已忘记此配置的密钥。")

    def apply(self):
        service = self.service_values()
        try:
            if self.continuing and not all(service[:3]):
                raise ValueError("继续复核前，请填写服务地址、模型和 API Key。")
            self.profile.save(LAYOUTS[self.layout.get()], NUMBERING[self.numbering.get()],
                              None if service == self.initial_service else service)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            if self.continuing or service != self.initial_service:
                self.tabs.select(self.pages["service"])
                if self.continuing:
                    missing = next((field for field, value in zip(self.service_fields, service[:3]) if not value), None)
                    if missing is not None:
                        missing.focus_set()
            return
        self.on_finish(True)

    def destroy(self):
        if self._probe_cancel is not None:
            self._probe_cancel.set()
        if self._probe_after is not None:
            self.after_cancel(self._probe_after)
        if self._size_after is not None:
            self.after_cancel(self._size_after)
        self.base.trace_remove("write", self.base_trace)
        self.key.set("")
        self.initial_service = None
        super().destroy()
        # Release Tk children and variables on the UI thread before a PDF worker runs GC.
        self.pages.clear()
        self.service_fields.clear()
        self.tabs = self.save_button = self.on_finish = None
        self.layout = self.numbering = self.base = self.model = self.key = self.remember = self.status = None


class SettingsHost:
    """Keep the work widgets alive while settings occupy the same window."""
    def __init__(self, parent, profile, on_saved):
        self.parent, self.profile, self.on_saved = parent, profile, on_saved
        self.notebook = parent if isinstance(parent, ttk.Notebook) else None
        self.page = self.resume = self.return_focus = self.return_page = None

    def open(self, section="service", resume=None):
        if self.page is None or self.notebook and self.notebook.select() != str(self.page):
            self.return_focus = self.parent.focus_get()
            self.return_page = self.notebook.select() if self.notebook else None
        self.resume = resume
        if self.page is None:
            self.page = SettingsPage(self.parent, self.profile, self.finish, section=section,
                                     continuing=resume is not None)
            if self.notebook:
                self.notebook.add(self.page, text="识别设置")
            else:
                self.page.place(relwidth=1, relheight=1)
        self.page.continuing = resume is not None
        self.page.save_button.configure(text="保存并继续复核" if resume else "保存并返回")
        self.page.tabs.select(self.page.pages[section])
        if self.notebook:
            self.notebook.select(self.page)
        self.page.lift()
        self.page.tabs.focus_set()

    def finish(self, saved):
        page, resume = self.page, self.resume
        self.page = self.resume = None
        if self.notebook:
            self.notebook.select(self.return_page)
            self.notebook.forget(page)
        page.destroy()
        if self.return_focus is not None and self.return_focus.winfo_exists():
            self.return_focus.focus_set()
        self.return_focus = None
        if saved:
            self.on_saved()
            if resume:
                resume()
