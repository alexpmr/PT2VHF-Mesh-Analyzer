"""Verified, opt-in Windows update staging and detached replacement.

No updater ever replaces an executable while its Python/Windows process is alive.
Only HTTPS assets on the official PT2VHF site are accepted.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

from .net import ssl_context

OFFICIAL_SITE = "https://www.pt2vhf.com"
OFFICIAL_API = OFFICIAL_SITE + "/update.php?product=mesh"
RELEASE_BASE = OFFICIAL_SITE + "/downloads/mesh-analyzer/"
COUNTER_API = OFFICIAL_SITE + "/download.php"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
CHECKSUM_RE = re.compile(r"^([A-Fa-f0-9]{64})\s+\*?([A-Za-z0-9_.-]+)$")
MAX_SIZE = 100 * 1024 * 1024

def restart_environment(environment=None):
    """Detach external programs from a frozen app's temporary runtime."""
    source=os.environ if environment is None else environment
    clean={k:v for k,v in source.items()
           if not k.upper().startswith('_PYI_') and k.upper()!='_MEIPASS2'}
    clean['PYINSTALLER_RESET_ENVIRONMENT']='1'
    return clean


# #276: atualização no padrão do PT2VHF SAT Tool v1.10.2. O atualizador externo é o
# windows/apply-update.ps1, empacotado no EXE e copiado para a pasta do download antes de rodar.
UPDATER_UA = "PT2VHF-Mesh-Analyzer-updater"
MAX_MANIFEST_BYTES = 2_000_000
MANUAL_DOWNLOAD_URL = OFFICIAL_SITE + "/mesh"
RESULT_FILE = "PT2VHF-Mesh-Analyzer-update-result.txt"
PENDING_FILE = "PT2VHF-Mesh-Analyzer-update-pending.json"
HELPER_LOG = "PT2VHF-Mesh-Analyzer-update-helper.log"
HELPER_OUTPUT = "PT2VHF-Mesh-Analyzer-update-helper.out"
SETUP_LOG = "PT2VHF-Mesh-Analyzer-setup.log"


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Redirecionamento bloqueado: só www.pt2vhf.com responde diretamente")


def open_no_redirect(request, timeout):
    """Abre a URL sem seguir redirecionamento (consulta e download do OTA)."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl_context()), _RefuseRedirect)
    return opener.open(request, timeout=timeout)


def fetch_manifest(url=OFFICIAL_API, timeout=20):
    """Consulta update.php: sem redirecionamento, User-Agent do atualizador, até 2 MB."""
    request = urllib.request.Request(url, headers={"User-Agent": UPDATER_UA, "Accept": "application/json"})
    with open_no_redirect(request, timeout) as response:
        data = response.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("Manifesto excede o limite de tamanho")
    return json.loads(data.decode("utf-8"))


def helper_script_path():
    """apply-update.ps1 empacotado (PyInstaller) ou do repositório (desenvolvimento)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "windows" / "apply-update.ps1"


def update_script_args(helper, *, pid, package, destination, exe, portable, version=""):
    """Linha de comando do apply-update.ps1, igual à do SAT Tool."""
    # ntpath: o comando é sempre do Windows, inclusive quando os testes rodam no Linux ou no macOS.
    shell = ntpath.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return [str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(helper),
            "-WaitPid", str(pid), "-Package", str(package), "-Destination", str(destination),
            "-Executable", str(exe), "-Mode", "Portable" if portable else "Setup", "-Version", str(version)]


def helper_creation_flags(breakaway=True):
    """Console OCULTO, nunca DETACHED_PROCESS: sem entrada/saída válidas o PowerShell saía antes da 1ª linha."""
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    if breakaway:
        flags |= getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    return flags


def _temp(temp_dir=None):
    return Path(temp_dir or tempfile.gettempdir())


def start_update_helper(args, workdir, temp_dir=None, popen=None):
    """Abre o atualizador independente; stdout/stderr vão para %TEMP% (erros do próprio PowerShell)."""
    popen = popen or subprocess.Popen
    with open(_temp(temp_dir) / HELPER_OUTPUT, "ab") as out:
        common = dict(stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True,
                      cwd=str(workdir), env=restart_environment())
        try:
            proc = popen(args, creationflags=helper_creation_flags(True), **common)
        except OSError:
            # Alguns ambientes proíbem sair do job: tenta sem CREATE_BREAKAWAY_FROM_JOB.
            proc = popen(args, creationflags=helper_creation_flags(False), **common)
    return proc.pid


def read_update_result(temp_dir=None):
    """Resultado da última atualização externa (status, versão, detalhe); o arquivo é removido."""
    path = _temp(temp_dir) / RESULT_FILE
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        path.unlink()
    except OSError:
        return None
    lines += ["", "", ""]
    return lines[0].strip(), lines[1].strip(), lines[2].strip()


def mark_update_pending(version, temp_dir=None):
    """Anota a atualização em andamento antes de fechar o app (diagnóstico na abertura seguinte)."""
    try:
        (_temp(temp_dir) / PENDING_FILE).write_text(json.dumps({"version": str(version), "at": time.time()}),
                                                    encoding="utf-8")
    except OSError:
        pass


def check_pending_update(current_version, temp_dir=None):
    """Atualização anotada que não deixou resultado: (versão alvo, últimas 8 linhas do log do atualizador).

    None quando não havia nada, quando passou de 2 dias ou quando a versão aberta já é a nova.
    O arquivo de pendência é removido.
    """
    folder = _temp(temp_dir)
    path = folder / PENDING_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        return None
    target = str(data.get("version", ""))
    if not target or time.time() - float(data.get("at", 0)) > 2 * 86400 or target == str(current_version):
        return None
    try:
        lines = (folder / HELPER_LOG).read_text(encoding="utf-8-sig", errors="replace").splitlines()[-8:]
    except OSError:
        lines = []
    return target, lines


def selftest_request(environ=None):
    """CI (#276): PT2VHF_SELFTEST_OTA faz o próprio app instalado aplicar aquele Setup pelo caminho do OTA.

    As variáveis são removidas, para o programa reaberto não repetir o teste.
    """
    env = os.environ if environ is None else environ
    package = env.pop("PT2VHF_SELFTEST_OTA", None)
    version = env.pop("PT2VHF_SELFTEST_OTA_VERSION", None)
    delay = env.pop("PT2VHF_SELFTEST_OTA_DELAY_MS", None)
    if not package:
        return None
    try:
        seconds = int(delay) / 1000 if delay else 15.0
    except ValueError:
        seconds = 15.0
    return Path(package), str(version or ""), float(seconds)



def run_selftest_ota(manager, shutdown, request, sleep=time.sleep):
    """CI: espera o app abrir e aplica o Setup pelo mesmo caminho do OTA (atualizador + fechamento)."""
    package, version, delay = request
    sleep(delay)
    try:
        manager.launch_package(package, "setup", version)
    except Exception as exc:
        manager._record_update_error("selftest", type(exc).__name__ + ": " + str(exc))
        return
    shutdown()

def release_assets(tag):
    if not VERSION_RE.fullmatch(str(tag)):
        raise ValueError("Versão remota inválida")
    stem = "PT2VHF-Mesh-Analyzer-v" + tag
    return {
        "setup": f"{stem}-Setup-Win10-Win11-x64.exe",
        "portable": f"{stem}-Portable-Win10-Win11-x64.zip",
    }


def parse_checksums(document, filename):
    lines = document.splitlines()
    for line in lines:
        found = CHECKSUM_RE.fullmatch(line.strip())
        if found and found.group(2) == filename:
            return found.group(1).lower()
    raise ValueError("SHA256 do pacote não consta do arquivo oficial")


def deployment_mode(executable=None):
    exe = Path(executable or sys.executable).resolve()
    if not getattr(sys, "frozen", False) and executable is None:
        raise RuntimeError("Atualização interna disponível somente no aplicativo Windows empacotado")
    if os.name != "nt" and executable is None:
        raise RuntimeError("Atualização direta disponível apenas no Windows")
    standard = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / \
        "Programs" / "PT2VHF Mesh Analyzer" / "PT2VHF-Mesh-Analyzer.exe"
    # Inno Setup may remember a user-selected installation directory.
    # Treat a folder with an actual Inno uninstaller as Setup even if the
    # install path differs from DefaultDirName.
    installed=(exe.parent/"unins000.exe").is_file() and (exe.parent/"unins000.dat").is_file()
    return "setup" if exe == standard.resolve() or installed else "portable"


def approved_asset_url(url, version, name):
    expected = RELEASE_BASE + name
    if url != expected:
        raise ValueError("Endereço do pacote não corresponde à release oficial")
    return url


def stream_verified(url, dest, expected_sha, expected_size=None, max_size=MAX_SIZE, report=None, cancelled=None):
    """Baixa sem redirecionamento, confere Content-Length, tamanho e SHA-256 do manifesto; divergência apaga."""
    if not isinstance(expected_sha,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha):
        raise ValueError("SHA256 esperado inválido")
    if expected_size is not None and (type(expected_size) is not int or not 0 < expected_size <= max_size):
        raise ValueError("Tamanho publicado inválido")
    partial = Path(str(dest) + ".part")
    h = hashlib.sha256()
    count = 0
    try:
        req = urllib.request.Request(url,headers={"User-Agent":UPDATER_UA})
        with open_no_redirect(req,22) as resp, partial.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or expected_size or 0)
            if expected_size is not None and total != expected_size:
                raise ValueError("Tamanho do pacote diverge do manifesto do site")
            if total > max_size:raise ValueError("Pacote excede o tamanho seguro")
            limit = expected_size if expected_size is not None else max_size
            while True:
                if cancelled and cancelled.is_set():raise RuntimeError("Download cancelado")
                chunk = resp.read(131072)
                if not chunk:break
                if cancelled and cancelled.is_set():raise RuntimeError("Download cancelado")
                count += len(chunk)
                if count > limit:raise ValueError("Pacote excede o tamanho publicado")
                h.update(chunk)
                out.write(chunk)
                if report:report(count,total)
        if expected_size is not None and count != expected_size:
            raise ValueError("Tamanho do pacote diverge do manifesto do site")
        if h.hexdigest() != expected_sha:
            raise ValueError("SHA256 divergente: atualização cancelada")
        os.replace(partial,dest)
        return count
    finally:
        partial.unlink(missing_ok=True)


class UpdateManager:
    """Single verified download shared between clients; installed on user
    confirmation or, with auto_update on, by AutoUpdater (#230). #276: pacote numa pasta
    nova em %TEMP% e instalação pelo apply-update.ps1, no padrão do SAT Tool."""
    def __init__(self,profile,monitor,executable=None,temp_dir=None):
        self.profile=Path(profile)
        self.monitor=monitor
        self.executable=Path(executable or sys.executable).resolve()
        self.temp_dir=Path(temp_dir) if temp_dir else None
        self._lock=threading.RLock()
        self._phase="idle"
        self._error=None
        self._size=0
        self._received=0
        self._version=None
        self._mode=None
        self._package=None
        self._busy=None
        self._cancel=threading.Event()
        self.restart_arguments=[]
        # Resultado da tentativa anterior, lido uma vez na abertura (o arquivo é apagado).
        current=monitor.status().get("current")
        self.last_result=read_update_result(self.temp_dir)
        self.last_pending=None if self.last_result else check_pending_update(current,self.temp_dir)
        self._dismissed=False

    def status(self):
        with self._lock:
            return {"success":True,"phase":self._phase,"error":self._error,
                    "received":self._received,"total":self._size,
                    "version":self._version,"mode":self._mode}

    def _current_notice(self):
        current=self.monitor.status()["current"]
        if self.last_result:
            state,version,detail=self.last_result
            if state=="ok":
                return {"status":"installed","version":version or current,"current_version":current}
            return {"status":"failed","version":version,"current_version":current,"historical":False,
                    "error":detail or "desconhecido","manual_url":MANUAL_DOWNLOAD_URL,
                    "setup_log":"%TEMP%\\"+SETUP_LOG}
        if self.last_pending:
            version,lines=self.last_pending
            return {"status":"failed","version":version,"current_version":current,"historical":False,
                    "error":"A atualização para a versão "+version+" não deixou resultado. Últimas linhas do atualizador:\n"+
                            ("\n".join(lines) if lines else "(sem registro)"),
                    "manual_url":MANUAL_DOWNLOAD_URL}
        return None

    def notice(self):
        if not self._dismissed:
            found=self._current_notice()
            if found:return {"success":True,"notice":found}
        # Atualizador das versões até a 0.7.7: grava update_complete.json no perfil.
        path=self.profile/"update_complete.json"
        try:
            obj=json.loads(path.read_text(encoding="utf-8-sig"))
            current=self.monitor.status()["current"]
            same_version=obj.get("version")==current
            if obj.get("status") == "failed" or (same_version and obj.get("status") == "installed"):
                obj=dict(obj)
                obj["current_version"]=current
                obj["historical"]=obj.get("status")=="failed" and not same_version
                if obj.get("status")=="failed" and same_version:
                    # The attempted version is running now, so installation did occur.
                    obj["status"]="unverified"
                    obj["original_status"]="failed"
                return {"success":True,"notice":obj}
        except (OSError,TypeError,ValueError):pass
        return {"success":True,"notice":None}

    def dismiss(self):
        self._dismissed=True
        path=self.profile/"update_complete.json"
        try:
            obj=json.loads(path.read_text(encoding="utf-8-sig"))
            if obj.get("status") == "failed" or obj.get("version") == self.monitor.status()["current"]:
                path.unlink(missing_ok=True)
        except (OSError,TypeError,ValueError):pass
        return {"success":True}

    def start(self,version):
        status=self.monitor.status()
        if status.get("error") or not status.get("available") or status.get("latest")!=version:
            raise ValueError("Verifique novamente a atualização disponível")
        mode=deployment_mode()
        names=release_assets(version)
        filename=names[mode]
        assets=self.monitor._result.get("assets",[]) if self.monitor._result else []
        matches=[a for a in assets if a.get("name")==filename]
        if len(matches)!=1:raise ValueError("Pacote adequado ausente da release")
        approved_asset_url(matches[0].get("url"),version,filename)
        with self._lock:
            if self._phase in ("downloading","verified","installing"):
                if self._version == version:
                    return self.status()
                raise ValueError("Outra versão está em atualização; aguarde a conclusão")
            self._cancel.clear()
            self._phase="downloading"
            self._error=None
            self._version=version
            self._mode=mode
            self._size=0
            self._received=0
        self._busy=threading.Thread(target=self._download,
                                    args=(version,mode,filename),daemon=True,
                                    name="verified-update-download")
        self._busy.start()
        return self.status()

    def _download(self,version,mode,filename):
        try:
            folder=Path(tempfile.mkdtemp(prefix="pt2vhf_mesh_update_",dir=self.temp_dir))
            assets=self.monitor._result.get("assets",[]) if self.monitor._result else []
            matches=[a for a in assets if a.get("name")==filename]
            if len(matches)!=1:raise ValueError("Pacote oficial ausente do catálogo verificado")
            asset=matches[0]
            url=approved_asset_url(asset.get("url"),version,filename)
            expected=asset.get("sha256")
            size=asset.get("size")
            if not isinstance(expected,str) or not re.fullmatch(r"[0-9a-f]{64}",expected):
                raise ValueError("SHA-256 ausente ou inválido no catálogo")
            if type(size) is not int or size<=0:
                raise ValueError("Tamanho ausente ou inválido no catálogo")
            package=folder/filename
            def report(n,total):
                with self._lock:self._received=n;self._size=total
            stream_verified(url,package,expected,size,report=report,cancelled=self._cancel)
            if mode=="portable":
                candidate=folder/"PT2VHF-Mesh-Analyzer.exe"
                with zipfile.ZipFile(package) as z:
                    names=z.namelist()
                    if names != ["PT2VHF-Mesh-Analyzer.exe"]:
                        raise ValueError("Portable ZIP tem conteúdo inesperado")
                    info=z.getinfo(names[0])
                    if info.file_size>MAX_SIZE:raise ValueError("EXE extraído excede limite")
                    with z.open(names[0]) as src, candidate.open("wb") as dst:
                        copied=0
                        while True:
                            block=src.read(131072)
                            if not block:break
                            copied+=len(block)
                            if copied>MAX_SIZE:raise ValueError("EXE extraído excede limite")
                            dst.write(block)
                package=candidate
            with self._lock:
                self._package=package
                self._phase="verified"
        except Exception as exc:
            with self._lock:
                self._phase="cancelled" if self._cancel.is_set() else "error"
                self._error=None if self._cancel.is_set() else str(exc)[:240]

    def cancel(self):
        with self._lock:
            if self._phase!="downloading":
                raise ValueError("Só é possível cancelar durante o download")
            self._cancel.set()
            return self.status()

    def _record_update_error(self, phase, message):
        """Best-effort bounded diagnostics in the local profile."""
        try:
            self.profile.mkdir(parents=True, exist_ok=True)
            with (self.profile / "update.log").open("a", encoding="utf-8") as output:
                output.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) +
                             " " + str(phase)[:32] + ": " + str(message)[:300] + "\n")
        except OSError:
            pass

    def launch_package(self,package,mode,version,popen=None):
        """Copia o apply-update.ps1 para a pasta do pacote, abre-o e anota a pendência. O app sai em seguida."""
        if os.name!="nt":raise RuntimeError("Instalação interna requer Windows")
        package=Path(package)
        if package.suffix.lower()!=".exe" or not package.is_file():
            raise ValueError("Atualização requer pacote EXE verificado")
        script=helper_script_path()
        if not script.is_file():raise FileNotFoundError("Atualizador externo não incluído no pacote")
        helper=package.parent/"apply-update.ps1"
        import shutil
        shutil.copy2(script,helper)
        args=update_script_args(helper,pid=os.getpid(),package=package,destination=self.executable.parent,
                                exe=self.executable,portable=mode=="portable",version=version)
        try:
            pid=start_update_helper(args,package.parent,self.temp_dir,popen)
        except OSError as exc:
            self._record_update_error("launcher",type(exc).__name__+": "+str(exc))
            raise RuntimeError("Não foi possível iniciar o atualizador externo; consulte update.log.") from exc
        mark_update_pending(version,self.temp_dir)
        self._record_update_error("ota","atualizador iniciado: PID "+str(pid)+" · v"+str(version)+" · "+mode)
        with self._lock:
            self._phase="installing"
        return self.status()

    def launch(self):
        with self._lock:
            if self._phase!="verified" or self._package is None:
                raise ValueError("Download não foi verificado ou não está pronto")
            package,mode,version=self._package,self._mode,self._version
        return self.launch_package(package,mode,version)


RETRY_FAIL_S = 6 * 3600


class AutoUpdater:
    """#230: OTA automático no padrão do SDR Tool.

    Com a opção ligada (padrão), baixa a versão nova do site oficial, confere
    tamanho e SHA-256, fecha, instala e reabre sozinho. Só a gravação de firmware
    adia a instalação ("instala ao ficar livre", #261). Depois de
    uma falha, espera RETRY_FAIL_S antes de tentar a mesma versão de novo. Só
    atua no Windows empacotado; Linux, macOS e container continuam com o aviso.
    """
    TICK_S = 30
    DOWNLOAD_POLL_S = 2   # #252: com o download em curso, instala logo que ele termina
    SOON = ("downloading", "deferred")   # #252: falta pouco; adiado instala assim que ficar livre
    # #276: o SAT Tool tenta de novo a cada 60 s em operação crítica; aqui ficam os 2 s da #252, que
    # instalam logo que a operação termina (com 30 s o usuário via a instalação parada à toa).

    def __init__(self, manager, monitor, enabled, busy_reason, direct, shutdown=None, clock=time.time,
                 interrupts=None):
        self.manager = manager
        self.monitor = monitor
        self.enabled = enabled
        self.busy_reason = busy_reason
        self.interrupts = interrupts   # #261: o que a instalação interrompe, só para o log
        self.direct = direct
        self.shutdown = shutdown
        self.clock = clock
        self._lock = threading.RLock()
        self._state = "idle"
        self._detail = ""
        self._started = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self.import_runner_failure()

    @property
    def failed_path(self):
        return self.manager.profile / "update_failed.json"

    def failed(self):
        try:
            obj = json.loads(self.failed_path.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("version"), str):
                return obj
        except (OSError, TypeError, ValueError):
            pass
        return None

    def record_failure(self, version, error, at=None):
        try:
            self.manager.profile.mkdir(parents=True, exist_ok=True)
            self.failed_path.write_text(json.dumps({
                "version": str(version), "at": float(at if at is not None else self.clock()),
                "error": str(error or "")[:240]}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        self.manager._record_update_error("auto", "v" + str(version) + ": " + str(error or ""))

    def import_runner_failure(self):
        """A falha do auxiliar externo (app já fechado) vira espera antes de nova tentativa.

        Sem isso, o app reaberto com a versão antiga tentaria a mesma versão na hora, em laço.
        """
        last = getattr(self.manager, "last_result", None)
        if isinstance(last, tuple) and last[0] == "erro" and VERSION_RE.fullmatch(str(last[1])):
            self.record_failure(last[1], last[2] or "Instalação não concluída")
            return
        pending = getattr(self.manager, "last_pending", None)
        if isinstance(pending, tuple) and VERSION_RE.fullmatch(str(pending[0])):
            self.record_failure(pending[0], "Atualização sem resultado do atualizador")
            return
        path = self.manager.profile / "update_complete.json"
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, TypeError, ValueError):
            return
        if not isinstance(obj, dict) or obj.get("status") != "failed":
            return
        version = obj.get("version")
        if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
            return
        if version == self.monitor.status().get("current"):
            return
        at = obj.get("updated_at")
        at = float(at) if isinstance(at, (int, float)) and at > 0 else self.clock()
        known = self.failed()
        if not known or known.get("version") != version or float(known.get("at") or 0) < at:
            self.record_failure(version, obj.get("error") or "Instalação não confirmada", at)

    def status(self):
        with self._lock:
            out = {"state": self._state, "detail": self._detail}
        # #276: "Atualizando para X… NN%" no botão do cabeçalho.
        out["percent"] = None
        try:
            progress = self.manager.status()
            total, received = int(progress.get("total") or 0), int(progress.get("received") or 0)
            if out["state"] == "downloading" and total > 0:
                out["percent"] = max(0, min(100, received * 100 // total))
        except (AttributeError, TypeError, ValueError):
            pass
        failed = self.failed()
        if failed:
            out["failed_version"] = failed.get("version")
            out["retry_at"] = float(failed.get("at") or 0) + RETRY_FAIL_S
        return out

    def note(self, text):
        """#252: uma linha no update.log, para saber depois o que o OTA fez e por quê."""
        self.manager._record_update_error("ota", text)

    def _set(self, state, detail=""):
        detail = str(detail or "")[:200]
        with self._lock:
            changed = (state, detail) != (self._state, self._detail)
            self._state = state
            self._detail = detail
        if changed:
            self.note("estado " + state + (": " + detail if detail else ""))

    def tick(self):
        if not self.enabled():
            self._started = None
            return self._set("off")
        if not self.direct():
            return self._set("manual")
        info = self.monitor.status()
        version = info.get("latest")
        if info.get("error") or not info.get("available") or not version:
            return self._set("idle")
        failed = self.failed()
        if failed and failed.get("version") == version and \
                self.clock() - float(failed.get("at") or 0) < RETRY_FAIL_S:
            return self._set("waiting_retry", failed.get("error") or "")
        progress = self.manager.status()
        phase = progress.get("phase")
        mine = self._started == version and progress.get("version") == version
        if phase == "downloading":
            return self._set("downloading" if mine else "manual_download")
        if phase == "installing":
            return self._set("installing")
        if mine and phase in ("error", "cancelled"):
            self._started = None
            self.record_failure(version, progress.get("error") or "Download cancelado")
            return self._set("waiting_retry", progress.get("error") or "Download cancelado")
        if phase == "verified" and not mine:
            # Download iniciado pelo usuário: a própria interface instala.
            return self._set("manual_download")
        busy = self.busy_reason()
        if phase == "verified":
            if busy:
                return self._set("deferred", busy)
            try:
                work = self.interrupts() if self.interrupts else []
            except Exception:
                work = []
            if work:
                self.note("instalando com tarefas em andamento: " + ", ".join(work))
            try:
                self.manager.launch()
            except Exception as exc:
                self._started = None
                self.record_failure(version, str(exc))
                return self._set("waiting_retry", str(exc))
            self._set("installing")
            if self.shutdown:
                threading.Timer(0.8, self.shutdown).start()
            return None
        try:
            self.manager.start(version)
        except Exception as exc:
            self.record_failure(version, str(exc))
            return self._set("waiting_retry", str(exc))
        self._started = version
        return self._set("downloading")

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="auto-update", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def wake(self):
        """#252: o monitor chama ao terminar uma consulta; age na hora, sem esperar o ciclo."""
        self._wake.set()

    def interval(self):
        return self.DOWNLOAD_POLL_S if self._state in self.SOON else self.TICK_S

    def _loop(self):
        while True:
            self._wake.wait(self.interval())
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.tick()
            except Exception as exc:
                self._set("idle", str(exc))


def changelog_path():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "CHANGELOG.md"


def whats_new(version, path=None):
    """#230: título e itens da versão em execução, lidos do CHANGELOG empacotado."""
    try:
        text = Path(path or changelog_path()).read_text(encoding="utf-8")
    except OSError:
        return None
    head = re.compile(r"^# v" + re.escape(str(version)) + r"\s*(?:[—-]\s*(.*))?$", re.M)
    found = head.search(text)
    if not found:
        return None
    end = re.search(r"^# v\d", text[found.end():], re.M)
    body = text[found.end(): found.end() + end.start() if end else len(text)]
    clean = re.sub(r"\*\*|`", "", body).strip()
    clean = re.sub(r"\s*\(#\d+(?:, #\d+)*\)", "", clean)
    return {"version": str(version), "title": (found.group(1) or "").strip(), "notes": clean[:6000]}
