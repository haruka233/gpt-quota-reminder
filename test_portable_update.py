from pathlib import Path
import hashlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import portable_update as update


class TestPortableUpdate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name)
        self.folder = self.app / update.UPDATE_DIR
        self.target = self.app / update.EXE_NAME
        self.old_exe = b"MZ old executable"
        self.new_exe = b"MZ new executable"
        self.digest = hashlib.sha256(self.new_exe).hexdigest()
        self.target.write_bytes(self.old_exe)
        self.config = self.app / "config.json"
        self.config.write_bytes(b'{"widget":{"theme":"dark"}}')
        self.history = self.app / "data" / "state.json"
        self.history.parent.mkdir()
        self.history.write_bytes(b'{"history":[1,2,3]}')
        self.token = "a" * 32

    def download(self, url, target, limit):
        if url.endswith(update.CHECKSUM_NAME):
            target.write_text(f"{self.digest}  {update.EXE_NAME}\n", encoding="ascii")
        else:
            target.write_bytes(self.new_exe)

    def stage(self):
        digest = update.stage_release(self.folder, "v2.8.1", "2.8.0", download=self.download)
        update.write_json(self.folder / "request.json", {
            "token": self.token, "tag": "v2.8.1", "sha256": digest, "exe": self.target.name,
        })

    def assert_data_preserved(self):
        self.assertEqual(self.config.read_bytes(), b'{"widget":{"theme":"dark"}}')
        self.assertEqual(self.history.read_bytes(), b'{"history":[1,2,3]}')

    def test_wrong_hash_never_replaces_running_exe(self):
        original = self.digest
        self.digest = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.stage()
        self.assertNotEqual(self.digest, original)
        self.assertFalse((self.folder / "download.exe").exists())
        self.assertEqual(self.target.read_bytes(), self.old_exe)
        self.assert_data_preserved()

    def test_old_or_untrusted_tag_is_rejected_before_download(self):
        download = MagicMock()
        for tag in ("v2.7.9", "v2.8.0", "v9.0.0/../bad"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                update.stage_release(self.folder, tag, "2.8.0", download=download)
        download.assert_not_called()

    def test_candidate_health_confirms_install(self):
        self.stage()
        process = MagicMock()
        process.poll.return_value = None
        def healthy_launch(*args):
            self.assertEqual(args, (self.target, "--portable-update-health", self.token, "v2.8.1"))
            self.assertEqual(self.target.read_bytes(), self.new_exe)
            update.write_json(self.folder / "health.json", {"token": self.token})
            return process
        with patch.object(update, "launch", side_effect=healthy_launch):
            self.assertEqual(update.apply_staged_update(self.folder, self.token, "2.8.0", lambda: False),
                             (self.target, False))
        self.assertEqual((self.folder / "previous.exe").read_bytes(), self.old_exe)
        self.assertEqual(update.read_json(self.folder / "result.json")["status"], "installed")
        self.assert_data_preserved()

    def test_exited_candidate_rolls_back(self):
        self.stage()
        process = MagicMock()
        process.poll.return_value = 1
        with patch.object(update, "launch", return_value=process):
            self.assertEqual(update.apply_staged_update(self.folder, self.token, "2.8.0", lambda: False),
                             (self.target, True))
        self.assertEqual(self.target.read_bytes(), self.old_exe)
        self.assertEqual(update.read_json(self.folder / "result.json")["status"], "rolled_back")
        self.assert_data_preserved()

    def test_running_but_unhealthy_candidate_is_stopped_before_rollback(self):
        self.stage()
        process = MagicMock()
        process.poll.return_value = None
        with (patch.object(update, "launch", return_value=process),
              patch.object(update, "stop_candidate") as stop,
              patch.object(update, "wait_for", side_effect=lambda fn, seconds: fn())):
            self.assertEqual(update.apply_staged_update(self.folder, self.token, "2.8.0", lambda: False),
                             (self.target, True))
        stop.assert_called_once_with(process)
        self.assertEqual(self.target.read_bytes(), self.old_exe)
        self.assert_data_preserved()

    def test_automatic_install_is_opt_in_and_manual_install_bypasses_it(self):
        from main import DEFAULT_CONFIG, QuotaReminderApp
        import json
        self.assertFalse(DEFAULT_CONFIG["update"]["auto_install"])
        result = json.dumps({"info": {"tag": "v2.8.1"}, "has_update": True})
        for automatic, manual, expected in ((False, False, False), (True, False, True), (False, True, True)):
            with self.subTest(automatic=automatic, manual=manual):
                app = MagicMock()
                app.cfg = {"update": {"auto_install": automatic}}
                app.engine.state = {}
                app._update_install_requested = manual
                with patch("main.portable", return_value=True):
                    QuotaReminderApp._handle_update_check_result(app, result)
                if expected:
                    app._install_portable_update.assert_called_once_with("v2.8.1", manual=manual)
                else:
                    app._install_portable_update.assert_not_called()
