#!/usr/bin/env python3
"""Publica uma versão do Mesh Analyzer no PT2VHF-Site (#276), chamado pelo job publish_site do CI.

Não há um segundo mecanismo: este script só marca a versão no updates.json do site e roda o
scripts/sync_mesh_release.py do próprio site, que baixa a release do GitHub, confere tamanho e
SHA-256, troca os arquivos de downloads/mesh-analyzer e atualiza a entrada "mesh" do manifesto.
O commit e o push ficam no workflow.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def parse(version):
    return tuple(int(x) for x in version.split("."))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", required=True)
    ap.add_argument("--site-dir", required=True)
    opts = ap.parse_args(argv)
    version = opts.version.strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("versão inválida: " + version)
    site = Path(opts.site_dir).resolve()
    manifest = site / "updates.json"
    sync = site / "scripts" / "sync_mesh_release.py"
    if not manifest.is_file() or not sync.is_file():
        sys.exit("checkout do site incompleto: falta updates.json ou scripts/sync_mesh_release.py")
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    item = doc["products"]["mesh"]
    current = str(item.get("version") or "0.0.0")
    if re.fullmatch(r"\d+\.\d+\.\d+", current) and parse(current) > parse(version):
        sys.exit("o site já tem a versão " + current + "; não retrocede para " + version)
    item["developmentVersion"] = version
    manifest.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    subprocess.run([sys.executable, str(sync)], cwd=str(site), check=True)
    item = json.loads(manifest.read_text(encoding="utf-8"))["products"]["mesh"]
    files = item.get("files") or []
    if item.get("version") != version or len(files) != 6:
        sys.exit("o sync do site não publicou a versão " + version + " com os seis pacotes")
    print("mesh " + version + ": " + ", ".join(str(f.get("name")) for f in files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
