import importlib.util
import marshal
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import python_cache as cache_module
from automation.brain.privacy import scan_private_data
from automation.tests.test_privacy import new_repository


def import_from(root: Path, module: str) -> None:
    environment = os.environ.copy()
    environment.pop("PYTHONDONTWRITEBYTECODE", None)
    subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=root,
        env=environment,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


class PythonCacheTest(unittest.TestCase):
    def test_native_dot_relative_filename_is_an_exact_lexical_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "ordinary.py"
            source_data = b"VALUE = 1\n"
            source.write_bytes(source_data)
            import_from(root, "ordinary")
            cache = Path(importlib.util.cache_from_source(str(source)))
            header = cache.read_bytes()[:16]
            code = compile(
                source_data,
                ".\\ordinary.py",
                "exec",
                dont_inherit=True,
                optimize=0,
            )
            data = header + marshal.dumps(code)

            with mock.patch.object(cache_module.os, "sep", "\\"):
                accepted = cache_module.is_genuine_python_cache(
                    root,
                    cache.relative_to(root).as_posix(),
                    data,
                    lambda relative: (
                        (source_data, source.stat())
                        if relative == source.name
                        else None
                    ),
                )

            self.assertTrue(accepted)

    def test_code_filename_attestation_is_confined_to_approved_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "repository"
            root.mkdir()
            source = root / "ordinary.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            outside_alias = base / "outside-alias.py"
            outside_alias.symlink_to(source)

            approved = cache_module._attested_source_filename(
                str(source),
                root,
                None,
                Path(source.name),
                source,
                source.stat(),
            )
            rejected = cache_module._attested_source_filename(
                str(outside_alias),
                root,
                None,
                Path(source.name),
                source,
                source.stat(),
            )
            self.assertEqual(str(source), approved)
            self.assertIsNone(rejected)

    def test_safe_logical_root_alias_cache_is_exempt(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            physical_parent = base / "physical"
            physical_parent.mkdir()
            logical_parent = base / "logical"
            logical_parent.symlink_to(physical_parent, target_is_directory=True)
            canonical_root = physical_parent / "repository"
            canonical_root.mkdir()
            logical_root = logical_parent / "repository"
            new_repository(canonical_root)
            source = logical_root / "aliased.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "compileall", "-q", "-f", str(source)],
                check=True,
            )
            cache = Path(importlib.util.cache_from_source(str(source)))
            with cache.open("rb") as stream:
                stream.read(16)
                code = marshal.load(stream)
            self.assertEqual(str(source), code.co_filename)

            findings = scan_private_data(logical_root, include_history=False)

            self.assertFalse(
                any(item.path == cache.relative_to(logical_root).as_posix() for item in findings),
                findings,
            )

    def test_macos_tmp_logical_alias_cache_is_exempt(self):
        if not Path("/private/tmp").exists() or not os.path.samefile("/tmp", "/private/tmp"):
            self.skipTest("requires the macOS /tmp logical alias")
        with tempfile.TemporaryDirectory(prefix="cache-alias-", dir="/tmp") as directory:
            root = Path(directory)
            new_repository(root)
            source = root / "aliased.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "compileall", "-q", "-f", str(source)],
                check=True,
            )
            cache = Path(importlib.util.cache_from_source(str(source)))

            findings = scan_private_data(root, include_history=False)

            self.assertFalse(
                any(item.path == cache.relative_to(root).as_posix() for item in findings),
                findings,
            )

    def test_arbitrary_compileall_destination_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            root.mkdir()
            new_repository(root)
            source = root / "arbitrary.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            untrusted_alias = Path(directory) / "untrusted-alias"
            untrusted_alias.symlink_to(root, target_is_directory=True)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "compileall",
                    "-q",
                    "-f",
                    "-d",
                    str(untrusted_alias),
                    str(source),
                ],
                check=True,
            )
            cache = Path(importlib.util.cache_from_source(str(source)))
            with cache.open("rb") as stream:
                stream.read(16)
                code = marshal.load(stream)
            self.assertEqual(str(untrusted_alias / source.name), code.co_filename)

            findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}
            relative = cache.relative_to(root).as_posix()

            self.assertIn(("prohibited-filename", relative, "worktree"), triples)
            self.assertIn(("unsupported-binary", relative, "worktree"), triples)

    def test_cache_attestation_never_reopens_source_by_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            source = root / "ordinary.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            import_from(root, "ordinary")
            cache = Path(importlib.util.cache_from_source(str(source)))
            real_open = os.open

            def reject_source_path_open(path, flags, *arguments, **keywords):
                if str(path).endswith(".py") and keywords.get("dir_fd") is None:
                    raise AssertionError("source reopened outside pinned traversal")
                return real_open(path, flags, *arguments, **keywords)

            with mock.patch("os.open", reject_source_path_open):
                findings = scan_private_data(root, include_history=False)

            self.assertFalse(
                any(item.path == cache.relative_to(root).as_posix() for item in findings)
            )

    def test_genuine_python_cache_is_exempt_but_source_is_scanned(self):
        planted_value = "source" + "@" + "example.test"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            safe_source = root / "safe_module.py"
            safe_source.write_text("VALUE = 1\n", encoding="utf-8")
            sensitive_source = root / "sensitive_module.py"
            sensitive_source.write_text(
                "CONTACT = " + repr(planted_value) + "\n",
                encoding="utf-8",
            )
            dot_source = root / "dot_module.py"
            dot_source.write_text("VALUE = 2\n", encoding="utf-8")
            import_from(root, "safe_module")
            import_from(root, "sensitive_module")
            subprocess.run(
                [sys.executable, "-m", "compileall", "."],
                cwd=root,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            caches = [
                Path(importlib.util.cache_from_source(str(source)))
                for source in (safe_source, sensitive_source, dot_source)
            ]

            findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}

            self.assertTrue(all(cache.is_file() for cache in caches))
            for cache in caches:
                with self.subTest(cache=cache.relative_to(root).as_posix()):
                    self.assertFalse(
                        any(
                            item.path == cache.relative_to(root).as_posix()
                            for item in findings
                        ),
                        [(item.category, item.path, item.source) for item in findings],
                    )
            self.assertIn(("email", "sensitive_module.py", "worktree"), triples)
            self.assertNotIn(planted_value, repr(findings))

    def test_disguised_and_trailing_python_caches_fail_closed(self):
        disguised_value = "disguised" + "@" + "example.test"
        forged_value = "forged" + "@" + "example.test"
        filename_value = "filename" + "@" + "example.test"
        nested_value = "nested" + "@" + "example.test"
        trailing_value = "gh" + "p_" + ("z" * 36)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_repository(root)
            source = root / "ordinary.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            import_from(root, "ordinary")
            cache = Path(importlib.util.cache_from_source(str(source)))
            with cache.open("ab") as stream:
                stream.write(trailing_value.encode("utf-8"))
            disguised = cache.parent / f"contact.{sys.implementation.cache_tag}.pyc"
            disguised.write_text(disguised_value, encoding="utf-8")
            forged_source = root / "forged.py"
            forged_source.write_text("VALUE = 1\n", encoding="utf-8")
            import_from(root, "forged")
            forged_cache = Path(importlib.util.cache_from_source(str(forged_source)))
            header = forged_cache.read_bytes()[:16]
            forged_code = compile(
                "CONTACT = " + repr(forged_value) + "\n",
                str(forged_source),
                "exec",
                dont_inherit=True,
            )
            forged_cache.write_bytes(header + marshal.dumps(forged_code))
            metadata_source = root / "metadata.py"
            metadata_source.write_text("def nested():\n    return 1\n", encoding="utf-8")
            import_from(root, "metadata")
            metadata_cache = Path(importlib.util.cache_from_source(str(metadata_source)))
            metadata_header = metadata_cache.read_bytes()[:16]
            filename_code = compile(
                metadata_source.read_bytes(), filename_value, "exec", dont_inherit=True
            )
            metadata_cache.write_bytes(metadata_header + marshal.dumps(filename_code))
            nested_source = root / "nested_metadata.py"
            nested_source.write_text("def nested():\n    return 1\n", encoding="utf-8")
            import_from(root, "nested_metadata")
            nested_cache = Path(importlib.util.cache_from_source(str(nested_source)))
            nested_header = nested_cache.read_bytes()[:16]
            legitimate_code = compile(
                nested_source.read_bytes(), str(nested_source), "exec", dont_inherit=True
            )
            nested_constants = tuple(
                item.replace(co_filename=nested_value)
                if isinstance(item, type(legitimate_code))
                else item
                for item in legitimate_code.co_consts
            )
            nested_cache.write_bytes(
                nested_header + marshal.dumps(legitimate_code.replace(co_consts=nested_constants))
            )

            findings = scan_private_data(root, include_history=False)
            triples = {(item.category, item.path, item.source) for item in findings}
            paths = {
                "trailing": cache.relative_to(root).as_posix(),
                "disguised": disguised.relative_to(root).as_posix(),
                "forged": forged_cache.relative_to(root).as_posix(),
                "filename": metadata_cache.relative_to(root).as_posix(),
                "nested": nested_cache.relative_to(root).as_posix(),
            }

            for name in ("trailing", "forged", "filename", "nested"):
                self.assertIn(("prohibited-filename", paths[name], "worktree"), triples)
                self.assertIn(("unsupported-binary", paths[name], "worktree"), triples)
            self.assertIn(("prohibited-filename", paths["disguised"], "worktree"), triples)
            self.assertIn(("email", paths["disguised"], "worktree"), triples)
            for value in (
                disguised_value,
                forged_value,
                filename_value,
                nested_value,
                trailing_value,
            ):
                self.assertNotIn(value, repr(findings))


if __name__ == "__main__":
    unittest.main()
