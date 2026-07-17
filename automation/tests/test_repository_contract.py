import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

EXPECTED_MIT_LICENSE = """MIT License

Copyright (c) 2026 Return My Time

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""


class RepositoryContractTest(unittest.TestCase):
    def test_local_worktrees_are_ignored(self):
        result = subprocess.run(
            ["git", "check-ignore", "-q", ".worktrees/probe"],
            cwd=ROOT,
        )
        self.assertEqual(0, result.returncode)

    def test_superpowers_docs_are_ignored(self):
        result = subprocess.run(
            ["git", "check-ignore", "-q", "docs/superpowers/specs/probe.md"],
            cwd=ROOT,
        )
        self.assertEqual(0, result.returncode)

    def test_repository_license_is_mit(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertEqual(EXPECTED_MIT_LICENSE, text.strip())
