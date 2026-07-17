import os
import contextlib
import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automation.brain import bootstrap as bootstrap_module


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "automation/scripts/bootstrap.py"
SHELL = ROOT / "automation/scripts/bootstrap.sh"
POWERSHELL = ROOT / "automation/scripts/bootstrap.ps1"


class LauncherTest(unittest.TestCase):
    def fake_interpreter(self, directory, name):
        path = Path(directory) / name
        path.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$BOOTSTRAP_ARG_LOG\"\n"
            "exit \"${BOOTSTRAP_FAKE_EXIT:-0}\"\n",
            encoding="utf-8",
        )
        path.chmod(0o755)

    def fake_powershell_interpreter(self, directory):
        if os.name != "nt":
            self.fake_interpreter(directory, "py")
            return
        path = Path(directory) / "py.cmd"
        path.write_text(
            "@echo off\n"
            ":log-argument\n"
            "if \"%~1\"==\"\" goto complete\n"
            ">>\"%BOOTSTRAP_ARG_LOG%\" echo(%~1\n"
            "shift\n"
            "goto log-argument\n"
            ":complete\n"
            "exit /b %BOOTSTRAP_FAKE_EXIT%\n",
            encoding="utf-8",
        )

    def assert_forwarded(self, log, arguments, *, msys_shell=False):
        forwarded = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual("-B", forwarded[0])
        self.assertEqual(arguments, forwarded[2:])
        cli_argument = forwarded[1]
        if msys_shell and os.name == "nt":
            cli_argument = subprocess.check_output(
                [
                    "sh", "-lc", 'cygpath -w -- "$1"',
                    "normalize-launcher-path", cli_argument,
                ],
                text=True,
            ).strip()
        self.assertTrue(os.path.samefile(cli_argument, CLI))

    def test_bootstrap_launchers_share_one_contract(self):
        shell_text = SHELL.read_text(encoding="utf-8")
        powershell_text = POWERSHELL.read_text(encoding="utf-8")
        self.assertNotIn("\r", shell_text + powershell_text)
        self.assertIn('"$@"', shell_text)
        self.assertIn("exec python3 -B", shell_text)
        self.assertIn("exec python -B", shell_text)
        self.assertNotIn("eval", shell_text.lower())
        self.assertIn("@args", powershell_text)
        self.assertLess(powershell_text.index("Get-Command py"), powershell_text.index("Get-Command python"))
        self.assertIn("exit $LASTEXITCODE", powershell_text)
        launcher_paths = tuple(
            path.relative_to(ROOT).as_posix() for path in (SHELL, CLI)
        )
        index_modes = {
            line.split("\t", 1)[1]: line.split(" ", 1)[0]
            for line in subprocess.check_output(
                [
                    "git", "-C", str(ROOT), "ls-files", "--stage", "--",
                    *launcher_paths,
                ],
                text=True,
            ).splitlines()
        }
        for path in launcher_paths:
            self.assertEqual("100755", index_modes[path])

        help_result = subprocess.run(
            [sys.executable, str(CLI), "--help"], text=True, capture_output=True
        )
        self.assertEqual(0, help_result.returncode)
        for option in ("--name", "--slug", "--dry-run"):
            self.assertIn(option, help_result.stdout)

        for arguments in (
            ["--name", "A", "--name", "B", "--slug", "a"],
            ["--name", "A", "--slug", "a", "--dry-run", "--dry-run"],
            ["--name", "A", "--slug", "a", "--extra", "private-value"],
            ["--name", "A", "--slug", "a", "unexpected"],
        ):
            result = subprocess.run(
                [sys.executable, str(CLI), *arguments], text=True, capture_output=True
            )
            self.assertNotEqual(0, result.returncode)
            self.assertNotIn("private-value", result.stdout + result.stderr)

        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "args.log"
            self.fake_interpreter(directory, "python3")
            environment = dict(os.environ)
            environment.update(
                {
                    "PATH": f"{directory}{os.pathsep}{environment.get('PATH', '')}",
                    "BOOTSTRAP_ARG_LOG": str(log),
                    "BOOTSTRAP_FAKE_EXIT": "23",
                }
            )
            arguments = ["--name", "Example Person", "--slug", "example-person", "--dry-run"]
            result = subprocess.run(
                ["sh", str(SHELL), *arguments], env=environment, capture_output=True
            )
            self.assertEqual(23, result.returncode)
            self.assert_forwarded(log, arguments, msys_shell=True)

            pwsh = shutil.which("pwsh")
            if pwsh:
                log.unlink(missing_ok=True)
                self.fake_powershell_interpreter(directory)
                result = subprocess.run(
                    [pwsh, "-NoProfile", "-File", str(POWERSHELL), *arguments],
                    env=environment,
                    capture_output=True,
                )
                self.assertEqual(23, result.returncode)
                self.assert_forwarded(log, arguments)

    def test_cli_prints_only_stable_actionable_failure_categories(self):
        specification = importlib.util.spec_from_file_location(
            "bootstrap_cli_fixture", CLI
        )
        self.assertIsNotNone(specification)
        self.assertIsNotNone(specification.loader)
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        expected = {
            "github-cli-unavailable": "ERROR: GitHub CLI unavailable. Install gh, then run 'gh auth login' and 'gh auth status'.\n",
            "github-authentication-required": "ERROR: GitHub authentication required. Run 'gh auth login', then 'gh auth status'.\n",
            "private-remote-gate": "ERROR: private GitHub remote gate failed. Confirm origin points to your private GitHub repository.\n",
        }
        for category, output in expected.items():
            secret = "private-exception-payload"
            error = bootstrap_module.BootstrapFailure(category, secret)
            stream = io.StringIO()
            with self.subTest(category=category), mock.patch.object(
                module, "bootstrap", side_effect=error
            ), contextlib.redirect_stderr(stream):
                self.assertEqual(
                    1,
                    module.main(
                        ["--name", "Example Person", "--slug", "example-person"]
                    ),
                )
            self.assertEqual(output, stream.getvalue())
            self.assertNotIn(secret, stream.getvalue())

        stream = io.StringIO()
        with mock.patch.object(
            module,
            "bootstrap",
            side_effect=RuntimeError("private-exception-payload"),
        ), contextlib.redirect_stderr(stream):
            self.assertEqual(
                1,
                module.main(["--name", "Example Person", "--slug", "example-person"]),
            )
        self.assertEqual(
            "ERROR: repository safety gate failed. Review prerequisites and rerun verification.\n",
            stream.getvalue(),
        )
        self.assertNotIn("private-exception-payload", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
