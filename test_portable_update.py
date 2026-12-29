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
        self.assertEqual((self.folder / f"backup-{self.token}" / "previous.exe").read_bytes(), self.old_exe)
        self.assertEqual(update.read_json(self.folder / "result.json")["status"], "installed")
        self.assert_data_preserved()

    def test_exited_candidate_rolls_back(self):
        self.stage()
        process = MagicMock()
        process.poll.return_value = 1
        def failed_launch(*args):
            self.config.write_bytes(b'{"widget":null}')
            self.history.write_bytes(b'{"history":[]}')
            return process
        with patch.object(update, "launch", side_effect=failed_launch):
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


    def test_rollback_removes_files_created_only_by_failed_version(self):
        self.config.unlink()
        self.history.unlink()
        self.stage()
        process = MagicMock()
        process.poll.return_value = 1
        def failed_launch(*args):
            self.config.write_bytes(b"new config")
            self.history.write_bytes(b"new history")
            return process
        with patch.object(update, "launch", side_effect=failed_launch):
            self.assertEqual(update.apply_staged_update(self.folder, self.token, "2.8.0", lambda: False),
                             (self.target, True))
        self.assertFalse(self.config.exists())
        self.assertFalse(self.history.exists())

    def test_missing_backup_does_not_delete_or_overwrite_current_data(self):
        backup = self.folder / "backup"
        backup.parent.mkdir()
        update.backup_installation(self.target, backup)
        (backup / "data/state.json").unlink()
        self.config.write_bytes(b"changed config")
        self.history.write_bytes(b"changed history")
        with self.assertRaises(OSError):
            update.restore_installation(self.target, backup)
        self.assertEqual(self.config.read_bytes(), b"changed config")
        self.assertEqual(self.history.read_bytes(), b"changed history")

    def test_manual_intent_joins_completed_check_queued_for_ui(self):
        from queue import Queue
        import main
        from updater import ReleaseInfo

        app = main.QuotaReminderApp.__new__(main.QuotaReminderApp)
        app.cfg = {"update": {"auto_install": True}}
        app._update_checking = app._update_install_requested = app._update_installing = False
        app.actions = Queue()
        app.engine = MagicMock(state={})
        app.logger = MagicMock()
        app._install_portable_update = MagicMock()
        info = ReleaseInfo("v2.8.2", "2.8.2", "test", "", "", "")
        with (patch.object(main, "portable", return_value=True),
              patch.object(main, "check_latest_release", return_value=(info, True, None)) as check,
              patch.object(main.threading, "Thread", side_effect=lambda **kw: MagicMock(start=kw["target"])),
              patch.object(main, "show_info_dialog_async")):
            app._start_update_check()
            for _ in range(8):
                app._start_update_check(manual=True, install=True)
                app._start_update_check()
            self.assertTrue(app._update_checking)
            check.assert_called_once()
            app._handle_action(app.actions.get_nowait())
            self.assertFalse(app._update_checking)
            self.assertTrue(app.actions.empty())
            app._install_portable_update.assert_called_once_with("v2.8.2", manual=True)

    def test_manual_install_takes_over_auto_download_after_switch_off(self):
        import main

        jobs = []
        app = main.QuotaReminderApp.__new__(main.QuotaReminderApp)
        app.cfg = {"update": {"auto_install": True}}
        app._update_checking = app._update_install_requested = app._update_installing = app._exiting = False
        app.enqueue_action = MagicMock()
        app.root = MagicMock()
        app.logger = MagicMock()
        with (patch.object(main, "portable", return_value=True),
              patch.object(main, "show_info_dialog_async"),
              patch.object(main.threading, "Thread", side_effect=lambda **kw: MagicMock(start=lambda: jobs.append(kw["target"]))),
              patch.object(update, "stage_release", return_value=self.digest) as stage,
              patch.object(update, "start_helper", return_value=(MagicMock(poll=MagicMock(return_value=None)), self.token)) as helper,
              patch.object(update, "read_json", return_value={})):
            app._install_portable_update("v2.8.2", manual=False)
            app.cfg["update"]["auto_install"] = False
            for _ in range(8):
                app._start_update_check(manual=True, install=True)
            self.assertEqual(len(jobs), 1)
            jobs.pop()()
            app._handle_action(app.enqueue_action.call_args.args[0])
        stage.assert_called_once()
        helper.assert_called_once()
