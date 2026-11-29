"""Status output must survive a console whose locale cannot encode it."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

PACKAGE = Path(__file__).resolve().parents[1]

CHECK = "import schema; schema.ensure_utf8_console(); print('\\u2713 ok')"
UNGUARDED = "print('\\u2713 ok')"


class ConsoleEncodingTests(unittest.TestCase):
    def run_python(self, code: str, encoding: str) -> subprocess.CompletedProcess[str]:
        """Run code in a child process whose stdio is forced to a non-UTF-8 codec."""
        env = dict(os.environ, PYTHONIOENCODING=encoding)
        env.pop("PYTHONUTF8", None)  # UTF-8 mode would override the forced codec
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=PACKAGE,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_a_cp1252_console_rejects_the_marker_unguarded(self):
        # Documents the defect the guard exists for: this is what a Windows pipe did.
        self.assertNotEqual(self.run_python(UNGUARDED, "cp1252").returncode, 0)

    def test_status_markers_survive_a_non_utf8_locale(self):
        result = self.run_python(CHECK, "cp1252")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\u2713 ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
