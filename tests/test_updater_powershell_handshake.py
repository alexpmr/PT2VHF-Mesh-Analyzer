"""Exercise the real external updater (windows/apply-update.ps1) on Windows, not just PS syntax (#276)."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "windows" / "apply-update.ps1"


def run_helper(temp, *args, timeout=120):
    env = {**os.environ, "TEMP": str(temp), "TMP": str(temp)}
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", str(HELPER), *args], env=env, capture_output=True, text=True, timeout=timeout)


@unittest.skipUnless(os.name == "nt", "Windows PowerShell integration")
class WindowsHelperTests(unittest.TestCase):
    def test_missing_package_writes_error_result_and_log(self):
        with tempfile.TemporaryDirectory() as d:
            temp = Path(d)
            proc = run_helper(temp, "-WaitPid", "99999999", "-Package", str(temp / "missing.exe"),
                              "-Destination", str(temp / "app"), "-Executable", str(temp / "app" / "x.exe"),
                              "-Mode", "Portable", "-Version", "9.9.9")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = (temp / "PT2VHF-Mesh-Analyzer-update-result.txt").read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(lines[:2], ["erro", "9.9.9"])
            log = (temp / "PT2VHF-Mesh-Analyzer-update-helper.log").read_text(encoding="utf-8-sig")
            self.assertIn("resultado: erro", log)
            self.assertIn("nenhum executavel", log)

    def test_second_helper_exits_without_installing(self):
        with tempfile.TemporaryDirectory() as d:
            temp = Path(d)
            hold = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                     "$m = New-Object System.Threading.Mutex($true, 'PT2VHF_Mesh_Analyzer_Updater'); "
                                     "'held' | Out-File -FilePath $env:HOLD_FILE; Start-Sleep -Seconds 20"],
                                    env={**os.environ, "HOLD_FILE": str(temp / "held.txt")})
            try:
                deadline = time.monotonic() + 30
                while not (temp / "held.txt").exists() and time.monotonic() < deadline:
                    time.sleep(0.2)
                proc = run_helper(temp, "-WaitPid", "99999999", "-Package", str(temp / "missing.exe"),
                                  "-Destination", str(temp), "-Executable", str(temp / "x.exe"),
                                  "-Mode", "Setup", "-Version", "9.9.9")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                log = (temp / "PT2VHF-Mesh-Analyzer-update-helper.log").read_text(encoding="utf-8-sig")
                self.assertIn("outro atualizador ja esta rodando", log)
                self.assertFalse((temp / "PT2VHF-Mesh-Analyzer-update-result.txt").exists())
            finally:
                hold.kill()
                hold.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
