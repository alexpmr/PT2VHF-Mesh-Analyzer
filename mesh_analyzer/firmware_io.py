"""#223: entrada e saída da atualização de firmware (rede, disco, serial, esptool).

Tudo o que decide *qual* arquivo gravar fica em ``firmware.py`` (sem I/O).
Aqui ficam só as operações com efeito: baixar de URL aprovada com HTTPS
verificado, conferir tamanho e SHA-256, guardar em cache, pôr o rádio no
bootloader (toque de 1200 bps), copiar UF2 e chamar o esptool.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import string
import sys
import time
import urllib.request
import zipfile

from . import firmware

USER_AGENT = "PT2VHF-Mesh-Analyzer-firmware"
MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_JSON = 8 * 1024 * 1024


def ssl_context():
    """Contexto HTTPS com verificação sempre ligada (ver #218).

    Usa as CAs do sistema; se o Python não tiver nenhuma (Python do python.org
    no macOS sem ``Install Certificates.command``), usa o certifi quando
    estiver instalado. Nunca desliga a verificação.
    """
    ctx = ssl.create_default_context()
    try:
        empty = not ctx.cert_store_stats().get("x509_ca")
    except Exception:
        empty = False
    if empty:
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


class _NoUnapprovedRedirect(urllib.request.HTTPRedirectHandler):
    """Segue redirecionamentos só para hosts aprovados (ex.: GitHub → objects.githubusercontent)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        firmware.approved_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(context=None):
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=context or ssl_context()),
        _NoUnapprovedRedirect())


def fetch_json(url, opener=None, timeout=20):
    firmware.approved_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    with (opener or _opener()).open(req, timeout=timeout) as resp:
        firmware.approved_url(resp.geturl())
        data = resp.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValueError("Resposta grande demais do catálogo de firmware")
    return json.loads(data.decode("utf-8"))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file(path, size=None, sha256=None):
    """Confere tamanho e SHA-256 publicados; levanta ValueError se divergir."""
    path = Path(path)
    if size is not None and path.stat().st_size != int(size):
        raise ValueError("Tamanho do arquivo diferente do publicado")
    if sha256:
        if not re.fullmatch(r"[0-9a-f]{64}", str(sha256).lower()):
            raise ValueError("SHA-256 publicado inválido")
        if sha256_file(path) != str(sha256).lower():
            raise ValueError("SHA-256 divergente: o arquivo foi descartado")
    return True


def cache_dir(profile):
    path = Path(profile) / "firmware" / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def download(url, dest, size=None, sha256=None, report=None, cancelled=None,
             opener=None, max_size=MAX_DOWNLOAD):
    """Baixa ``url`` para ``dest`` (via .part) e confere tamanho/SHA-256.

    Se ``dest`` já existe e confere, reaproveita o cache sem rede.
    """
    firmware.approved_url(url)
    dest = Path(dest)
    if dest.is_file():
        try:
            verify_file(dest, size, sha256)
            if size is not None or sha256:
                if report:
                    report(dest.stat().st_size, dest.stat().st_size)
                return {"path": str(dest), "cached": True, "sha256": sha256_file(dest)}
        except ValueError:
            pass
        dest.unlink(missing_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = Path(str(dest) + ".part")
    h = hashlib.sha256()
    count = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with (opener or _opener()).open(req, timeout=30) as resp, partial.open("wb") as out:
            firmware.approved_url(resp.geturl())
            total = int(resp.headers.get("Content-Length") or 0)
            if total > max_size:
                raise ValueError("Arquivo de firmware maior que o limite seguro")
            while True:
                if cancelled and cancelled.is_set():
                    raise RuntimeError("Download cancelado")
                chunk = resp.read(131072)
                if not chunk:
                    break
                count += len(chunk)
                if count > max_size:
                    raise ValueError("Arquivo de firmware maior que o limite seguro")
                h.update(chunk)
                out.write(chunk)
                if report:
                    report(count, total or size or 0)
        digest = h.hexdigest()
        if size is not None and count != int(size):
            raise ValueError("Tamanho do arquivo diferente do publicado")
        if sha256 and digest != str(sha256).lower():
            raise ValueError("SHA-256 divergente: o arquivo foi descartado")
        os.replace(partial, dest)
        return {"path": str(dest), "cached": False, "sha256": digest}
    finally:
        partial.unlink(missing_ok=True)


def extract_from_zip(zip_path, member, dest):
    """Extrai um único arquivo de um .zip de release, sem caminhos relativos."""
    name = Path(member).name
    if name != member or not re.fullmatch(r"[A-Za-z0-9_.+-]+", name):
        raise ValueError("Nome de arquivo inválido no pacote")
    with zipfile.ZipFile(zip_path) as zf:
        matches = [i for i in zf.infolist() if Path(i.filename).name == name and not i.is_dir()]
        if not matches:
            raise LookupError("Arquivo " + name + " não está no pacote da versão")
        info = matches[0]
        if info.file_size > MAX_DOWNLOAD:
            raise ValueError("Arquivo grande demais dentro do pacote")
        dest = Path(dest)
        tmp = Path(str(dest) + ".part")
        with zf.open(info) as src, tmp.open("wb") as out:
            shutil.copyfileobj(src, out)
        os.replace(tmp, dest)
    return str(dest)


# --- bootloader e UF2 -----------------------------------------------------------

def touch_1200bps(port, serial_module=None):
    """Abre a porta a 1200 bps e fecha: nRF52 (Adafruit) e RP2040 entram no bootloader."""
    if serial_module is None:
        import serial as serial_module
    conn = serial_module.Serial()
    conn.port = port
    conn.baudrate = 1200
    try:
        conn.open()
        try:
            conn.dtr = False
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def candidate_mount_roots(platform=None, env=None):
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform.startswith("win"):
        return [Path(letter + ":\\") for letter in string.ascii_uppercase[3:]]
    if platform == "darwin":
        return [Path("/Volumes")]
    user = env.get("USER") or env.get("LOGNAME") or ""
    roots = [Path("/media") / user, Path("/run/media") / user, Path("/media"), Path("/mnt")]
    return [r for r in roots if str(r) not in ("/media/", "/run/media/")]


def find_uf2_drives(roots=None):
    """Unidades de bootloader UF2 montadas (têm INFO_UF2.TXT na raiz)."""
    found = []
    for root in roots if roots is not None else candidate_mount_roots():
        root = Path(root)
        options = [root]
        try:
            if root.is_dir() and not (root / "INFO_UF2.TXT").is_file():
                options = [p for p in root.iterdir() if p.is_dir()]
        except OSError:
            continue
        for path in options:
            info = path / "INFO_UF2.TXT"
            try:
                if info.is_file():
                    found.append({"path": str(path),
                                  "info": firmware.parse_uf2_info(info.read_text("utf-8", "replace")[:4096])})
            except OSError:
                continue
    return found


def wait_uf2_drive(timeout=40, roots=None, sleeper=time.sleep, clock=time.monotonic,
                   cancelled=None):
    deadline = clock() + timeout
    while True:
        drives = find_uf2_drives(roots)
        if drives:
            return drives
        if clock() >= deadline:
            return []
        if cancelled and cancelled.is_set():
            raise RuntimeError("Gravação cancelada")
        sleeper(1)


def copy_uf2(source, drive, report=None):
    """Copia o .uf2 para a unidade; o rádio reinicia sozinho ao terminar."""
    source = Path(source)
    total = source.stat().st_size
    target = Path(drive) / source.name
    done = 0
    try:
        with source.open("rb") as src, target.open("wb") as out:
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if report:
                    report(done, total)
            out.flush()
            try:
                os.fsync(out.fileno())
            except OSError:
                pass
    except OSError:
        # O bootloader desmonta a unidade assim que recebe o último bloco;
        # erro depois de escrever tudo não é falha.
        if done < total:
            raise
    return done


# --- esptool --------------------------------------------------------------------

class _ProgressLogger:
    """Logger do esptool 5 que repassa a barra de progresso e guarda as mensagens."""

    def __init__(self, report=None, lines=None):
        self.report = report
        self.lines = lines if lines is not None else []

    def _add(self, text):
        text = str(text).strip()
        if text:
            self.lines.append(text[:300])
            del self.lines[:-80]

    def print(self, *args, **kwargs):
        self._add(" ".join(str(a) for a in args))

    def note(self, message):
        self._add("Nota: " + str(message))

    def warning(self, message):
        self._add("Aviso: " + str(message))

    warn = warning

    def error(self, message):
        self._add("Erro: " + str(message))

    err = error

    def debug(self, *args):
        pass

    def stage(self, finish=False):
        pass

    def set_verbosity(self, verbosity):
        pass

    def progress_bar(self, cur_iter, total_iters, prefix="", suffix="", bar_length=30):
        if self.report:
            self.report(int(cur_iter), int(total_iters or 0), str(prefix).strip())

    def progress(self, *args, **kwargs):
        pass

    def hint(self, *args, **kwargs):
        pass

    def die(self, message, exit_code=2):
        self._add(message)
        raise RuntimeError(str(message))

    def __getattr__(self, name):
        return lambda *a, **k: None


def run_esptool(argv, report=None, lines=None):
    """Executa o esptool no mesmo processo (funciona também no executável empacotado)."""
    import esptool
    from esptool.logger import log
    custom = _ProgressLogger(report, lines)
    previous = getattr(type(log), "instance", None)
    try:
        log.set_logger(custom)
    except Exception:
        pass
    try:
        esptool.main(list(argv))
    except SystemExit as exc:
        if exc.code not in (0, None):
            raise RuntimeError("esptool terminou com código " + str(exc.code))
    finally:
        try:
            if previous is not None:
                log.set_logger(previous)
        except Exception:
            pass
    return custom.lines


def esptool_version():
    try:
        import esptool
        return str(getattr(esptool, "__version__", "?"))
    except Exception as exc:
        return "indisponível (" + type(exc).__name__ + ")"


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), "utf-8")
    os.replace(tmp, path)
    return str(path)


def read_bytes_limited(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Conteúdo grande demais")
    return io.BytesIO(data)
