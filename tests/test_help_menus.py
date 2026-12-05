"""Menus reuse existing operations; help and workspace navigation stay scoped."""

from tkinter import ttk
import unittest
from unittest.mock import patch

import test_main_shortcuts_preview as fixtures
import test_editor_delete_shortcut as editor_fixtures


class HelpMenuTests(unittest.TestCase):
    setUp = fixtures.MainShortcutsPreviewTests.setUp
    tearDown = fixtures.MainShortcutsPreviewTests.tearDown
    pump = fixtures.MainShortcutsPreviewTests.pump
    load = fixtures.MainShortcutsPreviewTests.load
    focus = fixtures.MainShortcutsPreviewTests.focus

    def open_editor(self):
        self.main._open_editor()
        self.pump(lambda: self.main.editor is not None and not self.main.editor.busy)
        return self.main.editor

    def test_f1_from_path_entry_opens_local_singleton_and_keeps_text_and_update_controller(self):
        entry = next(widget for widget in self.main.inputs if isinstance(widget, ttk.Entry))
        entry.insert(0, "尚未完成的 PDF 路径")
        self.focus(entry)
        entry.selection_range(1, 4)
        before = entry.get(), entry.index("sel.first"), entry.index("sel.last")
        entry.event_generate("<F1>")
        self.root.update()
        dialog = self.root._pdf_help_dialog
        self.assertTrue(dialog.window.winfo_exists())
        self.assertIsNone(self.main.updates)
        self.assertEqual((entry.get(), entry.index("sel.first"), entry.index("sel.last")), before)
        self.main.help_menu.invoke("操作说明与快捷键…")
        self.assertIs(self.root._pdf_help_dialog, dialog)
        dialog.close()
        self.assertIsNone(self.main.updates)
        with patch.object(self.main, "enable_updates") as updates:
            self.main.help_menu.invoke("版本与更新…")
            updates.assert_called_once()
            updates.return_value.show.assert_called_once()

    def test_help_is_shared_from_both_workspaces_and_editor_close_keeps_it(self):
        self.main._show_help()
        dialog = self.root._pdf_help_dialog
        editor = self.open_editor()
        self.focus(editor.search_entry)
        editor.search_entry.event_generate("<F1>")
        self.root.update()
        self.assertIs(self.root._pdf_help_dialog, dialog)
        editor.close()
        self.assertTrue(dialog.window.winfo_exists())
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))

    def test_settings_open_before_a_pdf_and_cancel_without_saving(self):
        tabs = self.main.workspace_tabs
        original_tabs = tabs.tabs()
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        self.assertEqual(tabs.select(), str(page))
        self.assertEqual(tabs.tabs()[:2], original_tabs)
        page.base.set("https://example.invalid/v1")
        page.model.set("vision")
        page.key.set("temporary-example")
        page.remember.set(True)
        page.base.set("https://different.invalid/v1")
        self.assertEqual((page.key.get(), page.remember.get()), ("", False))
        page.on_finish(False)
        self.assertEqual(tabs.tabs(), original_tabs)
        self.assertEqual(tabs.select(), str(self.main.main_page))
        self.assertEqual(self.main.recognition_profile.credentials(), ("", "", ""))

    def test_shared_settings_entry_keeps_unfinished_form_across_navigation(self):
        settings = self.main.settings_button
        self.main.queue_back.invoke()
        self.root.update()
        settings.invoke()
        page = self.main.recognition_settings.page
        page.tabs.select(page.pages["rules"])
        page.layout.set("双栏")
        self.root.update()
        settings.invoke()
        self.assertEqual(page.tabs.select(), str(page.pages["rules"]))
        self.main.view_menu.invoke("批量写入…")
        self.root.update()
        settings.invoke()
        self.root.update()
        self.assertTrue(settings.instate(["selected"]))
        self.assertIs(self.main.recognition_settings.page, page)
        self.assertEqual((page.layout.get(), page.tabs.select()), ("双栏", str(page.pages["rules"])))
        page.on_finish(False)
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.assertFalse(settings.instate(["selected"]))
        self.assertEqual(self.main.recognition_profile.layout, "auto")

    @patch("vision_review.list_models", return_value=(("embedding-example", "vision-example"), "vision-example"))
    def test_model_discovery_debounces_and_preserves_explicit_model_choice(self, discover):
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        page.base.set("https://example.invalid/v1")
        page.key.set("d")
        page.key.set("demo")
        self.pump(lambda: bool(page.model_field.cget("values")))
        self.assertEqual(discover.call_count, 1)
        self.assertEqual(discover.call_args.args[:2], ("https://example.invalid/v1", "demo"))
        self.assertEqual(page.model.get(), "vision-example")
        self.assertIn("示例图验证", page.status.get())
        self.assertEqual(tuple(page.model_field.cget("values")), ("embedding-example", "vision-example"))
        page.model_field.set("private-model-alias")
        page.refresh_models()
        self.pump(lambda: page._models_cancel is None)
        self.assertEqual(page.model.get(), "private-model-alias")
        page.apply()
        self.assertEqual(self.main.recognition_profile.credentials(),
                         ("https://example.invalid/v1", "private-model-alias", "demo"))

    def test_model_results_from_former_address_never_repopulate_current_list(self):
        from threading import Event
        started, release = Event(), Event()
        calls = []

        def discover(base, key, cancel):
            calls.append((base, key))
            if base == "https://old.invalid":
                started.set()
                release.wait(5)
                return ("stale-model",), "stale-model"
            return ("current-model",), "current-model"

        with patch("vision_review.list_models", side_effect=discover):
            self.main._show_recognition_settings()
            page = self.main.recognition_settings.page
            page.base.set("https://old.invalid")
            page.key.set("old-demo")
            page.refresh_models()
            try:
                self.pump(started.is_set)
                page.base.set("https://new.invalid")
                self.assertEqual(page.key.get(), "")
                self.assertTrue(page._models_cancel.is_set())
                page.key.set("new-demo")
                page.refresh_models()
            finally:
                release.set()
            self.pump(lambda: tuple(page.model_field.cget("values")) == ("current-model",))
            self.assertEqual(calls, [("https://old.invalid", "old-demo"), ("https://new.invalid", "new-demo")])
            self.assertEqual(page.model.get(), "current-model")
            page.on_finish(False)

    def test_auto_select_button_replaces_existing_model_and_respects_later_edits(self):
        from threading import Event
        started, release = Event(), Event()
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        page.base.set("https://example.invalid/v1")
        page.key.set("demo")
        page.model.set("original")
        self.assertEqual(page.select_model_button.cget("text"), "自动选择")
        with patch("vision_review.list_models", return_value=(("vision-next",), "vision-next")) as discover:
            page.select_model_button.invoke()
            self.pump(lambda: page.model.get() == "vision-next")
            discover.assert_called_once()
        with patch("vision_review.list_models", return_value=(("embedding-only",), "")):
            page.select_model_button.invoke()
            self.pump(lambda: page._models_cancel is None)
            self.assertEqual(page.model.get(), "vision-next")
            self.assertIn("未找到合适", page.status.get())

        def delayed(_base, _key, _cancel):
            started.set()
            release.wait(5)
            return ("vision-late",), "vision-late"

        with patch("vision_review.list_models", side_effect=delayed):
            page.select_model_button.invoke()
            try:
                self.pump(started.is_set)
                page.model.set("typed-during-request")
            finally:
                release.set()
            self.pump(lambda: page._models_cancel is None)
            self.assertEqual(page.model.get(), "typed-during-request")
            page.on_finish(False)

    @patch("vision_review.list_models", side_effect=ValueError("服务未提供兼容的模型列表，可直接填写模型名称。"))
    def test_saved_model_can_be_edited_and_used_after_discovery_failure(self, discover):
        self.main.recognition_profile.save("auto", "chapter_section",
                                          ("https://example.invalid", "saved-alias", "demo", False))
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        self.pump(lambda: "未提供兼容" in page.status.get())
        discover.assert_called_once()
        self.assertEqual(page.model_field.get(), "saved-alias")
        page.model_field.delete(0, "end")
        page.model_field.insert(0, "new-alias")
        page.apply()
        self.assertEqual(self.main.recognition_profile.model, "new-alias")

    def test_failed_model_refresh_keeps_live_choices_and_never_assumes_access(self):
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        page.base.set("https://api.openai.com/v1")
        page.key.set("fixture")
        with patch("vision_review.list_models", side_effect=ValueError("网络超时")):
            page.select_model_button.invoke()
            self.pump(lambda: page._models_cancel is None)
            self.assertEqual(tuple(page.model_field.cget("values")), ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-4.1-mini"))
            self.assertEqual(page.model.get(), "")
            self.assertIn("网络超时", page.status.get())
            self.assertIn("权限待验证", page.status.get())
        with patch("vision_review.list_models", return_value=(("my-service-model",), "my-service-model")):
            page.select_model_button.invoke()
            self.pump(lambda: page._models_cancel is None)
        with patch("vision_review.list_models", side_effect=ValueError("网络超时")):
            page.select_model_button.invoke()
            self.pump(lambda: page._models_cancel is None)
            self.assertEqual(tuple(page.model_field.cget("values")), ("my-service-model",))
            self.assertEqual(page.model.get(), "my-service-model")
            self.assertIn("上次成功", page.status.get())
            page.base.set("https://private.invalid/v1")
            page.key.set("other-fixture")
            page.select_model_button.invoke()
            self.pump(lambda: page._models_cancel is None)
            self.assertFalse(page.model_field.cget("values"))
            self.assertNotIn("官方参考", page.status.get())

    def test_reopening_dropdown_retries_in_place_and_authoritative_empty_list_stays_empty(self):
        from threading import Event
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        page.base.set("https://api.openai.com/v1")
        page.key.set("demo")
        with patch("vision_review.list_models", side_effect=ValueError("网络超时")):
            page.refresh_models()
            self.pump(lambda: page._models_cancel is None)
        page.model.set("my-alias")
        started, release = Event(), Event()
        def recovered(*_args):
            started.set()
            release.wait(5)
            return ("gpt-6.2-astra", "account-vision"), "gpt-6.2-astra"
        field = page.model_field
        popup = str(field) + ".popdown"
        with patch("vision_review.list_models", side_effect=recovered) as discover:
            try:
                field.tk.call("ttk::combobox::Post", field)
                self.pump(started.is_set)
                release.set()
                self.pump(lambda: page._models_cancel is None)
                self.assertTrue(field.tk.call("winfo", "ismapped", popup))
                self.assertEqual(field.tk.call(popup + ".f.l", "get", 0, "end"), ("gpt-6.2-astra", "account-vision"))
                self.assertEqual(page.model.get(), "my-alias")
                self.assertIn("未在列表", page.status.get())
                discover.assert_called_once()
            finally:
                release.set()
                field.tk.call("ttk::combobox::Unpost", field)
        with patch("vision_review.list_models", return_value=((), "")):
            page.refresh_models(replace=True)
            self.pump(lambda: page._models_cancel is None)
            self.assertIn("未列出模型", page.status.get())
        with patch("vision_review.list_models", side_effect=ValueError("网络超时")):
            page.refresh_models()
            self.pump(lambda: page._models_cancel is None)
            self.assertFalse(field.cget("values"))
            self.assertEqual(page.model.get(), "my-alias")

    @patch("vision_review.list_models", return_value=(("vision-test",), "vision-test"))
    def test_sample_result_is_invalidated_by_changing_the_model(self, _discover):
        from threading import Event
        started, release = Event(), Event()

        def probe(_base, _model, _key, _cancel):
            started.set()
            release.wait(5)
            return "旧配置测试通过"

        with patch("vision_review.probe_service", side_effect=probe):
            self.main._show_recognition_settings()
            page = self.main.recognition_settings.page
            page.base.set("https://example.invalid")
            page.model.set("old")
            page.key.set("demo")
            page.test_service()
            try:
                self.pump(started.is_set)
                page.model.set("new")
                self.assertTrue(page._probe_cancel.is_set())
            finally:
                release.set()
            self.pump(lambda: page._probe_cancel is None)
            self.assertNotIn("旧配置测试通过", page.status.get())
            self.assertEqual(page.model.get(), "new")
            page.on_finish(False)

    def test_settings_fields_align_between_sections_and_notices_use_available_width(self):
        self.main._show_recognition_settings()
        page = self.main.recognition_settings.page
        for theme in ("light", "dark", "eye_care"):
            self.main.theme.set(theme)
            self.main._set_theme()
            for section in ("service", "rules"):
                pane = page.pages[section]
                page.tabs.select(pane)
                self.root.update()
                fields = [w for w in pane.grid_slaves(column=1) if isinstance(w, (ttk.Entry, ttk.Combobox))]
                starts = {w.winfo_rootx() for w in fields}
                ends = {w.winfo_rootx()+w.winfo_width() for w in fields}
                self.assertEqual(len(starts), 1)
                self.assertEqual(len(ends), 1)
                if section == "service":
                    service_span = (starts, ends)
                    self.assertEqual(page.probe_button.master.winfo_rootx(), next(iter(starts)))
                else:
                    self.assertEqual((starts, ends), service_span)
                self.assertGreater(page.notes[pane].winfo_width(), next(iter(ends))-next(iter(starts)))
            self.assertFalse(page.notice.winfo_ismapped())
        page.status.set("需要检查服务地址。")
        self.root.update()
        self.assertFalse(page.notice.winfo_ismapped())
        page.tabs.select(page.pages["service"])
        self.root.update()
        self.assertTrue(page.notice.winfo_ismapped())
        self.assertEqual(page.status.get(), "需要检查服务地址。")
        page.tabs.select(page.pages["rules"])
        with patch.object(page.profile, "save", side_effect=OSError("无法保存目录规则")):
            page.save_button.invoke()
        self.root.update()
        self.assertEqual(page.tabs.select(), str(page.pages["rules"]))
        self.assertTrue(page.notice.winfo_ismapped())
        self.assertEqual(page.status.get(), "无法保存目录规则")

    def test_default_rules_do_not_change_current_book_selection_or_page(self):
        editor = self.open_editor()
        self.assertTrue(editor._handle_drop_paths(self.inputs[:2]))
        self.pump(lambda: editor.draft is not None and not editor.busy)
        editor._refresh(0, record=False)
        self.root.update()
        before = (editor.draft, editor.tree.selection(), editor.preview_page.get(),
                  editor.column_mode.get(), editor.section_style.get())
        self.main.settings_button.invoke()
        page = self.main.recognition_settings.page
        page.layout.set("双栏")
        page.numbering.set("保留识别编号")
        page.save_button.invoke()
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertIs(editor.draft, before[0])
        self.assertEqual((editor.tree.selection(), editor.preview_page.get(), editor.column_mode.get(),
                          editor.section_style.get()), before[1:])
        self.assertTrue(editor._handle_drop_paths(self.inputs[2:4]))
        self.pump(lambda: editor.draft is not None and not editor.busy)
        self.assertEqual((editor.column_mode.get(), editor.section_style.get()), ("双栏", "保留识别编号"))

    @staticmethod
    def menu_labels(menu):
        return [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)
                if menu.type(index) != "separator"]

    def test_top_menus_have_only_approved_entries_and_show_active_page_actions(self):
        self.assertEqual([b.cget("text") for b in self.main.command_buttons], ["编辑", "视图", "帮助"])
        self.assertEqual(self.menu_labels(self.main.view_menu), ["外观", "界面字号", "窗口置顶", "专注模式", "恢复本页默认布局", "批量写入…"])
        self.assertEqual(self.menu_labels(self.main.help_menu), ["操作说明与快捷键…", "自定义快捷键…", "版本与更新…"])
        self.assertFalse(hasattr(self.main, "file_menu"))
        self.assertFalse(hasattr(self.main, "review_menu"))
        self.main._update_edit_menu()
        self.assertEqual(self.menu_labels(self.main.edit_menu),
                         ["选中全部", "清除选中", "移除所选（保留文件）"])
        editor = self.open_editor()
        self.main._update_edit_menu()
        self.assertEqual(self.menu_labels(self.main.edit_menu),
                         ["选中全部", "清除选中", "删除所选目录项",
                          "撤销目录修改", "重做目录修改", "查找目录…"])
        self.assertEqual(self.main.edit_menu.entrycget("撤销目录修改", "state"), "disabled")
        self.assertEqual(self.main.edit_menu.entrycget("重做目录修改", "state"), "disabled")
        self.assertEqual(self.main.edit_menu.entrycget("查找目录…", "state"), "normal")
        self.main._select_workspace(self.main.main_page)
        self.main._update_edit_menu()
        self.assertEqual(self.menu_labels(self.main.edit_menu),
                         ["选中全部", "清除选中", "移除所选（保留文件）"])
        self.assertFalse(editor.closed)

    def test_keyboard_command_bar_remembers_entry_and_does_not_treat_text_as_files(self):
        entry = next(w for w in self.main.inputs if isinstance(w, ttk.Entry))
        self.focus(entry)
        entry.insert(0, "示例文件")
        entry.event_generate("<F10>")
        self.root.update()
        self.assertIs(self.root.focus_get(), self.main.command_buttons[0])
        self.main._update_edit_menu()
        self.assertEqual(self.menu_labels(self.main.edit_menu), ["剪切", "复制", "粘贴", "全选文字"])
        self.main.edit_menu.invoke("全选文字")
        self.assertTrue(entry.selection_present())
        self.root.update()
        self.assertIs(self.root.focus_get(), entry)
        entry.event_generate("<F10>")
        self.root.update()
        self.main.command_buttons[0].event_generate("<Escape>")
        self.root.update()
        self.assertIs(self.root.focus_get(), entry)

    def test_pin_and_keyboard_settings_have_one_state_across_entry_points(self):
        before = self.main.topmost.get()
        self.main.view_menu.invoke("窗口置顶")
        self.assertEqual(self.main.titlebar_pin.button.instate(["selected"]), not before)
        self.main.titlebar_pin.button.invoke()
        self.assertEqual(self.main.topmost.get(), before)
        self.main.help_menu.invoke("自定义快捷键…")
        dialog = self.root._pdf_help_dialog
        self.assertEqual(dialog.tabs.index("current"), 1)
        dialog.close()

    def test_context_menu_states_keep_existing_controls_and_busy_guards(self):
        ids = self.load()
        self.focus(self.main.file_tree)
        self.main._update_edit_menu()
        self.assertEqual(self.main.edit_menu.entrycget("选中全部", "state"), "normal")
        self.main.file_tree.focus(ids[0])
        editor = self.open_editor()
        self.focus(editor.tree)
        self.main._update_edit_menu()
        self.main._update_view_menu()
        self.assertEqual(self.main.edit_menu.entrycget("查找目录…", "state"), "normal")
        with patch.object(editor, "focus_search") as search:
            self.main.edit_menu.invoke("查找目录…")
            search.assert_called_once()
        self.focus(editor.tree)
        editor.tree.event_generate("<Control-l>")
        self.root.update()
        self.assertEqual(str(self.root.focus_get().cget("textvariable")), str(editor.preview_page))
        self.focus(editor.tree)
        editor._set_busy(True)
        self.main._update_edit_menu()
        self.main._update_view_menu()
        self.assertTrue(all(str(widget.cget("state")) == "disabled" for widget in editor._controls))
        self.assertEqual(self.main.edit_menu.entrycget("选中全部", "state"), "disabled")
        self.assertEqual(self.main.edit_menu.entrycget("查找目录…", "state"), "disabled")
        self.main._switch_workspace()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        with patch.object(editor, "focus_search") as search:
            self.main._editor_action("focus_search")
            search.assert_not_called()
        editor._set_busy(False)

    def test_workspace_shortcuts_switch_only_workspace_tabs_and_preserve_selected_checks(self):
        ids = self.load()
        self.main.file_tree.selection_set(ids[:2])
        self.main.file_tree.focus(ids[0])
        selection = self.main.file_tree.selection()
        checks = [item["checked"] for item in self.main.items.values()]
        self.focus(self.main.file_tree)
        self.main.file_tree.event_generate("<Control-Tab>")
        self.pump(lambda: self.main.editor is not None and not self.main.editor.busy)
        editor = self.main.editor
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.focus(editor.tree)
        editor.tree.event_generate("<Control-Shift-Tab>")
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.assertEqual(self.main.file_tree.selection(), selection)
        self.assertEqual([item["checked"] for item in self.main.items.values()], checks)
        self.assertFalse(self.root.bind_all("<Control-Tab>"))

    def test_workspace_shortcut_keeps_busy_or_invalid_editor_in_place(self):
        self.main._set_busy(True)
        self.main._switch_workspace()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.assertIsNone(self.main.editor.draft)
        self.main._set_busy(False)
        ids = self.load()
        self.main.file_tree.focus(ids[0])
        editor = self.open_editor()
        editor.target.set("待填写")
        editor._cancel_edit_timer()
        before = editor.draft.entries[0].pdf_page
        with patch("toc_editor.messagebox.showerror") as error:
            self.focus(editor.tree)
            editor.tree.event_generate("<Control-Tab>")
            self.root.update()
            error.assert_called_once()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertEqual(editor.target.get(), "待填写")
        self.assertEqual(editor.draft.entries[0].pdf_page, before)
        editor.target.set(str(before))
        editor._cancel_edit_timer()
        editor._set_busy(True)
        self.main._switch_workspace()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        editor._set_busy(False)

    def test_workspace_switch_from_search_entry_keeps_query(self):
        editor = self.open_editor()
        editor.search_text.set("未完成的查找文字")
        self.focus(editor.search_entry)
        editor.search_entry.event_generate("<Control-Tab>")
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.main._switch_workspace()
        self.root.update()
        self.assertEqual(editor.search_text.get(), "未完成的查找文字")

    def test_notebook_focus_shortcuts_keep_busy_and_invalid_edit_guards(self):
        self.main._set_busy(True)
        self.focus(self.main.workspace_tabs)
        self.main.workspace_tabs.event_generate("<Control-Tab>")
        self.root.update()
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.main_page))
        self.main._set_busy(False)
        ids = self.load()
        self.main.file_tree.focus(ids[0])
        editor = self.open_editor()
        editor.target.set("未完成")
        editor._cancel_edit_timer()
        original = editor.source_tabs.select()
        with patch("toc_editor.messagebox.showerror") as error:
            self.focus(editor.source_tabs)
            editor.source_tabs.event_generate("<Control-Tab>")
            self.root.update()
            error.assert_called_once()
        self.assertEqual(editor.source_tabs.select(), original)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertEqual(editor.target.get(), "未完成")
        editor.target.set("1")
        editor._cancel_edit_timer()

    def test_inner_notebook_shortcut_changes_workspace_only(self):
        before = self.main.view_tabs.select()
        self.focus(self.main.view_tabs)
        self.main.view_tabs.event_generate("<Control-Tab>")
        self.pump(lambda: self.main.editor is not None and not self.main.editor.busy)
        self.assertEqual(self.main.workspace_tabs.select(), str(self.main.editor_page))
        self.assertEqual(self.main.view_tabs.select(), before)

    def test_history_menus_and_local_review_controls_keep_original_operations(self):
        ids = self.load()
        self.main.file_tree.focus(ids[0])
        editor = self.open_editor()
        self.main._update_edit_menu()
        for label, method in (("撤销目录修改", "undo"), ("重做目录修改", "redo")):
            with self.subTest(label=label), patch.object(editor, method) as operation:
                self.main.edit_menu.invoke(label)
                operation.assert_called_once()
        editor.history_menu.invoke("暂存草稿")
        self.assertIn("草稿已暂存", editor.draft_status.get())
        self.assertTrue(editor.store.exists(editor.draft.pdf_path))
        with patch.object(editor.store, "save", side_effect=OSError("草稿目录不可写")):
            self.assertFalse(editor.save_draft(report=False))
        self.assertEqual(editor._draft_status_label.cget("style"), "Error.TLabel")
        self.assertIn("草稿目录不可写", editor._draft_status_tip.text)
        self.focus(editor.tree)
        editor.tree.event_generate("<Control-s>")
        self.root.update()
        self.assertIn("草稿已暂存", editor.draft_status.get())
        self.assertEqual(editor._draft_status_label.cget("style"), "Muted.TLabel")
        self.assertEqual(editor._draft_status_tip.text, str(editor.store.path_for(editor.draft.pdf_path)))
        editor.tree.event_generate("<F2>")
        self.root.update()
        self.assertIsNotNone(editor._inline)
        self.assertEqual(editor._inline.get(), editor.draft.entries[0].title)
        editor._close_inline()
        editor.confirmed.set(False)
        editor.update_entry()
        self.focus(editor.tree)
        editor.tree.event_generate("<Return>")
        self.root.update()
        self.assertTrue(editor.draft.entries[0].confirmed)
        self.assertEqual(editor.next_pending_button.cget("text"), "下一疑点")
        editor.confirmed.set(False)
        editor.update_entry()
        editor.filter_mode.set("待确认")
        editor._filter_changed()
        self.assertEqual(editor.next_pending_button.cget("text"), "下一待核对")
        editor.clear_selection()
        editor.next_pending_button.invoke()
        self.root.update()
        self.assertEqual(editor.tree.selection(), ("0",))


class StandaloneHelpTests(unittest.TestCase):
    setUp = editor_fixtures.DeleteShortcutTests.setUp
    tearDown = editor_fixtures.DeleteShortcutTests.tearDown
    load = editor_fixtures.DeleteShortcutTests.load

    def test_standalone_f1_and_menu_share_help_without_changing_work(self):
        before = [(e.title, e.level, e.pdf_page, e.confirmed) for e in self.editor.draft.entries]
        self.editor.tree.focus_force()
        self.editor.tree.event_generate("<F1>")
        self.root.update()
        dialog = self.editor.window._pdf_help_dialog
        self.editor.help_menu.invoke("操作说明与快捷键…")
        self.assertIs(self.editor.window._pdf_help_dialog, dialog)
        self.assertEqual([(e.title, e.level, e.pdf_page, e.confirmed)
                          for e in self.editor.draft.entries], before)
        dialog.close()
        self.assertFalse(hasattr(self.editor.window, "_pdf_help_dialog"))


if __name__ == "__main__":
    unittest.main()
