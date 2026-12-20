"""Application-wide recognition defaults and the on-demand settings view."""
import tkinter as tk
from tkinter import ttk
from functools import cached_property

from config_manager import DEFAULT_CONFIG, save_config, settings_path
from vision_credentials import WindowsKey


STYLES = {"保留原样式": "preserve", "一级加粗": "bold", "一级加粗 · 深蓝": "blue", "一级斜体": "italic"}
LAYOUTS = {"自动": "auto", "单栏": "single", "双栏": "double"}
VIEWS = {"详细表格": "table", "目录树": "tree"}
EXISTING_BOOKMARKS = {"跳过这本 PDF": "skip", "替换已有书签": "replace"}
NUMBERING = {"章.节（1.1 标题）": "chapter_section", "每章节号（1. 标题）": "section",
             "保留识别编号": "preserve"}


def label_for(options, value):
    return next((label for label, code in options.items() if code == value), next(iter(options)))


class RecognitionPreferences:
    def __init__(self, settings, path=None):
        self.path = path
        self.bookmark_style = settings.get("bookmark_style", "preserve")
        self.auto_body = settings.get("editor_auto_body", False)
        self.reduce_motion = settings.get("editor_reduce_motion", False)
        self.layout = settings.get("recognition_layout", "auto")
        self.open_bookmarks = settings.get("recognition_open_bookmarks", True)
        self.prioritize_issues = settings.get("ai_prioritize_issues", True)
        self.default_view = settings.get("editor_default_view", "table")
        self.numbering = settings.get("recognition_numbering", "chapter_section")
        self.auto_save = settings.get("editor_auto_save", True)
        self.confirm_multi_delete = settings.get("editor_confirm_multi_delete", True)
        self.require_confirmation = settings.get("editor_require_confirmation", False)
        self.write_defaults = {key: settings.get(key, DEFAULT_CONFIG[key])
                               for key in ("existing", "backup", "clear_cache")}
        self.base = settings.get("vision_endpoint", "")
        self.model = settings.get("vision_model", "")
        self.remember = settings.get("vision_remember_key", False)
        self.session_key = ""
        self._key_endpoint = ""

    @cached_property
    def vault(self):
        return WindowsKey(settings_path(self.path))

    def credentials(self):
        if self.remember or self.session_key:
            from vision_review import chat_endpoint
            endpoint = chat_endpoint(self.base) if self.base else ""
            if self._key_endpoint != endpoint:
                self.session_key = ""
                self._key_endpoint = endpoint
            if self.remember and endpoint and not self.session_key:
                self.session_key = self.vault.read(endpoint)
        return self.base, self.model, self.session_key

    def save(self, layout, numbering, service=None, *, auto_save=None, confirm_multi_delete=None,
             open_bookmarks=None, default_view=None, prioritize_issues=None, require_confirmation=None,
             write_defaults=None, bookmark_style=None, auto_body=None, reduce_motion=None):
        if layout not in LAYOUTS.values() or numbering not in NUMBERING.values():
            raise ValueError("请选择有效的目录栏数和标题编号。")
        updates = {"recognition_layout": layout, "recognition_numbering": numbering}
        if bookmark_style is not None:
            if bookmark_style not in STYLES.values():
                raise ValueError("请选择有效的书签样式。")
            updates["bookmark_style"] = bookmark_style
        if auto_body is not None:
            updates["editor_auto_body"] = auto_body
        if reduce_motion is not None:
            updates["editor_reduce_motion"] = reduce_motion
        if default_view is not None:
            if default_view not in VIEWS.values():
                raise ValueError("请选择有效的目录视图。")
            updates["editor_default_view"] = default_view
        if open_bookmarks is not None:
            updates["recognition_open_bookmarks"] = open_bookmarks
        if prioritize_issues is not None:
            updates["ai_prioritize_issues"] = prioritize_issues
        if auto_save is not None:
            updates["editor_auto_save"] = auto_save
        if confirm_multi_delete is not None:
            updates["editor_confirm_multi_delete"] = confirm_multi_delete
        if require_confirmation is not None:
            updates["editor_require_confirmation"] = require_confirmation
        if write_defaults is not None:
            updates.update({key: write_defaults[key] for key in self.write_defaults})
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
            self._key_endpoint = endpoint
        self.bookmark_style = updates.get("bookmark_style", self.bookmark_style)
        self.auto_body = updates.get("editor_auto_body", self.auto_body)
        self.reduce_motion = updates.get("editor_reduce_motion", self.reduce_motion)
        self.layout, self.numbering = layout, numbering
        if write_defaults is not None:
            self.write_defaults.update(write_defaults)
        if default_view is not None:
            self.default_view = default_view
        if open_bookmarks is not None:
            self.open_bookmarks = open_bookmarks
        if prioritize_issues is not None:
            self.prioritize_issues = prioritize_issues
        if auto_save is not None:
            self.auto_save = auto_save
        if confirm_multi_delete is not None:
            self.confirm_multi_delete = confirm_multi_delete
        if require_confirmation is not None:
            self.require_confirmation = require_confirmation

    def forget(self):
        if self.remember:
            self.vault.forget()
        self.session_key = ""
        self._key_endpoint = ""
        self.remember = False
        save_config({"vision_remember_key": False}, self.path)


class SettingsPage(ttk.Frame):
    def __init__(self, parent, profile, on_finish, *, section="rules", continuing=False):
        super().__init__(parent, padding=(24, 16))
        self.profile, self.on_finish = profile, on_finish
        self.continuing = continuing
        self.body = body = ttk.Frame(self)
        body.place(relx=.5, anchor="n", y=10)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="工作台设置", style="SettingsTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(8, 0))
        self.tabs = ttk.Notebook(body, style="SettingsPanel.TNotebook", padding=0)
        self.tabs.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        rules = ttk.Frame(self.tabs, padding=(20, 16), style="Sheet.TFrame")
        service = ttk.Frame(self.tabs, padding=(20, 16), style="Sheet.TFrame")
        writing = ttk.Frame(self.tabs, padding=(20, 16), style="Sheet.TFrame")
        workspace = ttk.Frame(self.tabs, padding=(20, 16), style="Sheet.TFrame")
        self.pages = {"rules": rules, "service": service, "writing": writing, "workspace": workspace}
        self.tabs.add(service, text="AI 服务")
        self.tabs.add(rules, text="目录规则")
        self.tabs.add(writing, text="书签写入")
        self.tabs.add(workspace, text="工作台")
        self.labels, self.notes = [], {}
        for pane, caption in ((service, "连接视觉模型"), (rules, "新书的默认规则"), (writing, "PDF 写入默认值"),
                              (workspace, "工作台偏好")):
            pane.columnconfigure(1, weight=1)
            ttk.Label(pane, text=caption, style="PaperHeading.TLabel").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        self.layout = tk.StringVar(self, label_for(LAYOUTS, profile.layout))
        self.numbering = tk.StringVar(self, label_for(NUMBERING, profile.numbering))
        self.default_view = tk.StringVar(self, label_for(VIEWS, profile.default_view))
        self.open_bookmarks = tk.BooleanVar(self, profile.open_bookmarks)
        self.prioritize_issues = tk.BooleanVar(self, profile.prioritize_issues)
        for i, (name, variable, options) in enumerate((("目录栏数", self.layout, LAYOUTS),
                                                     ("标题编号", self.numbering, NUMBERING),
                                                     ("默认视图", self.default_view, VIEWS)), 1):
            pane = workspace if variable is self.default_view else rules
            field = ttk.Combobox(pane, textvariable=variable, values=list(options), state="readonly",
                                 width=20, style="Sheet.TCombobox")
            self._field(pane, 1 if pane is workspace else i, name, field)
        self.auto_save = tk.BooleanVar(self, profile.auto_save)
        self.confirm_multi_delete = tk.BooleanVar(self, profile.confirm_multi_delete)
        self.require_confirmation = tk.BooleanVar(self, profile.require_confirmation)
        ttk.Label(rules, text="校对习惯", style="PaperHeading.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(16, 4))
        for row, (caption, variable) in enumerate((("打开 PDF 时优先校对已有书签", self.open_bookmarks),
                                                    ("AI 校对优先选有疑点的目录页", self.prioritize_issues),
                                                    ("编辑时自动暂存草稿", self.auto_save),
                                                    ("保存 JSON 或写入 PDF 前须逐项确认", self.require_confirmation),
                                                    ("删除多个目录项前询问", self.confirm_multi_delete)), 6):
            ttk.Checkbutton(rules, text=caption, variable=variable, style="Paper.TCheckbutton").grid(
                row=row, column=1, sticky="w", pady=3)
        self.initial_write = dict(profile.write_defaults)
        self.existing_policy = tk.StringVar(self, label_for(EXISTING_BOOKMARKS, self.initial_write["existing"]))
        self.write_backup = tk.BooleanVar(self, self.initial_write["backup"])
        self.write_cache = tk.BooleanVar(self, self.initial_write["clear_cache"])
        self._field(writing, 1, "已有书签", ttk.Combobox(
            writing, textvariable=self.existing_policy, values=list(EXISTING_BOOKMARKS),
            state="readonly", width=18, style="Sheet.TCombobox"))
        self._field(writing, 2, "写入前", ttk.Checkbutton(
            writing, text="备份原 PDF", variable=self.write_backup, style="Paper.TCheckbutton"))
        self._field(writing, 3, "写入成功后", ttk.Checkbutton(
            writing, text="清理茉莉花缓存（须先退出 Zotero）", variable=self.write_cache, style="Paper.TCheckbutton"))
        self.bookmark_style = tk.StringVar(self, label_for(STYLES, profile.bookmark_style))
        self._field(writing, 4, "书签样式", ttk.Combobox(
            writing, textvariable=self.bookmark_style, values=list(STYLES), state="readonly",
            width=18, style="Sheet.TCombobox"))
        self.auto_body = tk.BooleanVar(self, profile.auto_body)
        self.reduce_motion = tk.BooleanVar(self, profile.reduce_motion)
        ttk.Checkbutton(workspace, text="未找到目录页时尝试提取正文标题", variable=self.auto_body,
                        style="Paper.TCheckbutton").grid(row=2, column=1, sticky="w", pady=3)
        ttk.Checkbutton(workspace, text="减少界面动画", variable=self.reduce_motion,
                        style="Paper.TCheckbutton").grid(row=3, column=1, sticky="w", pady=3)
        self._settings_error = ""
        self.status = tk.StringVar(self)
        try:
            base, model, key = profile.credentials()
        except (ValueError, OSError):
            base, model, key = profile.base, profile.model, ""
            self.status.set("无法读取已保存的凭据。可以重新填写或点「忘记密钥」。")
        self.base, self.model, self.key = (tk.StringVar(self, value) for value in (base, model, key))
        self.remember = tk.BooleanVar(self, profile.remember)
        self.forgetting_key = False
        self.initial_service = self.service_values()
        base_field = ttk.Entry(service, textvariable=self.base, width=24, style="Sheet.TEntry")
        key_field = ttk.Entry(service, textvariable=self.key, width=24, style="Sheet.TEntry", show="•")
        self.model_field = ttk.Combobox(service, textvariable=self.model, width=24, style="Sheet.TCombobox",
                                        postcommand=self._open_model_list)
        self._field(service, 1, "HTTPS 服务地址", base_field)
        self._field(service, 3, "API Key", key_field)
        self._field(service, 6, "视觉模型名称", self.model_field)
        self.service_fields = [base_field, self.model_field, key_field]
        self._invalid_field = None
        self.field_notice = ttk.Label(service, style="PaperError.TLabel", justify="left", wraplength=360)
        self._models_after = self._models_cancel = self._models_poll = None
        self._models_attempted = self._models_pending = False
        self._models_message = ""
        self._models_from_service = False
        self._probe_cancel = self._probe_after = None
        self._probe_message = ""
        self._automatic_model = False
        self._model_revision = 0
        self._replace_model_at = None
        self.base_trace = self.base.trace_add("write", self._address_changed)
        self.key_trace = self.key.trace_add("write", self._credentials_changed)
        self.model_trace = self.model.trace_add("write", self._model_changed)
        key_options = ttk.Frame(service, style="Paper.TFrame")
        key_options.grid(row=5, column=1, sticky="ew", pady=(2, 4))
        ttk.Checkbutton(key_options, text="在此设备记住密钥", variable=self.remember,
                        style="Paper.TCheckbutton").pack(side="left")
        self.forget_button = ttk.Button(key_options, text="忘记密钥", command=self.forget, style="Sheet.TButton")
        self._sync_forget_button()
        probe_actions = ttk.Frame(service, style="Paper.TFrame")
        probe_actions.grid(row=8, column=1, sticky="w", pady=(0, 4))
        self.select_model_button = ttk.Button(probe_actions, text="自动选择", style="Sheet.TButton",
                                              command=lambda: self.refresh_models(replace=True))
        self.select_model_button.pack(side="left", padx=(0, 8))
        self.probe_button = ttk.Button(probe_actions, text="用示例图测试连接", command=self.test_service,
                                       style="Sheet.TButton")
        self.probe_button.pack(side="left")
        for pane, row, note in (
                (service, 9, "填好地址和密钥后自动获取模型，也可手动输入。勾选记住后，密钥保存在 Windows 凭据管理器。"),
                (rules, 4, "新书使用这些默认值。可在「文件与识别」调整本书规则，恢复草稿时沿用草稿设置。"),
                (workspace, 4, "从正文提取仅使用本机文字层，长书可能需要较长时间。可随时取消。"),
                (writing, 5, "样式适用于单本和批量写入。一级样式仅调整章标题，保留其余书签的样式。")):
            label = ttk.Label(pane, text=note, style="PaperDetail.TLabel", justify="left", wraplength=480)
            label.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 0))
            self.notes[pane] = label

        self.notice = ttk.Label(body, textvariable=self.status, style="Muted.TLabel", justify="left", wraplength=480)
        self.notice.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.status_trace = self.status.trace_add("write", self._status_changed)
        self._status_changed()
        actions = ttk.Frame(body)
        actions.grid(row=3, column=0, sticky="e", padx=(0, 3), pady=(12, 0))
        self.save_button = ttk.Button(actions, text="保存并继续复核" if continuing else "保存并返回",
                                      style="Accent.TButton", command=self.apply)
        self.save_button.pack(side="right")
        ttk.Button(actions, text="取消", command=lambda: self.on_finish(False)).pack(side="right", padx=(0, 8))
        self._size_after = None
        self._label_column = None
        self.bind("<Configure>", self._queue_fit)
        self.tabs.bind("<<NotebookTabChanged>>", self._queue_fit)
        self.tabs.bind("<<NotebookTabChanged>>", self._status_changed, add="+")
        self.tabs.bind("<<ThemeChanged>>", self._queue_fit)
        for pane in self.pages.values():
            pane.bind("<Configure>", self._queue_fit)
        service.bind("<Map>", self._service_shown)
        self.tabs.bind("<Map>", self._queue_fit)
        self.tabs.select(self.pages[section])

    def _field(self, pane, row, caption, field):
        label = ttk.Label(pane, text=caption, style="PaperDetail.TLabel")
        label.grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)
        self.labels.append(label)
        field.grid(row=row, column=1, sticky="ew", pady=4)

    def _status_changed(self, *_):
        show_service = self.tabs.select() == str(self.pages["service"])
        if self.status.get() and self._invalid_field is None and (show_service or self.status.get() == self._settings_error):
            self.notice.grid()
        else:
            self.notice.grid_remove()

    def _field_error(self, field, message):
        self._clear_field_error()
        self.tabs.select(self.pages["service"])
        self._invalid_field = field
        field.state(["invalid"])
        self.field_notice.configure(text=message)
        self.field_notice.grid(row=int(field.grid_info()["row"]) + 1, column=1, sticky="ew")
        self.status.set(message)
        field.focus_set()
        self._queue_fit()

    def _clear_field_error(self):
        if self._invalid_field is not None:
            self._invalid_field.state(["!invalid"])
            self._invalid_field = None
            self.field_notice.grid_remove()
            self.status.set("")
            self._queue_fit()

    def _sync_forget_button(self):
        if self.key.get() or self.remember.get():
            self.forget_button.pack(side="left", padx=(8, 0))
        else:
            self.forget_button.pack_forget()

    def _queue_fit(self, _event=None):
        if self._size_after is None:
            self._size_after = self.after_idle(self._fit_section)

    def _fit_section(self):
        self._size_after = None
        if self.winfo_width() <= 1 or not self.tabs.select():
            return
        column = max(label.winfo_reqwidth() for label in self.labels) + 16
        # Keep the input column usable when the book list shares a narrow window.
        margin = 16 if self.winfo_width() < 800 else 48
        width = min(self.winfo_width() - margin, max(740, column * 5))
        if int(self.body.place_info().get("width") or 0) != width:
            self.body.place_configure(width=max(1, width))
        if column != self._label_column:
            self._label_column = column
            for pane in self.pages.values():
                pane.columnconfigure(0, minsize=column)
        current = self.tabs.nametowidget(self.tabs.select())
        if current.winfo_width() > 48:
            note = self.notes[current]
            available = max(100, current.winfo_width() - 52)
            if self.winfo_pixels(note.cget("wraplength")) != available:
                note.configure(wraplength=available)
        wrap = max(100, width - 6)
        if self.winfo_pixels(self.notice.cget("wraplength")) != wrap:
            self.notice.configure(wraplength=wrap)
        height = current.winfo_reqheight()
        if self.winfo_pixels(self.tabs.cget("height") or 0) != height:
            self.tabs.configure(height=height)

    def service_values(self):
        return self.base.get().strip(), self.model.get().strip(), self.key.get().strip(), self.remember.get()

    def refresh_write_defaults(self):
        """Keep unfinished edits when the user visits the batch queue mid-form."""
        current = self.profile.write_defaults
        if self.existing_policy.get() == label_for(EXISTING_BOOKMARKS, self.initial_write["existing"]):
            self.existing_policy.set(label_for(EXISTING_BOOKMARKS, current["existing"]))
        for variable, key in ((self.write_backup, "backup"), (self.write_cache, "clear_cache")):
            if variable.get() == self.initial_write[key]:
                variable.set(current[key])
        self.initial_write = dict(current)

    def _open_model_list(self):
        if (not self._models_from_service and self._models_cancel is None
                and self.base.get().strip() and self.key.get().strip()):
            self.refresh_models()

    def _set_model_choices(self, choices):
        field = self.model_field
        if tuple(field.cget("values")) == choices:
            return
        field.configure(values=choices)
        # Tk copies the choices into its listbox when it opens. A background
        # reply can arrive while that copy is still on screen.
        popup = f"{field}.popdown"
        if field.tk.call("winfo", "exists", popup) and field.tk.call("winfo", "ismapped", popup):
            field.tk.call("ttk::combobox::ConfigureListbox", field)
            field.update_idletasks()
            field.tk.call("ttk::combobox::PlacePopdown", field, popup)

    def _service_shown(self, _event):
        if (not self._models_attempted and self._models_after is None
                and self.base.get().strip() and self.key.get().strip()):
            self._models_after = self.after(800, self.refresh_models)

    def _model_changed(self, *_):
        self._clear_field_error()
        self._model_revision += 1
        self._automatic_model = False
        self._discard_probe()

    def _credentials_changed(self, *_):
        if self.forgetting_key and self.key.get():
            self.forgetting_key = False
            self.update_save_caption()
        self._clear_field_error()
        self._sync_forget_button()
        self._discard_probe()
        if self._models_after is not None:
            self.after_cancel(self._models_after)
            self._models_after = None
        if self._models_cancel is not None:
            self._models_cancel.set()
        self._models_attempted = self._models_pending = False
        self._replace_model_at = None
        self._set_model_choices(())
        self._models_from_service = False
        if self._models_message and self.status.get() == self._models_message:
            self.status.set("")
        if self.base.get().strip() and self.key.get().strip():
            self._models_after = self.after(800, self.refresh_models)

    def refresh_models(self, *, replace=False):
        from queue import Empty, Queue
        from threading import Event, Thread
        from vision_review import list_models, official_vision_models
        if self._models_after is not None:
            self.after_cancel(self._models_after)
            self._models_after = None
        base, _, key, _remember = self.service_values()
        if not base or not key:
            self._field_error(self.service_fields[0 if not base else 2],
                              "请填写 HTTPS 服务地址。" if not base else "请填写 API Key 后获取模型。")
            return
        if replace:
            self._discard_probe()
            self._replace_model_at = self._model_revision
        if self._models_cancel is not None:
            self._models_pending = self._models_cancel.is_set()
            return
        self._models_attempted = True
        model_revision = self._model_revision
        self._models_message = "正在获取模型列表…"
        if self._probe_cancel is None or self._probe_cancel.is_set():
            self.status.set(self._models_message)
        cancel = self._models_cancel = Event()
        results = Queue(maxsize=1)

        def work():
            try:
                names, candidate = list_models(base, key, cancel)
                message = (f"已获取 {len(names)} 个模型，请选择或输入视觉模型。" if names
                           else "服务未列出模型，可直接填写模型名称。")
            except ValueError as error:
                names, candidate, message = None, "", str(error)
            except Exception:
                names, candidate, message = None, "", "获取模型列表失败，可重新自动选择或手动填写。"
            results.put((names, candidate, message))

        def poll():
            try:
                names, candidate, message = results.get_nowait()
            except Empty:
                self._models_poll = self.after(100, poll)
                return
            self._models_cancel = self._models_poll = None
            if not cancel.is_set():
                choices = names
                if names is not None:
                    self._models_from_service = True
                elif self._models_from_service:
                    message += " 下拉框保留上次成功获取的列表。"
                elif choices := official_vision_models(base):
                    message += " 下拉框显示官方参考型号，当前密钥的权限待验证。重新展开可重试。"
                explicit = self._replace_model_at is not None
                target_revision = self._replace_model_at if explicit else model_revision
                self._replace_model_at = None
                if (candidate and self._model_revision == target_revision
                        and (explicit or not self.model.get().strip())):
                    self.model.set(candidate)
                    self._automatic_model = not explicit
                    message = f"已获取 {len(names)} 个模型，已选 {candidate}。可用示例图验证识图效果。"
                elif explicit and names and not candidate:
                    message = "未找到合适的视觉候选，可从列表选择或手动输入。"
                elif names and self.model.get().strip():
                    message = (f"已获取 {len(names)} 个模型，已保留当前选择。" if self.model.get().strip() in names
                               else f"已获取 {len(names)} 个模型。当前填写的名称未在列表中，已保留。")
                if choices is not None:
                    self._set_model_choices(choices)
                if self.status.get() == self._models_message:
                    self._models_message = message
                    self.status.set(message)
            if self._models_pending:
                self._models_pending = False
                self.refresh_models()

        Thread(target=work, daemon=True, name="vision-models").start()
        self._models_poll = self.after(100, poll)

    def _discard_probe(self):
        if self._probe_cancel is not None:
            self._probe_cancel.set()
        if self._probe_message and self.status.get() == self._probe_message:
            self.status.set("")
        self._probe_message = ""

    def test_service(self):
        from queue import Empty, Queue
        from threading import Event, Thread
        from vision_review import probe_service
        if self._probe_cancel is not None:
            return
        base, model, key, _ = self.service_values()
        if not self._validate_service(require_all=True):
            return
        cancel = self._probe_cancel = Event()
        results = Queue(maxsize=1)
        self.probe_button.state(["disabled"])
        self._probe_message = "正在向所填服务发送一张内置目录示例图…"
        self.status.set(self._probe_message)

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
            if not cancel.is_set() and (base, model, key) == self.service_values()[:3]:
                self._probe_message = message
                self.status.set(message)

        Thread(target=work, daemon=True, name="vision-sample").start()
        self._probe_after = self.after(100, poll)

    def _address_changed(self, *_):
        if self._automatic_model:
            self.model.set("")
        self.remember.set(False)
        self.key.set("")

    def forget(self):
        self.forgetting_key = True
        self.remember.set(False)
        self.key.set("")
        self.update_save_caption()
        self.status.set("保存后会忘记密钥。点「取消」可保留原配置。")

    def update_save_caption(self):
        continuing = self.continuing and not self.forgetting_key
        self.save_button.configure(text="保存并继续复核" if continuing else "保存并返回")

    def _validate_service(self, *, require_all):
        from vision_review import chat_endpoint
        base, model, key, remember = self.service_values()
        address_field, model_field, key_field = self.service_fields
        self._clear_field_error()
        if require_all or any((base, model, key)):
            try:
                chat_endpoint(base)
            except ValueError as error:
                self._field_error(address_field, str(error))
                return False
        if (require_all or remember) and not key:
            self._field_error(key_field, "请填写 API Key。")
            return False
        if key and (not key.isascii() or not key.isprintable()):
            self._field_error(key_field, "API Key 包含无效字符。")
            return False
        if (base or require_all) and not model:
            self._field_error(model_field, "请选择或输入视觉模型名称。")
            return False
        return True

    def apply(self):
        service = self.service_values()
        continuing = self.continuing and not self.forgetting_key
        if (continuing or service != self.initial_service) and not self._validate_service(require_all=continuing):
            return
        try:
            write_defaults = dict(existing=EXISTING_BOOKMARKS[self.existing_policy.get()],
                                  backup=self.write_backup.get(), clear_cache=self.write_cache.get())
            self.profile.save(LAYOUTS[self.layout.get()], NUMBERING[self.numbering.get()],
                              None if service == self.initial_service else service,
                              auto_save=self.auto_save.get(), confirm_multi_delete=self.confirm_multi_delete.get(),
                              require_confirmation=self.require_confirmation.get(),
                              open_bookmarks=self.open_bookmarks.get(), default_view=VIEWS[self.default_view.get()],
                              prioritize_issues=self.prioritize_issues.get(),
                              bookmark_style=STYLES[self.bookmark_style.get()], auto_body=self.auto_body.get(),
                              reduce_motion=self.reduce_motion.get(), write_defaults=write_defaults)
        except (ValueError, OSError) as error:
            self._settings_error = str(error)
            self.status.set(str(error))
            if self.continuing or service != self.initial_service:
                self.tabs.select(self.pages["service"])
            return
        self.on_finish(True)

    def destroy(self):
        if self._probe_cancel is not None:
            self._probe_cancel.set()
        if self._probe_after is not None:
            self.after_cancel(self._probe_after)
        if self._models_cancel is not None:
            self._models_cancel.set()
        for scheduled in (self._models_poll, self._models_after):
            if scheduled is not None:
                self.after_cancel(scheduled)
        if self._size_after is not None:
            self.after_cancel(self._size_after)
        self.base.trace_remove("write", self.base_trace)
        self.key.trace_remove("write", self.key_trace)
        self.model.trace_remove("write", self.model_trace)
        self.status.trace_remove("write", self.status_trace)
        self.key.set("")
        self.initial_service = None
        super().destroy()
        # Release Tk children and variables on the UI thread before a PDF worker runs GC.
        self.pages.clear()
        self.labels.clear()
        self.notes.clear()
        self.service_fields.clear()
        self.body = self.field_notice = self.notice = self._invalid_field = None
        self.model_field = self.select_model_button = self.probe_button = self.forget_button = None
        self.tabs = self.save_button = self.on_finish = None
        self.layout = self.numbering = self.base = self.model = self.key = self.remember = self.status = None
        self.auto_save = self.confirm_multi_delete = self.require_confirmation = None
        self.open_bookmarks = self.default_view = self.prioritize_issues = None
        self.bookmark_style = self.auto_body = self.reduce_motion = None
        self.existing_policy = self.write_backup = self.write_cache = None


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
                self.notebook.add(self.page, text="工作台设置")
            else:
                self.page.place(relwidth=1, relheight=1)
        self.page.continuing = resume is not None
        self.page.update_save_caption()
        self.page.tabs.select(self.page.pages[section])
        if self.notebook:
            self.notebook.select(self.page)
        self.page.lift()
        self.page.tabs.focus_set()

    def finish(self, saved):
        page = self.page
        resume = None if page.forgetting_key else self.resume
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
