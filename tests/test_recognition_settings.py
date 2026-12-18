"""Per-profile defaults, optional credential storage and cancellation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from config_manager import load_config, save_config
from recognition_settings import RecognitionPreferences, SettingsHost
from vision_credentials import WindowsKey
from vision_review import chat_endpoint


class RecognitionSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"
        self.vault = Mock()
        self.records = {}
        self.vault.write.side_effect = lambda address, key: self.records.update({address: key})
        self.vault.read.side_effect = lambda address: self.records.get(address, "")
        self.vault.forget.side_effect = self.records.clear
        self.address = "https://example.invalid/v1"
        self.profile = self.reopen()

    def reopen(self):
        profile = RecognitionPreferences(load_config(self.path), self.path)
        profile.vault = self.vault
        return profile

    def test_workspace_defaults_are_local_and_do_not_enable_ai(self):
        self.assertFalse(self.profile.auto_body)
        self.assertEqual(self.profile.bookmark_style, "preserve")
        self.profile.save("auto", "chapter_section", auto_body=True, reduce_motion=True,
                          default_view="tree", bookmark_style="blue")
        p = self.reopen()
        self.assertEqual((p.auto_body, p.reduce_motion, p.default_view, p.bookmark_style),
                         (True, True, "tree", "blue"))
        self.vault.write.assert_not_called()
        with self.assertRaises(ValueError):
            p.save("auto", "chapter_section", bookmark_style="unknown")
        self.assertEqual(self.reopen().bookmark_style, "blue")

    def test_session_only_survives_rule_changes_and_expires_on_restart(self):
        self.profile.save("double", "section", (self.address, "vision", "example-key", False))
        self.profile.save("single", "preserve")
        self.assertEqual(self.profile.credentials(), (self.address, "vision", "example-key"))
        self.assertEqual(self.reopen().credentials(), (self.address, "vision", ""))
        self.assertEqual((self.reopen().layout, self.reopen().numbering), ("single", "preserve"))
        self.assertNotIn("example-key", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.vault.mock_calls, [])

    def test_remember_is_bound_to_endpoint_and_profile_and_can_be_forgotten(self):
        self.profile.save("auto", "section", (self.address, "vision", "example-key", True))
        self.assertEqual(self.records, {chat_endpoint(self.address): "example-key"})
        self.assertNotIn("example-key", self.path.read_text(encoding="utf-8"))
        restored = self.reopen()
        self.assertEqual(restored.credentials()[2], "example-key")
        self.assertNotEqual(WindowsKey(self.path).target, WindowsKey(self.path.parent / "other.json").target)
        mismatched = self.reopen()
        mismatched.base = "https://different.invalid/v1"
        self.assertEqual(mismatched.credentials()[2], "")
        restored.forget()
        self.assertEqual(restored.credentials(), (self.address, "vision", ""))
        self.assertFalse(self.reopen().remember)
        self.assertFalse(self.records)

    def test_unchecking_remember_retains_only_the_session_key(self):
        self.profile.save("auto", "section", (self.address, "vision", "old-key", True))
        self.profile.save("auto", "section", (self.address, "vision", "new-key", False))
        self.assertEqual(self.profile.credentials()[2], "new-key")
        self.assertFalse(self.records)

    def test_old_write_preferences_cancel_failed_save_and_restart(self):
        save_config({"existing": "replace", "backup": False, "clear_cache": True,
                     "delete_toc": True, "backup_dir": "custom-folder"}, self.path)
        profile = self.reopen()
        original = self.path.read_bytes()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        saved = Mock()
        host = SettingsHost(root, profile, saved)
        for commit in (False, True):
            host.open("writing")
            page = host.page
            self.assertEqual(page.existing_policy.get(), "替换已有书签")
            self.assertFalse(page.write_backup.get())
            self.assertTrue(page.write_cache.get())
            page.existing_policy.set("跳过这本 PDF")
            page.write_backup.set(True)
            page.write_cache.set(False)
            if not commit:
                host.finish(False)
                self.assertEqual(self.path.read_bytes(), original)
                continue
            with patch("recognition_settings.save_config", side_effect=OSError("无法保存")):
                page.save_button.invoke()
            self.assertIs(host.page, page)
            self.assertEqual(profile.write_defaults, {"existing": "replace", "backup": False, "clear_cache": True})
            self.assertEqual(self.path.read_bytes(), original)
            saved.assert_not_called()
            page.save_button.invoke()
        saved.assert_called_once()
        self.assertEqual(self.reopen().write_defaults, {"existing": "skip", "backup": True, "clear_cache": False})
        self.assertEqual(load_config(self.path)["backup_dir"], "custom-folder")
        self.assertTrue(load_config(self.path)["delete_toc"])
        self.assertEqual(self.vault.mock_calls, [])

    def test_strict_output_is_opt_in_and_respects_save_and_cancel(self):
        self.assertFalse(self.reopen().require_confirmation)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = SettingsHost(root, self.profile, Mock())
        host.open("rules")
        host.page.require_confirmation.set(True)
        host.finish(False)
        self.assertFalse(self.reopen().require_confirmation)
        host.open("rules")
        host.page.require_confirmation.set(True)
        host.page.save_button.invoke()
        self.assertTrue(self.reopen().require_confirmation)
        self.profile.save("auto", "preserve", require_confirmation=False)
        self.assertFalse(self.reopen().require_confirmation)

    def test_forget_then_cancel_save_and_resume_use_the_same_form_boundary(self):
        self.profile.save("auto", "section", (self.address, "vision", "example-key", True))
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        saved, resume = Mock(), Mock()
        host = SettingsHost(root, self.profile, saved)
        host.open("service", resume)
        host.page.forget_button.invoke()
        self.assertEqual(host.page.key.get(), "")
        self.assertTrue(self.records)
        self.assertEqual(host.page.save_button.cget("text"), "保存并返回")
        host.finish(False)
        self.assertEqual(self.reopen().credentials()[2], "example-key")
        saved.assert_not_called()
        host.open("service", resume)
        host.page.forget_button.invoke()
        with patch("recognition_settings.save_config", side_effect=OSError("写入失败")):
            host.page.apply()
        self.assertIsNotNone(host.page)
        self.assertEqual(self.reopen().credentials()[2], "example-key")
        host.page.save_button.invoke()
        self.assertIsNone(host.page)
        self.assertFalse(self.records)
        self.assertEqual(self.reopen().credentials()[2], "")
        saved.assert_called_once()
        resume.assert_not_called()

    def test_cached_key_is_bound_to_the_saved_api_endpoint(self):
        for remember in (False, True):
            with self.subTest(remember=remember):
                profile = self.reopen()
                profile.save("auto", "section", (self.address, "vision", "example-key", remember))
                self.assertEqual(profile.credentials()[2], "example-key")
                profile.base = "https://other.invalid/v1"
                self.assertEqual(profile.credentials(), ("https://other.invalid/v1", "vision", ""))

    def test_legacy_review_rules_and_failed_save(self):
        self.path.write_text('{"schema": 1, "editor_confirm_multi_delete": false}', encoding="utf-8")
        profile = self.reopen()
        self.assertTrue(profile.auto_save)
        self.assertFalse(profile.confirm_multi_delete)
        self.assertEqual((profile.open_bookmarks, profile.default_view), (True, "table"))
        with patch("recognition_settings.save_config", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                profile.save("auto", "chapter_section", auto_save=False, confirm_multi_delete=True,
                             open_bookmarks=False, default_view="tree", prioritize_issues=False)
        self.assertTrue(profile.auto_save)
        self.assertTrue(profile.prioritize_issues)
        self.assertFalse(profile.confirm_multi_delete)
        self.assertEqual((profile.open_bookmarks, profile.default_view), (True, "table"))
        profile.save("auto", "chapter_section", auto_save=False, confirm_multi_delete=True,
                     open_bookmarks=False, default_view="tree", prioritize_issues=False)
        reopened = self.reopen()
        self.assertFalse(reopened.prioritize_issues)
        self.assertEqual((reopened.open_bookmarks, reopened.default_view), (False, "tree"))
        self.assertFalse(reopened.auto_save)
        self.assertTrue(reopened.confirm_multi_delete)
        self.assertEqual(self.reopen().credentials()[2], "")

    def test_failed_config_update_restores_prior_credential_and_defaults(self):
        self.profile.save("double", "section", (self.address, "model-a", "old-key", True))
        with patch("recognition_settings.save_config", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.profile.save("single", "preserve", (self.address, "model-b", "new-key", True))
        self.assertEqual(self.reopen().credentials(), (self.address, "model-a", "old-key"))
        self.assertEqual((self.profile.layout, self.profile.numbering), ("double", "section"))
