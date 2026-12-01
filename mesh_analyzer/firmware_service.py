"""#223: Ferramentas → Atualização de firmware (orquestração).

Fluxo de uma gravação, sempre nesta ordem:

1. ``check``: identifica o rádio, consulta o catálogo oficial e monta o plano
   (arquivos, offsets, se apaga a configuração). O plano recebe um token.
2. ``start``: só aceita o token do plano mostrado e os aceites explícitos
   (``firmware.check_confirmation``). Depois, numa thread:
   backup → download verificado → fechar a conexão → bootloader (UF2) →
   gravar → reabrir a conexão.

Dependências com efeito (rede, esptool, serial, unidades UF2, relógio) são
injetáveis para os testes simulados.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from pathlib import Path

from . import firmware as fw
from . import firmware_io as fio
from . import radio_backup as rb

CATALOG_TTL_S = 15 * 60
RESTORE_TTL_S = 10 * 60
RECOVERY = {
    "esp32": ("Se o rádio não ligar: segure o botão BOOT, conecte o cabo USB, solte o BOOT e "
              "tente de novo com \"Apagar tudo\". O bootloader do ESP32 fica na ROM e não se perde."),
    "nrf52": ("Se o rádio não ligar: dê dois toques rápidos no botão RESET para abrir a unidade do "
              "bootloader e copie o .uf2 de novo (ou tente de novo por aqui)."),
    "rp2040": ("Se o rádio não ligar: segure o botão BOOTSEL enquanto conecta o cabo USB; a unidade "
               "RPI-RP2 aparece e o .uf2 pode ser copiado de novo."),
}
BOOTLOADER_HINT = {
    "nrf52": "Dê dois toques rápidos no botão RESET do rádio para abrir a unidade do bootloader.",
    "rp2040": "Desconecte o rádio, segure o botão BOOTSEL e conecte o cabo USB de novo.",
}


class FirmwareError(Exception):
    pass


class FirmwareService:
    def __init__(self, db, sources, profile, fetch_json=None, download=None, run_esptool=None,
                 touch=None, wait_drive=None, copy_uf2=None, export_backup=None,
                 sleeper=time.sleep, clock=time.monotonic, thread_factory=threading.Thread):
        self.db = db
        self.sources = sources
        self.profile = Path(profile)
        self.fetch_json = fetch_json or fio.fetch_json
        self.download = download or fio.download
        self.run_esptool = run_esptool or fio.run_esptool
        self.touch = touch or fio.touch_1200bps
        self.wait_drive = wait_drive or fio.wait_uf2_drive
        self.copy_uf2 = copy_uf2 or fio.copy_uf2
        if export_backup is None:
            from .backup import export_backup
        self.export_backup = export_backup
        self.sleep = sleeper
        self.clock = clock
        self.thread_factory = thread_factory
        self._lock = threading.RLock()
        self._cache = {}
        self._plans = {}
        self._restore_plans = {}
        self._restoring = False
        self._cancel = threading.Event()
        self._thread = None
        self._state = {"phase": "idle", "progress": 0, "message": "", "error": "", "log": []}

    # --- estado -------------------------------------------------------------
    def status(self):
        with self._lock:
            out = dict(self._state)
            out["log"] = list(self._state.get("log", []))[-40:]
            out["busy"] = self.busy()
            out["esptool"] = fio.esptool_version()
            return {"success": True, "data": out}

    def busy(self):
        return self._state["phase"] not in ("idle", "done", "error", "cancelled")

    def _set(self, phase=None, progress=None, message=None, **extra):
        with self._lock:
            if phase:
                self._state["phase"] = phase
            if progress is not None:
                self._state["progress"] = max(0, min(100, int(progress)))
            if message is not None:
                self._state["message"] = str(message)[:400]
                self._log(message)
            self._state.update(extra)

    def _log(self, text):
        with self._lock:
            log = self._state.setdefault("log", [])
            log.append(time.strftime("%H:%M:%S") + " " + str(text)[:300])
            del log[:-120]

    # --- catálogo -----------------------------------------------------------
    def _cached(self, url):
        hit = self._cache.get(url)
        if hit and self.clock() - hit[0] < CATALOG_TTL_S:
            return hit[1]
        data = self.fetch_json(url)
        self._cache[url] = (self.clock(), data)
        return data

    def refresh(self):
        self._cache.clear()

    # --- identificação ------------------------------------------------------
    def identify(self, source_id):
        sid = int(source_id)
        src = self.db.source(sid)
        if not src or src.get("kind") == "mqtt":
            raise ValueError("Escolha uma conexão de rádio (USB, Bluetooth ou Wi-Fi)")
        conf = src.get("config") or {}
        state = self.sources.snapshot().get(str(sid), {})
        with self.sources._lock:
            iface = self.sources._interfaces.get(sid)
        ident = {"source_id": sid, "name": src.get("name") or ("Conexão " + str(sid)),
                 "kind": src.get("kind"), "port": conf.get("port") if src.get("kind") == "serial" else None,
                 "protocol": conf.get("protocol") or "meshtastic",
                 "connected": state.get("status") == "connected" and iface is not None,
                 "hw_model": None, "pio_env": None, "firmware": None, "model": None, "role": None}
        if iface is None:
            return ident
        if getattr(iface, "is_meshcore", False):
            ident["protocol"] = "meshcore"
            info = dict(getattr(iface, "device_info", {}) or {})
            ident["model"] = str(info.get("model") or "").strip() or None
            ident["firmware"] = str(info.get("ver") or "").strip() or None
            ident["role"] = fw.meshcore_role_for(src.get("kind"))
            return ident
        ident["protocol"] = "meshtastic"
        meta = getattr(iface, "metadata", None)
        my = getattr(iface, "myInfo", None)
        ident["firmware"] = str(getattr(meta, "firmware_version", "") or "") or None
        hw = getattr(meta, "hw_model", None)
        ident["hw_model"] = int(hw) if isinstance(hw, int) and hw > 0 else None
        pio = my.get("pio_env") if isinstance(my, dict) else getattr(my, "pio_env", None)
        ident["pio_env"] = str(pio) if pio else None
        if ident["hw_model"] is None:
            own = getattr(getattr(iface, "localNode", None), "nodeNum", None)
            nodes = getattr(iface, "nodesByNum", {}) or {}
            user = (nodes.get(own) or {}).get("user", {}) if isinstance(nodes, dict) else {}
            slug = user.get("hwModel") or user.get("hw_model")
            if slug and slug != "UNSET":
                ident["hw_model"] = str(slug)
        return ident

    # --- plano --------------------------------------------------------------
    def check(self, source_id, channel="stable", model=None, role=None, mode="update"):
        if channel not in ("stable", "alpha"):
            raise ValueError("Canal inválido")
        if mode not in ("update", "full"):
            raise ValueError("Modo inválido")
        ident = self.identify(source_id)
        if ident["protocol"] == "meshcore":
            result = self._check_meshcore(ident, channel, model, role, mode)
        else:
            result = self._check_meshtastic(ident, channel, model, mode)
        plan = result.get("plan")
        if plan:
            plan["channel"] = result["release"]["channel"]
            plan["manual_model"] = result["manual_model"]
            plan["source_id"] = ident["source_id"]
            plan["identity_key"] = _identity_key(ident)
            token = fw.plan_token(plan)
            with self._lock:
                self._plans = {token: plan}
            result["token"] = token
            result["confirmation"] = fw.confirmation_text(plan, ident["firmware"])
            result["recovery"] = RECOVERY.get(plan["platform"], "")
            result["needs_port"] = plan["method"] == "esptool" and ident["kind"] != "serial"
            result["newer"] = fw.is_newer(plan["version"], ident["firmware"])
        result["identity"] = ident
        return {"success": True, "data": result}

    def _check_meshtastic(self, ident, channel, model, mode):
        releases = fw.parse_meshtastic_releases(self._cached(fw.MESHTASTIC_LIST_URL))
        devices = fw.parse_meshtastic_devices(self._cached(fw.MESHTASTIC_HARDWARE_URL))
        release = fw.latest(releases, channel)
        if not release:
            raise ValueError("Nenhuma versão Meshtastic no canal escolhido")
        auto = fw.meshtastic_candidates(devices, ident["pio_env"], ident["hw_model"])
        out = {"release": _public_release(release), "mode": mode,
               "candidates": [_mt_choice(d) for d in auto], "warnings": []}
        if model:
            chosen = next((d for d in devices if d["platformioTarget"] == model), None)
            if not chosen:
                raise ValueError("Modelo escolhido não está na lista oficial")
            manual = not (len(auto) == 1 and auto[0]["platformioTarget"] == model)
        elif len(auto) == 1:
            chosen, manual = auto[0], False
        else:
            out["manual_model"] = True
            out["options"] = [_mt_choice(d) for d in (auto or sorted(devices, key=lambda d: d["displayName"].lower()))]
            out["warnings"].append("Não foi possível identificar o modelo com certeza. Escolha o seu aparelho; "
                                   "firmware de outro modelo pode deixar o rádio sem funcionar."
                                   if not auto else
                                   "Este tipo de hardware tem mais de uma variante. Confira a placa e escolha a certa.")
            return out
        out["manual_model"] = manual
        if manual:
            out["warnings"].append("Modelo escolhido à mão. Confira a placa: firmware de outro modelo "
                                   "pode deixar o rádio sem funcionar.")
        man = fw.parse_mt_manifest(self._cached(fw.meshtastic_manifest_url(release["version"], chosen["platformioTarget"])),
                                   chosen["platformioTarget"], release["version"])
        out["plan"] = fw.meshtastic_plan(chosen, man, release["version"], mode)
        out["selected"] = _mt_choice(chosen)
        return out

    def _check_meshcore(self, ident, channel, model, role, mode):
        releases = fw.parse_meshcore_releases(self._cached(fw.MESHCORE_RELEASES_URL))
        role = role or ident["role"]
        warnings = []
        if role not in fw.MESHCORE_ROLES:
            return {"release": _public_release(fw.latest(releases, channel, "companion") or releases[0]),
                    "mode": mode, "manual_model": True, "candidates": [], "needs_role": True,
                    "roles": _roles(), "warnings": ["Escolha o papel do firmware (Companion USB, Bluetooth, "
                                                    "Repetidor ou Room Server)."]}
        if role != ident["role"]:
            warnings.append("O papel escolhido é diferente do firmware atual: o rádio passa a funcionar como "
                            + fw.MESHCORE_ROLES[role][2] + ".")
        auto = fw.meshcore_candidates(releases, ident["model"], role, channel=channel)
        rel = fw.latest([r for r in releases if r["kind"] == fw.MESHCORE_ROLES[role][0]], channel)
        if not rel:
            raise ValueError("Nenhuma release MeshCore para este papel")
        out = {"release": _public_release(rel), "mode": mode, "roles": _roles(), "role": role,
               "candidates": [_mc_choice(c) for c in auto], "warnings": warnings}
        if model:
            chosen = next((c for c in fw.meshcore_candidates(releases, None, role, channel=channel, prefixes=[model])), None)
            if not chosen:
                raise ValueError("Modelo escolhido não tem arquivo nesta release")
            manual = not (len(auto) == 1 and auto[0]["prefix"] == model)
        elif len(auto) == 1:
            chosen, manual = auto[0], False
        else:
            out["manual_model"] = True
            names = [c["prefix"] for c in auto] or fw.meshcore_all_prefixes(releases, role)
            out["options"] = [{"id": n, "label": n.replace("_", " ")} for n in names]
            warnings.append("O rádio informou o modelo \"" + str(ident["model"] or "?") + "\", que corresponde a "
                            + ("mais de uma placa" if auto else "nenhuma placa conhecida")
                            + ". Escolha a sua; firmware de outra placa pode deixar o rádio sem funcionar.")
            return out
        out["manual_model"] = manual
        if manual:
            warnings.append("Modelo escolhido à mão. Confira a placa antes de gravar.")
        out["plan"] = fw.meshcore_plan(chosen, mode)
        out["selected"] = _mc_choice(chosen)
        return out

    # --- gravação -----------------------------------------------------------
    def start(self, payload):
        with self._lock:
            if self.busy():
                raise RuntimeError("Já existe uma gravação de firmware em andamento")
            if self._restoring:
                raise RuntimeError("Há uma restauração de configuração em andamento")
            plan = self._plans.get(str(payload.get("token") or ""))
            if not plan:
                raise PermissionError("Plano de gravação expirado; verifique a versão de novo")
            fw.check_confirmation(plan, payload)
            ident = self.identify(plan["source_id"])
            if _identity_key(ident) != plan["identity_key"]:
                raise PermissionError("O rádio conectado mudou desde a verificação; verifique de novo")
            port = ident["port"] if ident["kind"] == "serial" else str(payload.get("port") or "").strip()
            if plan["method"] == "esptool" and not port:
                raise ValueError("Conecte o rádio por USB e escolha a porta para gravar ESP32")
            self._plans.clear()
            self._cancel.clear()
            self._state = {"phase": "starting", "progress": 0, "message": "Preparando a gravação",
                           "error": "", "log": [], "plan": _public_plan(plan),
                           "recovery": RECOVERY.get(plan["platform"], "")}
            job = {"plan": plan, "ident": ident, "port": port,
                   "backup_app": payload.get("backup_app", True) is not False,
                   "backup_radio": payload.get("backup_radio", True) is not False}
            self._thread = self.thread_factory(target=self._run, args=(job,), daemon=True, name="firmware-flash")
            self._thread.start()
        return self.status()

    def cancel(self):
        with self._lock:
            if self._state["phase"] in ("flashing", "copying", "reconnecting"):
                raise RuntimeError("A gravação já começou e não pode ser interrompida com segurança")
            self._cancel.set()
        return self.status()

    def _check_cancel(self):
        if self._cancel.is_set():
            raise FirmwareError("Cancelado pelo usuário antes de gravar")

    def _run(self, job):
        plan, ident = job["plan"], job["ident"]
        sid = ident["source_id"]
        closed = False
        try:
            self._backup(job)
            self._check_cancel()
            paths = self._download(plan)
            self._check_cancel()
            if plan["method"] == "uf2":
                self._enter_bootloader(job)
                closed = True
                self._flash_uf2(job, paths)
            else:
                self._close(sid)
                closed = True
                self._flash_esp32(job, paths)
            self._set("reconnecting", 97, "Gravação concluída. Aguardando o rádio reiniciar…")
            self.sleep(6 if plan["method"] == "esptool" else 10)
            self._reopen(sid)
            closed = False
            self.db.log("Firmware " + plan["protocol"] + " " + plan["version"] + " gravado em " + plan["target"],
                        source_id=sid)
            self._set("done", 100, "Firmware " + plan["version"] + " gravado. A conexão foi reaberta; "
                      "o rádio pode levar até 1 minuto para aparecer.")
        except FirmwareError as exc:
            self._set("cancelled", None, str(exc), error=str(exc))
        except Exception as exc:
            msg = str(exc) or type(exc).__name__
            self.db.log("Falha ao gravar firmware: " + msg[:160], "error", sid)
            self._set("error", None, "Falha: " + msg, error=msg)
        finally:
            if closed:
                try:
                    self._reopen(sid)
                except Exception:
                    pass

    def _backup(self, job):
        self._set("backup", 2, "Guardando backup antes de gravar")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if job["backup_app"]:
            info = self.export_backup(self.db, self.profile)
            self._log("Backup do Analyzer: " + str(info.get("file")))
        if job["backup_radio"]:
            data = self.radio_snapshot(job["ident"]["source_id"])
            if data:
                path = rb.write_backup(self.profile, job["ident"]["source_id"], data, stamp)
                self._set(radio_backup=path, radio_backup_file=Path(path).name)
                self._log("Configuração do rádio salva em " + path)
            else:
                self._log("Configuração do rádio indisponível (rádio desconectado); seguindo sem ela")

    def radio_snapshot(self, source_id):
        """Cópia da configuração lida do rádio (inclui chaves de canal: guarde o arquivo com cuidado)."""
        with self.sources._lock:
            iface = self.sources._interfaces.get(int(source_id))
        if iface is None:
            return None
        ident = rb.radio_identity(iface)
        snap = {"app": "PT2VHF Mesh Analyzer", "format": rb.FORMAT, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "warning": "Contém as chaves dos canais. Não compartilhe.",
                "identity": {k: ident[k] for k in ("node_num", "model", "firmware", "name")}}
        if getattr(iface, "is_meshcore", False):
            snap["protocol"] = "meshcore"
            snap["self_info"] = dict(getattr(iface, "self_info", {}) or {})
            snap["device_info"] = dict(getattr(iface, "device_info", {}) or {})
            try:
                try:
                    snap["channels"] = iface.channels(include_secret=True)
                except TypeError:
                    snap["channels"] = iface.channels()
            except Exception as exc:
                snap["channels_error"] = type(exc).__name__
            return snap
        snap["protocol"] = "meshtastic"
        node = getattr(iface, "localNode", None)
        try:
            from google.protobuf.json_format import MessageToDict
            for key in ("localConfig", "moduleConfig"):
                msg = getattr(node, key, None)
                if msg is not None:
                    # Formato 2 (#227): valores padrão explícitos, para a restauração saber o que repor.
                    snap[key] = MessageToDict(msg, always_print_fields_with_no_presence=True)
            snap["channels"] = [MessageToDict(c) for c in (getattr(node, "channels", None) or [])]
            meta = getattr(iface, "metadata", None)
            if meta is not None:
                snap["metadata"] = MessageToDict(meta)
        except Exception as exc:
            snap["error"] = type(exc).__name__
        own = getattr(node, "nodeNum", None)
        nodes = getattr(iface, "nodesByNum", {}) or {}
        if isinstance(nodes, dict) and own in nodes:
            snap["owner"] = (nodes[own] or {}).get("user")
        return snap

    # --- backups e restauração (#227) -----------------------------------------
    def backups(self):
        return {"success": True, "data": {"backups": rb.listing(self.profile)}}

    def backup_path(self, name):
        path = rb.path_for(self.profile, name)
        if not path.is_file():
            raise ValueError("Backup não encontrado")
        return path

    def delete_backup(self, payload):
        path = self.backup_path(payload.get("file"))
        if payload.get("confirmed") is not True:
            raise PermissionError("Confirme para apagar o arquivo de backup")
        path.unlink()
        self.db.log("Backup de configuração do rádio apagado: " + path.name)
        return self.backups()

    def _restore_context(self, payload):
        if self.busy():
            raise RuntimeError("Espere a gravação de firmware terminar para restaurar a configuração")
        name = str(payload.get("file") or "")
        data, raw = rb.load(self.profile, name)
        sid = int(payload.get("source_id") or 0)
        src = self.db.source(sid)
        if not src or src.get("kind") == "mqtt":
            raise ValueError("Escolha uma conexão de rádio (USB, Bluetooth ou Wi-Fi)")
        with self.sources._lock:
            iface = self.sources._interfaces.get(sid)
        if iface is None:
            raise ValueError("Conecte o rádio para restaurar a configuração (ele pode levar até 1 minuto para voltar)")
        current, saved = rb.radio_identity(iface), rb.backup_identity(data)
        mismatch = rb.compare(saved, current)
        same = not mismatch
        if data["protocol"] == "meshcore":
            plan = rb.meshcore_plan(iface, data, same)
        else:
            plan = rb.meshtastic_plan(iface, data, same)
        return {"name": name, "data": data, "digest": hashlib.sha256(raw).hexdigest(), "sid": sid, "iface": iface,
                "current": current, "mismatch": mismatch, "same": same, "plan": plan}

    def restore_preview(self, payload):
        ctx = self._restore_context(payload)
        token = secrets.token_hex(32)
        with self._lock:
            now = self.clock()
            self._restore_plans = {t: v for t, v in self._restore_plans.items() if now - v["at"] < RESTORE_TTL_S}
            self._restore_plans[token] = {"at": now, "file": ctx["name"], "sid": ctx["sid"], "digest": ctx["digest"],
                                          "node": ctx["current"]["node_num"], "same": ctx["same"]}
        cur = ctx["current"]
        data = {"token": token, "file": ctx["name"], "summary": rb.summary(ctx["data"]),
                "radio": {"node": rb.node_label(cur["node_num"]), "model": cur["model"], "firmware": cur["firmware"],
                          "name": cur["name"], "protocol": cur["protocol"]},
                "same_radio": ctx["same"], "mismatch": ctx["mismatch"],
                "warning": "" if ctx["same"] else rb.OTHER_RADIO,
                "apply": rb.plan_items(ctx["plan"], ctx["data"]["protocol"]),
                "unchanged": ctx["plan"]["unchanged"], "skipped": ctx["plan"]["skipped"],
                "legacy": bool(ctx["plan"].get("legacy"))}
        return {"success": True, "data": data}

    def restore(self, payload):
        with self._lock:
            if self._restoring:
                raise RuntimeError("Já existe uma restauração em andamento")
            ticket = self._restore_plans.get(str(payload.get("token") or ""))
            if not ticket or self.clock() - ticket["at"] >= RESTORE_TTL_S:
                raise PermissionError("Pré-visualização expirada; abra a restauração de novo")
            if payload.get("confirmed") is not True:
                raise PermissionError("Confirme a restauração da configuração")
            self._restoring = True
        try:
            ctx = self._restore_context(payload)
            if (ctx["name"], ctx["sid"], ctx["digest"], ctx["current"]["node_num"]) != (
                    ticket["file"], ticket["sid"], ticket["digest"], ticket["node"]):
                raise PermissionError("O backup ou o rádio mudou desde a pré-visualização; abra a restauração de novo")
            if not ctx["same"] and payload.get("accept_other_radio") is not True:
                raise PermissionError("Este backup é de outro rádio (" + "; ".join(ctx["mismatch"])
                                      + "). Confirme explicitamente para aplicar mesmo assim.")
            with self._lock:
                self._restore_plans.pop(str(payload.get("token")), None)
            protocol = ctx["data"]["protocol"]
            lock = getattr(self.sources, "_config_lock", None) or threading.RLock()
            with lock:
                if protocol == "meshcore":
                    transaction, steps, ok = rb.apply_meshcore(ctx["iface"], ctx["plan"])
                else:
                    transaction, steps, ok = rb.apply_meshtastic(ctx["iface"], ctx["plan"])
            applied = [s["item"] for s in steps if s["state"] == "write_requested"]
            failed = [s["item"] for s in steps if s["state"] == "error"]
            text = ("Restauração do backup " + ctx["name"] + (" (outro rádio)" if not ctx["same"] else "") + ": "
                    + str(len(applied)) + " item(ns) enviados" + (", " + str(len(failed)) + " com falha" if failed else "")
                    + (", " + str(len(ctx["plan"]["skipped"])) + " pulados" if ctx["plan"]["skipped"] else ""))
            self.db.log(text, "info" if ok else "error", ctx["sid"])
            self._log(text)
            note = ("Comandos enviados ao rádio" + (" em uma transação" if transaction else "")
                    + ". O rádio pode reiniciar; reconecte e confira a configuração.")
            if not ok:
                note = ("A restauração parou no item com falha. Os itens anteriores podem já ter sido aplicados"
                        + ("; como a transação não foi confirmada, reiniciar o rádio descarta o que ficou pendente"
                           if transaction else "") + ". Reconecte e confira.")
            return {"success": ok, "error": "" if ok else note, "data": {"state": "write_requested" if ok else "partial_or_failed",
                                            "transaction": transaction, "steps": steps, "applied": applied,
                                            "skipped": ctx["plan"]["skipped"], "unchanged": ctx["plan"]["unchanged"],
                                            "same_radio": ctx["same"], "note": note}}
        finally:
            with self._lock:
                self._restoring = False

    def _download(self, plan):
        paths = {}
        total = sum(int(w["bytes"]) for w in plan["writes"]) or 1
        done = 0
        folder = fio.cache_dir(self.profile) / plan["protocol"] / plan["version"]
        for w in plan["writes"]:
            self._set("download", 5 + 40 * done / total, "Baixando " + w["name"])

            def report(n, _t, base=done):
                self._set(progress=5 + 40 * (base + n) / total)
            info = self.download(w["url"], folder / w["name"], size=w["bytes"], sha256=w["sha256"],
                                 md5=w["md5"], report=report, cancelled=self._cancel)
            paths[w["name"]] = info["path"]
            self._log(("Do cache: " if info.get("cached") else "Baixado e conferido: ") + w["name"]
                      + " (SHA-256 " + str(info.get("sha256", ""))[:16] + "…)")
            done += int(w["bytes"])
        return paths

    def _close(self, sid):
        self._set("closing", 46, "Fechando a conexão com o rádio")
        with self.sources._lock:
            worker = self.sources._threads.get(sid)
        self.sources.disconnect(sid)
        if worker is not None and worker is not threading.current_thread() and worker.is_alive():
            worker.join(timeout=10)
            if worker.is_alive():
                raise RuntimeError("A conexão anterior não liberou a porta; feche outros programas e tente de novo")
        self.sleep(1)

    def _reopen(self, sid):
        src = self.db.source(sid)
        if src and src.get("enabled"):
            self.sources.connect(sid)

    def _flash_esp32(self, job, paths):
        plan = job["plan"]
        argv = fw.esptool_argv(plan, job["port"], paths)
        self._set("flashing", 48, "Gravando com esptool em " + job["port"] + (" (apagando tudo)" if plan["erase_all"] else ""))
        lines = []

        def report(cur, total, prefix=""):
            if total:
                self._set(progress=48 + 48 * cur / total)
        try:
            self.run_esptool(argv, report=report, lines=lines)
        except Exception as exc:
            for line in lines[-6:]:
                self._log(line)
            raise RuntimeError(str(exc) + ". Confira o cabo USB e se o rádio está no modo de gravação "
                               "(segure BOOT ao conectar).")
        for line in lines[-4:]:
            self._log(line)

    def _enter_bootloader(self, job):
        plan, ident = job["plan"], job["ident"]
        sid = ident["source_id"]
        self._set("bootloader", 47, "Colocando o rádio no modo bootloader")
        sent = False
        with self.sources._lock:
            iface = self.sources._interfaces.get(sid)
        if plan["protocol"] == "meshtastic" and iface is not None and not getattr(iface, "is_meshcore", False):
            try:
                iface.localNode.enterDFUMode()
                sent = True
                self._log("Comando enterDFUMode enviado ao rádio")
            except Exception as exc:
                self._log("Rádio não aceitou o comando de bootloader: " + type(exc).__name__)
        self._close(sid)
        if not sent and ident["kind"] == "serial" and ident["port"]:
            try:
                self.touch(ident["port"])
                self._log("Toque de 1200 bps enviado em " + ident["port"])
            except Exception as exc:
                self._log("Toque de 1200 bps falhou: " + type(exc).__name__)

    def _flash_uf2(self, job, paths):
        plan = job["plan"]
        self._set("bootloader", 50, "Procurando a unidade do bootloader (UF2)…")
        drives = self.wait_drive(timeout=25, cancelled=self._cancel)
        if not drives:
            self._set("waiting_bootloader", 50, BOOTLOADER_HINT.get(plan["platform"], "Coloque o rádio no modo bootloader."))
            drives = self.wait_drive(timeout=180, cancelled=self._cancel)
        if not drives:
            raise RuntimeError("A unidade do bootloader não apareceu. " + BOOTLOADER_HINT.get(plan["platform"], ""))
        matching = [d for d in drives if fw.uf2_family_ok(d["info"], plan["platform"])]
        if len(matching) != 1:
            raise RuntimeError("Encontrei " + str(len(matching)) + " unidade(s) de bootloader do tipo "
                               + fw.PLATFORM_LABEL[plan["platform"]] + ". Deixe conectado só o rádio que será "
                               "atualizado e tente de novo.")
        drive = matching[0]
        self._log("Unidade " + drive["path"] + " · " + str(drive["info"].get("board-id") or drive["info"].get("model") or ""))
        source = paths[plan["writes"][0]["name"]]
        self._set("copying", 55, "Copiando " + Path(source).name + " para " + drive["path"])

        def report(n, total):
            if total:
                self._set(progress=55 + 40 * n / total)
        self.copy_uf2(source, drive["path"], report=report)


def _identity_key(ident):
    return (ident["source_id"], ident["protocol"], ident["hw_model"], ident["pio_env"], ident["model"],
            ident["firmware"])


def _public_release(r):
    return {k: r.get(k) for k in ("version", "channel", "title", "notes", "page_url", "kind")}


def _public_plan(p):
    out = {k: p.get(k) for k in ("protocol", "target", "display", "version", "platform", "method",
                                 "chip", "erase_all", "erases_config", "mode", "channel", "manual_model")}
    out["writes"] = [{"name": w["name"], "offset": None if w["offset"] is None else hex(w["offset"]),
                      "bytes": w["bytes"], "url": w["url"]} for w in p.get("writes") or []]
    return out


def _mt_choice(d):
    return {"id": d["platformioTarget"], "label": d["displayName"] + " (" + d["platformioTarget"] + ")",
            "platform": d["platform"]}


def _mc_choice(c):
    return {"id": c["prefix"], "label": c["prefix"].replace("_", " "), "platform": c["platform"]}


def _roles():
    return [{"id": k, "label": v[2]} for k, v in fw.MESHCORE_ROLES.items()]


def public_check(result):
    """Remove dados internos do plano antes de enviar à interface."""
    data = dict(result["data"])
    if data.get("plan"):
        data["plan"] = _public_plan(data["plan"])
    return {"success": True, "data": data}
