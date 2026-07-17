import os
import unittest
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

from automation.brain import windows_filesystem as windows
from automation.brain.records import Payload


FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


@dataclass(frozen=True)
class Node:
    identity: tuple[int, int]
    final_path: str
    attributes: int = 0
    reparse_tag: int = 0
    data: bytes = b""


class FakeBackend:
    def __init__(
        self,
        nodes: dict[str, list[Node]],
        names: dict[str, list[str]],
    ):
        self.nodes = nodes
        self.names = names
        self.opens: dict[str, int] = {}
        self.pins: list[str] = []
        self.reads: list[str] = []
        self.closed: list[tuple[str, Node]] = []

    def open(self, path: str, *, read: bool, pin_directory: bool = False):
        key = path.replace("/", "\\")
        if pin_directory:
            self.pins.append(key)
        sequence = self.nodes.get(key)
        if not sequence:
            return None
        index = self.opens.get(key, 0)
        self.opens[key] = index + 1
        node = sequence[min(index, len(sequence) - 1)]
        return key, node

    def info(self, handle):
        node = handle[1]
        return windows.HandleInfo(
            identity=node.identity,
            attributes=node.attributes,
            reparse_tag=node.reparse_tag,
            size=len(node.data),
            modified=1.0,
        )

    def final_path(self, handle):
        return handle[1].final_path

    def names_in(self, path: str):
        return self.names.get(path.replace("/", "\\"), [])

    def read(self, handle, expected):
        self.reads.append(handle[0])
        return handle[1].data

    def close(self, handle):
        self.closed.append(handle)


def directory(identity: tuple[int, int], path: str) -> Node:
    return Node(identity, path, attributes=FILE_ATTRIBUTE_DIRECTORY)


def scan(backend: FakeBackend):
    try:
        return list(
            windows.iter_windows_worktree_payloads(Path("C:/repo"), backend=backend)
        )
    except TypeError:
        return None


class WindowsFilesystemTest(unittest.TestCase):
    def test_extended_path_accepts_pathlike_values(self):
        self.assertEqual(
            "\\\\?\\C:\\repo\\record.md",
            windows._extended_path(PureWindowsPath("C:/repo/record.md")),
        )

    def test_handle_info_exposes_stat_compatible_identity(self):
        file_id = 0x123456789ABCDEF
        stat_inode = 0xABCDEF0123456789
        info = windows.HandleInfo(
            (17, file_id.to_bytes(16, "little")),
            0,
            0,
            12,
            1.0,
            stat_device=23,
            stat_inode=stat_inode,
        )

        self.assertEqual(23, info.st_dev)
        self.assertEqual(stat_inode, info.st_ino)
        self.assertTrue(
            os.path.samestat(
                SimpleNamespace(st_dev=23, st_ino=stat_inode),
                info,
            )
        )

    def test_handle_info_uses_exact_filetime_seconds_for_cache_headers(self):
        unix_seconds = 1_780_000_000
        ticks = (11_644_473_600 + unix_seconds) * 10_000_000 + 9_999_999
        rounded_modified = ticks / 10_000_000 - 11_644_473_600
        info = windows.HandleInfo(
            (17, b"file-id"),
            0,
            0,
            12,
            rounded_modified,
            mtime_ticks=ticks,
        )

        self.assertEqual(unix_seconds, int(info.st_mtime))

    def test_root_directory_is_pinned_against_aba_rename(self):
        backend = FakeBackend(
            {"C:\\repo": [directory((1, 1), "C:\\repo")]},
            {"C:\\repo": []},
        )

        payloads = scan(backend)

        self.assertEqual("C:\\repo", backend.pins[0])
        self.assertEqual(payloads, [])
        self.assertGreaterEqual(backend.pins.count("C:\\repo"), 2)

    def test_directory_identity_change_discards_enumerated_children(self):
        backend = FakeBackend(
            {
                "C:\\repo": [
                    directory((1, 1), "C:\\repo"),
                    directory((1, 9), "C:\\repo"),
                ],
                "C:\\repo\\record.txt": [
                    Node((1, 2), "C:\\repo\\record.txt", data=b"untrusted")
                ],
            },
            {"C:\\repo": ["record.txt"]},
        )

        payloads = scan(backend)

        self.assertEqual(payloads, [Payload(".", "worktree", b"", "unsafe-traversal")])
        self.assertEqual(backend.reads, [])

    def test_verified_handle_reads_ordinary_file(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "\\\\?\\C:\\repo")],
                "C:\\repo\\ordinary.txt": [
                    Node((1, 2), "\\\\?\\C:\\repo\\ordinary.txt", data=b"ordinary\n")
                ],
            },
            {"C:\\repo": ["ordinary.txt"]},
        )

        payloads = scan(backend)

        self.assertEqual(
            payloads,
            [Payload("ordinary.txt", "worktree", b"ordinary\n", "file")],
        )
        self.assertEqual(backend.reads, ["C:\\repo\\ordinary.txt"])
        self.assertEqual(len(backend.closed), 4)

    def test_reparse_child_is_rejected_without_reading(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "C:\\repo")],
                "C:\\repo\\linked": [
                    Node(
                        (1, 2),
                        "C:\\outside",
                        attributes=FILE_ATTRIBUTE_REPARSE_POINT,
                        reparse_tag=0xA0000003,
                    )
                ],
            },
            {"C:\\repo": ["linked"]},
        )

        payloads = scan(backend)

        self.assertEqual(payloads, [Payload("linked", "worktree", b"", "symlink")])
        self.assertEqual(backend.reads, [])

    def test_unopenable_child_is_reported_without_reading(self):
        backend = FakeBackend(
            {"C:\\repo": [directory((1, 1), "C:\\repo")]},
            {"C:\\repo": ["unreadable.txt"]},
        )

        payloads = scan(backend)

        self.assertEqual(
            payloads,
            [Payload("unreadable.txt", "worktree", b"", "unreadable")],
        )
        self.assertEqual(backend.reads, [])

    def test_child_identity_change_fails_closed_without_reading(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "C:\\repo")],
                "C:\\repo\\record.txt": [
                    Node((1, 2), "C:\\repo\\record.txt", data=b"first"),
                    Node((1, 3), "C:\\repo\\record.txt", data=b"second"),
                ],
            },
            {"C:\\repo": ["record.txt"]},
        )

        payloads = scan(backend)

        self.assertEqual(
            payloads,
            [Payload("record.txt", "worktree", b"", "unsafe-traversal")],
        )
        self.assertEqual(backend.reads, [])

    def test_final_path_escape_fails_closed_without_reading(self):
        backend = FakeBackend(
            {
                "C:\\repo": [directory((1, 1), "C:\\repo")],
                "C:\\repo\\record.txt": [
                    Node((1, 2), "C:\\repository-escape\\record.txt", data=b"outside")
                ],
            },
            {"C:\\repo": ["record.txt"]},
        )

        payloads = scan(backend)

        self.assertEqual(
            payloads,
            [Payload("record.txt", "worktree", b"", "unsafe-traversal")],
        )
        self.assertEqual(backend.reads, [])

    def test_containment_normalizes_device_and_unc_paths(self):
        contains = getattr(windows, "_path_within_root", None)
        self.assertIsNotNone(contains)
        self.assertTrue(contains("\\\\?\\c:\\repo\\a", "C:\\Repo"))
        self.assertFalse(contains("C:\\repository\\a", "C:\\repo"))
        self.assertTrue(
            contains(
                "\\\\?\\UNC\\server\\share\\repo\\a",
                "\\\\server\\share\\repo",
            )
        )


if __name__ == "__main__":
    unittest.main()
