"""Windows end-to-end: old frozen app -> real apply-update.ps1 (#276) -> fresh onefile app.

Uses a tiny frozen fixture in place of the GUI/radio application. The old copy opens the
helper as its child (Popen, like the app) and exits; the helper replaces the EXE at the SAME
path and reopens it. The new process must get its own _MEI folder, not the old one.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HELPER = Path(__file__).resolve().parents[1] / "windows" / "apply-update.ps1"

FIXTURE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
root=Path(os.environ['MESH_FIXTURE_ROOT'])
if len(sys.argv)>1 and sys.argv[1]=='parent':
    (root/'old.json').write_text(json.dumps({'mei':sys._MEIPASS}))
    subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
        '-File',str(root/'apply-update.ps1'),'-WaitPid',str(os.getpid()),'-Package',str(root/'candidate.exe'),
        '-Destination',str(root/'dist'),'-Executable',sys.executable,'-Mode','Portable','-Version','0.6.21'],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP,close_fds=True)
    time.sleep(2)
    sys.exit(0)
(root/'child.json').write_text(json.dumps({'mei':sys._MEIPASS,'exists':Path(sys._MEIPASS).is_dir(),
    'meipass2':os.environ.get('_MEIPASS2'),'pyi':[k for k in os.environ if k.startswith('_PYI_')]}))
time.sleep(30)
'''


@unittest.skipUnless(os.name == 'nt', 'Real frozen restart requires Windows')
class FrozenRestartTests(unittest.TestCase):
    def test_portable_replacement_and_restart_survive_old_mei_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='mesh restart ') as folder:
            root = Path(folder)
            src = root / 'fixture.py'
            src.write_text(FIXTURE)
            build = subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile',
                                    '--name', 'MeshRestartFixture', '--distpath', str(root / 'dist'),
                                    '--workpath', str(root / 'build'), '--specpath', str(root), str(src)],
                                   capture_output=True, text=True, timeout=300)
            self.assertEqual(build.returncode, 0, build.stderr[-3000:])
            target = root / 'dist' / 'MeshRestartFixture.exe'
            (root / 'candidate.exe').write_bytes(target.read_bytes())
            shutil.copy2(HELPER, root / 'apply-update.ps1')
            env = {**os.environ, 'MESH_FIXTURE_ROOT': str(root), 'TEMP': str(root), 'TMP': str(root)}
            try:
                old = subprocess.Popen([str(target), 'parent'], env=env)
                self.assertEqual(old.wait(timeout=60), 0)
                result = root / 'PT2VHF-Mesh-Analyzer-update-result.txt'
                child = root / 'child.json'
                deadline = time.monotonic() + 150
                while time.monotonic() < deadline and not child.exists():
                    time.sleep(0.3)
                log = root / 'PT2VHF-Mesh-Analyzer-update-helper.log'
                details = log.read_text(encoding='utf-8-sig', errors='replace') if log.exists() else '(sem log)'
                self.assertTrue(child.exists(), 'O atualizador não reabriu o programa: ' + details)
                self.assertEqual(result.read_text(encoding='utf-8-sig').splitlines()[0], 'ok', details)
                self.assertIn('abrindo:', details)
                data = json.loads(child.read_text())
                self.assertTrue(data['exists'])
                self.assertNotEqual(data['mei'], json.loads((root / 'old.json').read_text())['mei'])
                self.assertIsNone(data['meipass2'])
                self.assertTrue((root / 'dist' / 'MeshRestartFixture.exe.previous').exists())
            finally:
                # Restrict cleanup to the disposable fixture's exact executable.
                command = ("Get-Process -Name MeshRestartFixture -ErrorAction SilentlyContinue | "
                           "Where-Object {$_.Path -eq $env:MESH_FIXTURE_EXE} | Stop-Process -Force")
                subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
                               env={**os.environ, 'MESH_FIXTURE_EXE': str(target)}, capture_output=True, timeout=15)
                time.sleep(1)


if __name__ == '__main__':
    unittest.main()
