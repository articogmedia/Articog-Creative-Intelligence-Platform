import tempfile
import unittest
from pathlib import Path

from app.services.storage import LocalDiskStorage, StorageError


class LocalStorageKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.old_root = self.base / "old" / "private"
        self.new_root = self.base / "new" / "private"
        self.old_root.mkdir(parents=True)
        self.new_root.mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_new_keys_are_relative_to_the_storage_folder(self) -> None:
        storage = LocalDiskStorage(self.new_root)
        key = storage.create_upload_key("workspace-a", "project-1", "asset-1", ".mp4")
        self.assertFalse(Path(key).is_absolute())
        self.assertEqual(len(Path(key).parts), 3)
        self.assertEqual(storage.local_path(key), (self.new_root / key).resolve())

    def test_old_full_path_keys_still_work_in_place(self) -> None:
        storage = LocalDiskStorage(self.old_root)
        file_path = self.old_root / "hash" / "project-1" / "asset-1.mp4"
        file_path.parent.mkdir(parents=True)
        file_path.write_bytes(b"video")
        self.assertEqual(storage.local_path(str(file_path)), file_path.resolve())

    def test_old_full_path_keys_are_found_after_the_folder_moves(self) -> None:
        old_key = str(self.old_root / "hash" / "project-1" / "asset-1.mp4")
        moved = self.new_root / "hash" / "project-1" / "asset-1.mp4"
        moved.parent.mkdir(parents=True)
        moved.write_bytes(b"video")
        storage = LocalDiskStorage(self.new_root)
        self.assertEqual(storage.local_path(old_key), moved.resolve())

    def test_keys_outside_the_storage_folder_are_refused(self) -> None:
        storage = LocalDiskStorage(self.new_root)
        with self.assertRaises(StorageError):
            storage.local_path("../../etc/passwd")
        with self.assertRaises(StorageError):
            storage.local_path("hash/../../outside.mp4")
        # A full path elsewhere with no matching file under the current folder.
        with self.assertRaises(StorageError):
            storage.local_path(str(self.old_root / "hash" / "project-1" / "missing.mp4"))
        with self.assertRaises(StorageError):
            storage.local_path("/etc/passwd")


if __name__ == "__main__":
    unittest.main()
