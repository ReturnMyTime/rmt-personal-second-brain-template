import os
import stat
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from automation.brain.bootstrap_apply_windows import apply_windows_transaction
from automation.brain.bootstrap_files import establish_root
from automation.brain.windows_filesystem import HandleInfo
from automation.brain.windows_snapshot import read_windows_tracked_files


FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_READONLY = 0x1
TARGET = "areas/notes/record.md"


@dataclass(frozen=True)
class ModelState:
    identity: tuple[int, bytes]
    size: int
    token: int
    readonly: bool
    directory: bool = False


@dataclass
class ModelHandle:
    key: str
    state: ModelState
    reader: object = None


class WindowsStateBackend:
    def __init__(self, root: Path):
        self.root = root.absolute()
        self.states = {}
        self.counter = 0
        self.opened = []
        self.reads = []
        self.closed = []
        self.fail_first_backup_read = False
        self.failed_backup_read = False
        self.real_replace = os.replace

    def _key(self, path) -> str:
        value = os.fspath(path).replace("\\", "/")
        return os.path.normpath(value)

    def _new_state(self, key: str) -> ModelState:
        path = Path(key)
        self.counter += 1
        directory = path.is_dir()
        mode = path.stat(follow_symlinks=False).st_mode
        state = ModelState(
            (17, self.counter.to_bytes(16, "little")),
            0 if directory else path.stat().st_size,
            self.counter * 100,
            not bool(mode & stat.S_IWUSR),
            directory,
        )
        self.states[key] = state
        return state

    def open(self, path, *, read, pin_directory=False):
        key = self._key(path)
        if not Path(key).exists():
            return None
        state = self.states.get(key) or self._new_state(key)
        reader = open(key, "rb") if read else None
        handle = ModelHandle(key, state, reader)
        self.opened.append((key, read, pin_directory, handle))
        return handle

    def info(self, handle):
        attributes = FILE_ATTRIBUTE_DIRECTORY if handle.state.directory else 0
        if handle.state.readonly:
            attributes |= FILE_ATTRIBUTE_READONLY
        return HandleInfo(
            handle.state.identity,
            attributes,
            0,
            handle.state.size,
            handle.state.token / 10_000_000,
            handle.state.token,
        )

    def final_path(self, handle):
        relative = Path(handle.key).relative_to(self.root).as_posix()
        return "C:\\repo" + ("\\" + relative.replace("/", "\\") if relative != "." else "")

    def read(self, handle, expected):
        self.reads.append(handle.key)
        if (
            self.fail_first_backup_read
            and not self.failed_backup_read
            and Path(handle.key).name.startswith(".bootstrap-backup-")
        ):
            self.failed_backup_read = True
            raise OSError("injected Windows backup handle read failure")
        return handle.reader.read()

    def close(self, handle):
        if handle.reader is not None:
            handle.reader.close()
        self.closed.append(handle)

    def replace(self, source, target):
        source_key = self._key(source)
        target_key = self._key(target)
        state = self.states.get(source_key) or self._new_state(source_key)
        self.real_replace(source_key, target_key)
        self.states.pop(source_key, None)
        self.states.pop(target_key, None)
        self.states[target_key] = state

    def mutate(self, path: Path, data: bytes, readonly: bool) -> ModelState:
        path.write_bytes(data)
        path.chmod(stat.S_IREAD if readonly else stat.S_IREAD | stat.S_IWRITE)
        key = self._key(path)
        self.states.pop(key, None)
        return self._new_state(key)


class WindowsBootstrapIntegrationTest(unittest.TestCase):
    def make_target(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "brain"
        target = root / TARGET
        target.parent.mkdir(parents=True)
        target.write_bytes(b"original\n")
        return root, target, WindowsStateBackend(root)

    def snapshot(self, root, backend):
        snapshot = read_windows_tracked_files(
            root, {TARGET: 0o644}, backend=backend
        )
        self.assertTrue(
            hasattr(snapshot[TARGET], "state"),
            "Windows snapshot must expose handle-derived state",
        )
        return snapshot

    def apply(self, root, backend, originals):
        apply_windows_transaction(
            root,
            establish_root(root),
            originals,
            {TARGET: b"candidate\n"},
            (TARGET,),
            backend.replace,
            backend=backend,
        )

    def assert_no_leaks(self, root, backend):
        self.assertFalse(list(root.rglob(".bootstrap-*")))
        self.assertEqual(len(backend.opened), len(backend.closed))

    def test_snapshot_output_applies_directly_with_handle_state(self):
        root, target, backend = self.make_target()
        originals = self.snapshot(root, backend)
        backend.opened.clear()
        backend.closed.clear()

        self.apply(root, backend, originals)

        self.assertEqual(target.read_bytes(), b"candidate\n")
        self.assertTrue(any(read for _, read, _, _ in backend.opened))
        pins = {key for key, _, pin, _ in backend.opened if pin}
        self.assertIn(backend._key(root / "areas"), pins)
        self.assertIn(backend._key(root / "areas" / "notes"), pins)
        self.assert_no_leaks(root, backend)

    def test_concurrent_identity_and_readonly_change_fails_without_loss(self):
        root, target, backend = self.make_target()
        originals = self.snapshot(root, backend)
        changed = backend.mutate(target, b"concurrent\n", readonly=True)

        with self.assertRaises(RuntimeError):
            self.apply(root, backend, originals)

        self.assertEqual(target.read_bytes(), b"concurrent\n")
        self.assertTrue(changed.readonly)
        self.assert_no_leaks(root, backend)

    def test_candidate_preserves_original_readonly_attribute(self):
        root, target, backend = self.make_target()
        backend.mutate(target, b"original\n", readonly=True)
        originals = self.snapshot(root, backend)

        self.apply(root, backend, originals)

        applied = self.snapshot(root, backend)[TARGET]
        self.assertEqual(applied.data, b"candidate\n")
        self.assertTrue(applied.state.readonly)
        self.assert_no_leaks(root, backend)

    def test_first_backup_handle_read_failure_restores_original_state(self):
        root, target, backend = self.make_target()
        originals = self.snapshot(root, backend)
        expected = originals[TARGET]
        backend.fail_first_backup_read = True

        with self.assertRaises(RuntimeError):
            self.apply(root, backend, originals)

        restored = self.snapshot(root, backend)[TARGET]
        self.assertTrue(backend.failed_backup_read)
        self.assertEqual(target.read_bytes(), b"original\n")
        self.assertEqual(restored.state, expected.state)
        self.assert_no_leaks(root, backend)


if __name__ == "__main__":
    unittest.main()
