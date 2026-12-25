"""Regression of environment isolation and actual shipped onefile runtime."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from mesh_analyzer import __version__
from mesh_analyzer.updater import UpdateManager, restart_environment

class RuntimeTests(unittest.TestCase):
    def test_environment_is_independent_without_mutating_parent(self):
        env={'_PYI_APPLICATION_HOME_DIR':'missing-mei','_PYI_ARCHIVE_FILE':'app.exe',
             '_PYI_PARENT_PROCESS_LEVEL':'1','_MEIPASS2':'old-mei',
             'Path':'normal-path','LOCALAPPDATA':'profile','PT2VHF_MESH_DATA':'custom'}
        clean=restart_environment(env)
        self.assertFalse(any(k.startswith('_PYI_') or k=='_MEIPASS2' for k in clean))
        self.assertEqual(clean['PYINSTALLER_RESET_ENVIRONMENT'],'1')
        self.assertEqual(clean['PT2VHF_MESH_DATA'],'custom')
        self.assertIn('_PYI_ARCHIVE_FILE',env)

    def test_verified_portable_is_extracted_into_new_temp_folder(self):
        # #276: pacote numa pasta nova em %TEMP%, tamanho e SHA-256 do manifesto conferidos.
        import hashlib, io, zipfile
        from unittest.mock import patch
        from mesh_analyzer.updater import release_assets
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w') as z:z.writestr('PT2VHF-Mesh-Analyzer.exe',b'verified-package')
        package=archive.getvalue();name=release_assets(__version__)['portable']
        class Response(io.BytesIO):
            @property
            def headers(self):return {'Content-Length':str(len(self.getvalue()))}
        class Monitor:
            _result={"assets":[{"name":name,"url":"https://www.pt2vhf.com/downloads/mesh-analyzer/"+name,
                "sha256":hashlib.sha256(package).hexdigest(),"size":len(package),"counterKey":"win-portable-x64"}]}
            def status(self):return {'current':'0.0.1'}
        with tempfile.TemporaryDirectory(prefix='custom profile ') as d:
            temp=Path(d)/'temp';temp.mkdir()
            manager=UpdateManager(Path(d)/'perfil',Monitor(),executable=Path(d)/'PT2VHF-Mesh-Analyzer.exe',temp_dir=temp)
            with patch('mesh_analyzer.updater.open_no_redirect',side_effect=lambda *a,**k:Response(package)):
                manager._download(__version__,'portable',name)
            self.assertEqual(manager.status()['phase'],'verified',manager.status())
            self.assertEqual(manager._package.read_bytes(),b'verified-package')
            self.assertTrue(manager._package.parent.name.startswith('pt2vhf_mesh_update_'))
            self.assertEqual(manager._package.parent.parent,temp)
            self.assertFalse((Path(d)/'perfil'/'updates').exists())

    def test_previous_failure_is_distinguished_from_current_version(self):
        class Monitor:
            def status(self):return {'current':__version__}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'update_complete.json'
            path.write_text(json.dumps({'status':'failed','version':'0.6.26','error':'health timeout'}))
            manager=UpdateManager(d,Monitor(),executable=Path(d)/'app.exe')
            info=manager.notice()['notice']
            self.assertTrue(info['historical'])
            self.assertEqual(info['current_version'],__version__)
            self.assertEqual(info['status'],'failed')
            self.assertTrue(path.exists()) # keep evidence until user dismisses

@unittest.skipUnless(os.name=='nt' and os.environ.get('MESH_PACKAGED_EXE'), 'Post-build Windows packaged EXE')
class PackagedPortableTests(unittest.TestCase):
    def test_real_portable_replacement_by_helper(self):
        # #276: o EXE portátil de verdade é trocado pelo apply-update.ps1 e reaberto.
        with tempfile.TemporaryDirectory(prefix='mesh portable upgrade ') as folder:
            root=Path(folder);app=root/'app';app.mkdir();temp=root/'temp';temp.mkdir()
            target=app/'PT2VHF-Mesh-Analyzer.exe'
            shutil.copyfile(os.environ['MESH_PACKAGED_EXE'],target)
            candidate=root/'candidate.exe';shutil.copyfile(target,candidate)
            with open(candidate,'ab') as f:f.write(b'\0new')   # bytes diferentes, como uma versão nova
            helper=Path(__file__).resolve().parents[1]/'windows'/'apply-update.ps1'
            # Reproduce a stale frozen runtime, without relying on a living _MEI.
            env={**os.environ,'TEMP':str(temp),'TMP':str(temp),'_PYI_ARCHIVE_FILE':str(target),
                 '_PYI_APPLICATION_HOME_DIR':str(root/'removed_MEI'),
                 '_PYI_PARENT_PROCESS_LEVEL':'1','_MEIPASS2':str(root/'removed_MEI')}
            proc=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
                '-File',str(helper),'-WaitPid','99999999','-Package',str(candidate),'-Destination',str(app),
                '-Executable',str(target),'-Mode','Portable','-Version',__version__],
                env=env,capture_output=True,text=True,timeout=180)
            try:
                log=(temp/'PT2VHF-Mesh-Analyzer-update-helper.log').read_text(encoding='utf-8-sig')
                self.assertEqual(proc.returncode,0,proc.stderr+log)
                result=(temp/'PT2VHF-Mesh-Analyzer-update-result.txt').read_text(encoding='utf-8-sig').splitlines()
                self.assertEqual(result[:2],['ok',__version__],log)
                self.assertEqual(target.read_bytes(),candidate.read_bytes())
                self.assertTrue((app/'PT2VHF-Mesh-Analyzer.exe.previous').exists())
                self.assertIn('abrindo: '+str(target),log)
            finally:
                time.sleep(3)
                subprocess.run(['powershell.exe','-NoProfile','-Command',
                    'Get-Process -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $env:MESH_TEST_TARGET} | Stop-Process -Force'],
                    env={**os.environ,'MESH_TEST_TARGET':str(target)},capture_output=True,timeout=15)
                time.sleep(1)


if __name__ == '__main__':
    unittest.main()
