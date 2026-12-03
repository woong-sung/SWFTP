import os
import posixpath
import stat
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QMimeData, QPointF, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox

from app import SFTPClientApp
from file_operations import download_directory


class Remote:
    directories = {"/home", "/home/design", "/home/design/nested",
                   "/home/design/nested/empty", "/other"}
    files = {"/home/readme.txt": b"readme", "/home/design/.hidden": b"hidden",
             "/home/design/nested/한글.txt": b"contents"}

    def listdir_attr(self, path):
        if path not in self.directories:
            raise FileNotFoundError(path)
        directories = [(child, stat.S_IFDIR | 0o755, 0) for child in self.directories]
        files = [(child, stat.S_IFREG | 0o644, len(data)) for child, data in self.files.items()]
        return [SimpleNamespace(filename=posixpath.basename(child), st_mode=mode,
                                st_size=size, st_mtime=0, st_uid=0, st_gid=0, longname="")
                for child, mode, size in directories + files if posixpath.dirname(child) == path]

    def get(self, remote, local, callback):
        data = self.files[remote]
        Path(local).write_bytes(data)
        callback(len(data), len(data))

    def close(self):
        pass


class DirectoryDownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.local = Path(self.folder.name)
        self.window = SFTPClientApp()
        self.window.set_local_directory(str(self.local))
        self.window.current_remote_dir = "/home"
        self.window.sftp_client = Remote()
        self.window.fetch_remote_dir()
        self.wait_for_workers()
        self.window.remote_table.selectRow(0)

    def tearDown(self):
        self.wait_for_workers()
        self.window.disconnect_sftp()
        self.window.close()
        self.folder.cleanup()

    def wait_for_workers(self):
        deadline = time.monotonic() + 5
        while self.window.has_running_operations() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(self.window.has_running_operations())

    def assert_downloaded(self, root):
        self.wait_for_workers()
        self.assertEqual(self.window.transfer_queue[0]["status"], "Completed")
        self.assertEqual(self.window.transfer_queue[0]["size"], 14)
        self.assertEqual((root / "design" / ".hidden").read_bytes(), b"hidden")
        self.assertEqual((root / "design" / "nested" / "한글.txt").read_bytes(), b"contents")
        self.assertTrue((root / "design" / "nested" / "empty").is_dir())

    def test_context_menu_downloads_selected_folder(self):
        table = self.window.remote_table

        def choose_download(menu, _):
            next(action for action in menu.actions() if "Download to Local" in action.text()).trigger()

        with patch.object(QMenu, "exec", choose_download):
            self.window.show_remote_context_menu(table.visualItemRect(table.item(0, 0)).center())

        self.assert_downloaded(self.local)

    def test_drop_downloads_folder_inside_local_destination_row(self):
        destination = self.local / "destination"
        destination.mkdir()
        self.window.populate_local_dir()
        table = self.window.local_table
        mime = QMimeData()
        mime.setData("application/x-qabstractitemmodeldatalist", b"custom_sftp_drag")
        position = table.visualItemRect(table.item(0, 0)).center()
        event = Mock()
        event.mimeData.return_value = mime
        event.position.return_value = QPointF(position)
        event.source.return_value = self.window.remote_table
        event.proposedAction.return_value = Qt.DropAction.CopyAction

        with patch.object(QMessageBox, "exec", return_value=0), \
                patch.object(QMessageBox, "clickedButton", lambda box: box.defaultButton()):
            table.dropEvent(event)

        event.acceptProposedAction.assert_called_once()
        self.assert_downloaded(destination)

    def test_copy_paste_downloads_from_original_remote_directory(self):
        self.window.remote_copy_selected()
        self.window.current_remote_dir = "/other"
        self.window.local_paste()

        self.assert_downloaded(self.local)


class DownloadFileSafetyTests(unittest.TestCase):
    def test_cancelled_file_keeps_previous_contents_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder, "design")
            nested = destination / "nested"
            nested.mkdir(parents=True)
            original = nested / "한글.txt"
            original.write_bytes(b"previous")
            remote = Remote()
            cancelled = False

            def cancel_during_transfer(*_):
                nonlocal cancelled
                cancelled = True

            with self.assertRaisesRegex(RuntimeError, "Cancelled"):
                download_directory(remote, "/home/design", str(destination),
                                   cancel_during_transfer, lambda: cancelled)

            self.assertEqual(original.read_bytes(), b"previous")
            self.assertEqual(sorted(path.name for path in nested.iterdir()), ["empty", "한글.txt"])


if __name__ == "__main__":
    unittest.main()
