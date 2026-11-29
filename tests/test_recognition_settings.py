"""Per-profile defaults, optional credential storage and cancellation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from config_manager import load_config
from recognition_settings import RecognitionPreferences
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
        self.assertEqual(self.reopen().credentials()[2], "")

    def test_failed_config_update_restores_prior_credential_and_defaults(self):
        self.profile.save("double", "section", (self.address, "model-a", "old-key", True))
        with patch("recognition_settings.save_config", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.profile.save("single", "preserve", (self.address, "model-b", "new-key", True))
        self.assertEqual(self.reopen().credentials(), (self.address, "model-a", "old-key"))
        self.assertEqual((self.profile.layout, self.profile.numbering), ("double", "section"))
