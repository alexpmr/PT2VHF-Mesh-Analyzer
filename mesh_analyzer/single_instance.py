"""Uma cópia só do programa por usuário no Windows (#276, padrão do PT2VHF SAT Tool).

A primeira cópia escuta num pipe nomeado. Ao abrir de novo, a segunda cópia avisa a primeira,
que volta para a frente, e sai sem abrir outra janela. Evita duas cópias disputando a porta 8789,
o rádio e o banco, e impede que uma cópia esquecida aberta segure o AppMutex durante o OTA.

Também cria o mutex PT2VHF_Mesh_Analyzer_Running, que o instalador (AppMutex) espera sumir.
"""
import getpass
import os
import re
import threading
import time
from multiprocessing.connection import Client, Listener

BASE_NAME = "PT2VHF_Mesh_Analyzer"
RUNNING_MUTEX = "PT2VHF_Mesh_Analyzer_Running"
_mutex_handle = None


def pipe_name(suffix=None):
    """Nome por usuário: duas contas no mesmo computador não se bloqueiam."""
    try:
        user = suffix if suffix is not None else getpass.getuser()
    except Exception:
        user = ""
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", str(user))[:40]
    return BASE_NAME + ("_" + user if user else "")


def hold_running_mutex():
    """Mutex nomeado enquanto o processo existir (o Windows o libera ao sair)."""
    global _mutex_handle
    if os.name != "nt" or _mutex_handle:
        return _mutex_handle
    try:
        import ctypes
        _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, RUNNING_MUTEX) or None
    except (AttributeError, OSError):
        _mutex_handle = None
    return _mutex_handle


def _notify(address):
    """True quando outra cópia atendeu; ela responde depois de vir para a frente."""
    try:
        conn = Client(address)
    except OSError:
        return False
    try:
        conn.send_bytes(b"show")
        if conn.poll(2):
            conn.recv_bytes()
    except (OSError, EOFError):
        pass
    finally:
        conn.close()
    return True


class SingleInstance:
    def __init__(self, name=None, on_show=None):
        self.address = r"\\.\pipe" + "\\" + (name or pipe_name())
        self.on_show = on_show
        self._listener = None
        self._stop = threading.Event()

    def acquire(self, wait_s=0.0):
        """True se esta é a cópia principal; False se outra cópia aberta foi avisada.

        wait_s: reaberto pelo próprio app (#166) ou pelo atualizador, espera a cópia antiga fechar.
        """
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            try:
                # FILE_FLAG_FIRST_PIPE_INSTANCE: só um processo consegue criar o pipe.
                self._listener = Listener(self.address, family="AF_PIPE")
            except OSError:
                if time.monotonic() >= deadline:
                    if _notify(self.address):
                        return False
                    return True   # sem canal local: não impede o programa de abrir
                time.sleep(0.5)
                continue
            threading.Thread(target=self._serve, name="single-instance", daemon=True).start()
            return True

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn = self._listener.accept()
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.2)
                continue
            try:
                if self._stop.is_set():
                    return
                if conn.poll(2) and conn.recv_bytes() == b"show" and callable(self.on_show):
                    try:
                        self.on_show()
                    except Exception:
                        pass
                conn.send_bytes(b"ok")
            except (OSError, EOFError):
                pass
            finally:
                conn.close()

    def release(self):
        if self._listener is None:
            return
        self._stop.set()
        try:
            Client(self.address).close()   # desbloqueia o accept() pendente
        except OSError:
            pass
        try:
            self._listener.close()
        except OSError:
            pass
        self._listener = None
