"""#276: publicação no site pelo CI reaproveita o script do próprio site (sem segundo mecanismo)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "publish_mesh_to_site.py"

FAKE_SYNC = r'''
import json
from pathlib import Path
root = Path(__file__).resolve().parents[1]
doc = json.loads((root / "updates.json").read_text(encoding="utf-8"))
item = doc["products"]["mesh"]
v = item["developmentVersion"]
item["version"] = v
item["files"] = [{"name": "PT2VHF-Mesh-Analyzer-v%s-%d" % (v, i), "size": 1} for i in range(6)]
(root / "updates.json").write_text(json.dumps(doc), encoding="utf-8")
'''


def site(version="0.7.7", sync=FAKE_SYNC):
    d = Path(tempfile.mkdtemp())
    (d / "scripts").mkdir()
    (d / "scripts" / "sync_mesh_release.py").write_text(sync, encoding="utf-8")
    (d / "updates.json").write_text(json.dumps({"products": {"mesh": {"version": version, "files": []}}}),
                                    encoding="utf-8")
    return d


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=60)


class PublishTest(unittest.TestCase):
    def test_sets_development_version_and_runs_site_sync(self):
        d = site()
        proc = run("--version", "0.7.8", "--site-dir", str(d))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        item = json.loads((d / "updates.json").read_text(encoding="utf-8"))["products"]["mesh"]
        self.assertEqual((item["version"], item["developmentVersion"], len(item["files"])), ("0.7.8", "0.7.8", 6))

    def test_refuses_to_go_back(self):
        d = site("0.7.9")
        self.assertNotEqual(run("--version", "0.7.8", "--site-dir", str(d)).returncode, 0)

    def test_refuses_invalid_version(self):
        self.assertNotEqual(run("--version", "0.7.8;rm", "--site-dir", str(site())).returncode, 0)

    def test_fails_when_sync_did_not_publish(self):
        d = site(sync="pass\n")
        proc = run("--version", "0.7.8", "--site-dir", str(d))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("não publicou", proc.stderr)


if __name__ == "__main__":
    unittest.main()
