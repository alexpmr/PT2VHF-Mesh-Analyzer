"""Standalone local HTTP application for Windows 11 and future Linux/macOS."""
from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from .database import Database, profile_dir
from .net import reason as net_reason, ssl_context
from .analytics import calculate, parse_filters
from .transports import SourceManager, available_serial_ports
from .webaccess import COOKIE, LOGIN_PAGE, PAGES, SESSION_SECONDS, AuthError, WebAccess, local_addresses, login_page

LOG = logging.getLogger("pt2vhf.mesh")
_UPDATE_CACHE = {"at": 0.0, "data": None}
_UPDATE_LOCK = threading.Lock()


def latest_release(force=False):
    """Consultar somente a API HTTPS do site oficial (nunca GitHub)."""
    with _UPDATE_LOCK:
        if not force and _UPDATE_CACHE["data"] is not None and time.monotonic()-_UPDATE_CACHE["at"] < 300:
            return _UPDATE_CACHE["data"]
        from . import updater
        from .updater import OFFICIAL_API, OFFICIAL_SITE, approved_asset_url, release_assets
        # #276: User-Agent do atualizador, 20 s, sem redirecionamento e até 2 MB (padrão do SAT Tool).
        info = updater.fetch_manifest(OFFICIAL_API, timeout=20)
        if not isinstance(info,dict) or info.get("schema") != 1 or \
                info.get("source") != OFFICIAL_SITE or info.get("product") != "mesh":
            raise ValueError("Resposta inválida da API oficial PT2VHF")
        current=tuple(int(x) for x in __version__.split("."))
        state=info.get("status")
        assets=[]
        tag=str(info.get("version") or "")
        if state == "available":
            if not re.fullmatch(r"\d+\.\d+\.\d+",tag):
                raise ValueError("Versão oficial inválida")
            names=set(release_assets(tag).values())
            if not isinstance(info.get("files"),list):
                raise ValueError("Lista de pacotes inválida")
            for item in info["files"]:
                if not isinstance(item,dict) or item.get("name") not in names:
                    continue
                name=item["name"]
                url=approved_asset_url(item.get("url"),tag,name)
                sha=item.get("sha256")
                size=item.get("size")
                if not isinstance(sha,str) or not re.fullmatch(r"[0-9a-f]{64}",sha) \
                        or type(size) is not int or size<=0:
                    raise ValueError("Tamanho ou SHA-256 inválido no catálogo")
                assets.append({"name":name,"url":url,"sha256":sha,"size":size,
                               "category":item.get("category"),"counterKey":item.get("counterKey")})
        elif state == "unpublished":
            tag=__version__
        else:
            raise ValueError("Estado desconhecido do catálogo oficial")
        remote=tuple(int(x) for x in tag.split("."))
        data={"success":True,"current":__version__,"latest":tag,
              "available":remote>current and bool(assets),
              "release_url":"https://www.pt2vhf.com/mesh",
              "notes":str(info.get("notes") or "")[:1800],
              "assets":assets}
        _UPDATE_CACHE.update(at=time.monotonic(),data=data)
        return data


class LanListener:
    """#3: segunda escuta HTTP, só para a rede. A janela local nunca passa por ela."""
    def __init__(self,handler,web):
        self.handler=handler
        self.web=web
        self.error=""
        self._lock=threading.Lock()
        self._server=None
        self._port=None

    def apply(self):
        """Liga, desliga ou troca de porta conforme a configuração salva."""
        with self._lock:
            want=self.web.config()["port"] if self.web.active() else None
            if self._server and self._port!=want:self._close()
            if not want:
                self.error=""
            elif not self._server:
                try:
                    lan=ThreadingHTTPServer(("0.0.0.0",want),self.handler)
                    lan.daemon_threads=True
                    lan.remote=True
                    threading.Thread(target=lan.serve_forever,kwargs={"poll_interval":0.3},
                                     name="mesh-http-lan",daemon=True).start()
                    self._server,self._port,self.error=lan,want,""
                except OSError as exc:
                    self.error=("Não foi possível abrir a porta %d: "%want+str(exc))[:200]
                    LOG.warning("Acesso pela rede: %s",self.error)

    def _close(self):
        lan,self._server,self._port=self._server,None,None
        lan.shutdown()
        lan.server_close()

    def stop(self):
        with self._lock:
            if self._server:self._close()

    def status(self):
        with self._lock:port=self._port
        return {"listening":port is not None,"error":self.error,
                "addresses":local_addresses() if port else [],"container":in_container()}


def in_container():
    """Modo container (#160): PT2VHF_CONTAINER=1, definido pela imagem oficial."""
    return os.environ.get("PT2VHF_CONTAINER")=="1"


class ReleaseMonitor:
    """Exactly one update timer per running application, not per browser tab."""
    def __init__(self, db):
        self.db=db
        self._lock=threading.Lock()
        self._wake=threading.Event()
        self._stop=threading.Event()
        self._at=0.0
        self._result=None
        self._error=None
        self._thread=None
        self.auto=None

    def start(self):
        if self._thread is not None:return
        self._thread=threading.Thread(target=self._loop,name="release-checker",daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def changed(self):
        self._wake.set()

    def check(self, force=False):
        if not self._lock.acquire(blocking=False):
            return self.status()
        try:
            try:
                result=latest_release(force=force)
                self._result=result
                self._error=None
            except Exception as exc:
                self._error=net_reason(exc)[:200]
            self._at=time.time()
            self._note("consulta ao site: "+("erro: "+self._error if self._error else
                "versão "+str(self._result.get("latest"))+(" disponível" if self._result.get("available") else ", sem novidade")))
            auto=getattr(self,"auto",None)
            if auto:auto.wake()  # #252: consulta terminada, o OTA age na hora
            return self.status()
        finally:
            self._lock.release()

    def _note(self,text):
        # #252: cada consulta fica no update.log, pelo atualizador automático.
        note=getattr(getattr(self,"auto",None),"note",None)
        if note:note(text)

    def status(self):
        settings=self.db.system_settings()
        minutes=settings["update_minutes"]
        return {"success":True,"current":__version__,
                # #230: OTA automático e o que ele está fazendo agora.
                "auto_update":settings.get("auto_update",True) is not False,
                "check_updates":settings.get("check_updates",True) is not False,
                "auto":self.auto.status() if self.auto else None,
                "latest":self._result.get("latest") if self._result else None,
                "available":self._result.get("available") if self._result else None,
                "release_url":self._result.get("release_url") if self._result else
                    "https://www.pt2vhf.com/mesh",
                "notes":self._result.get("notes","") if self._result else "",
                "checked_at":self._at or None,
                "next_check":self._at+minutes*60 if self._at and settings.get("check_updates",True) is not False else None,
                "interval_minutes":minutes,"error":self._error,
                # #276: desenvolvimento nunca se atualiza; só o EXE empacotado do Windows instala sozinho.
                "direct_update":os.name=="nt" and bool(getattr(sys,"frozen",False)) and not in_container(),
                "container":in_container()}

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._step()
            except Exception as exc:
                # #252: um erro passageiro (ex.: banco ocupado) não pode encerrar a consulta periódica.
                LOG.exception("Falha na consulta periódica de atualização")
                self._note("consulta periódica: erro "+type(exc).__name__+": "+str(exc)[:160])
                self._wake.wait(60)
                self._wake.clear()

    def _step(self):
        settings=self.db.system_settings()
        if settings.get("check_updates",True) is False:
            # Busca automática desligada (igual ao SDR Tool 1.0.10): só "Verificar agora"
            # consulta o site. Religar acorda este laço pelas Configurações.
            self._wake.wait(60)
            self._wake.clear()
            return
        # #276: primeira consulta 12 s depois de abrir (padrão do SAT Tool), depois a cada update_minutes.
        delay=max(0,(self._at+settings["update_minutes"]*60)-time.time()) if self._at else 12
        self._wake.wait(delay)
        self._wake.clear()
        if self._stop.is_set():return
        settings=self.db.system_settings()
        due=not self._at or time.time()-self._at>=settings["update_minutes"]*60
        if due and settings.get("check_updates",True) is not False:self.check(force=True)


def view_source(path):
    """#189: ?source=<id> escolhido no topo; vazio = todas as conexões."""
    value=urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).get("source",[""])[0]
    return int(value) if value.isdigit() else None


def radios_available(db, sources):
    """#152: BLE só é varrido quando há conexão BLE em espera para conferir."""
    active=sources.active_radio()
    need_ble=any(s["kind"]=="ble" and s["enabled"] and s["id"]!=active for s in db.sources(public=False))
    seen=[]
    if need_ble:
        try:
            from .device_detection import scan_ble
            seen=[d["address"] for d in scan_ble(timeout=4.0)]
        except Exception:
            LOG.debug("Varredura BLE indisponível para o seletor de rádio",exc_info=True)
    return sources.available_radios(ble_seen=seen)


RESTORE_ROUTES=("/api/firmware/restore/preview","/api/firmware/restore","/api/firmware/backups/delete")


def build_handler(db:Database, sources:SourceManager, csrf:str, doc:str, updates=None, updater=None, shutdown=None, ready_event=None, automation=None, discovery=None, watcher=None, autoadd=None, restart=None, alerts=None, msgauto=None, bridge=None, web=None, support=None):
    elevation_cache=[]
    support_service=[support] if support else []
    def support_api():
        # PT2VHF Support: contribuições voluntárias. Criado só quando a tela de apoio é aberta.
        if not support_service:
            from .support import SupportService
            support_service.append(SupportService(profile_dir()/"support"))
        return support_service[0]
    firmware_service=[]
    def firmware():
        # #223: Ferramentas → Atualização de firmware.
        if not firmware_service:
            from .firmware_service import FirmwareService
            firmware_service.append(FirmwareService(db,sources,profile_dir()))
        return firmware_service[0]
    def firmware_post(path,payload):
        from .firmware_service import public_check
        svc=firmware()
        try:
            if path=="/api/firmware/check":
                if payload.get("refresh"):svc.refresh()
                return public_check(svc.check(int(payload.get("source_id") or 0),
                    channel=str(payload.get("channel") or "stable"),model=payload.get("model") or None,
                    role=payload.get("role") or None,mode=str(payload.get("mode") or "update")))
            if path=="/api/firmware/start":return svc.start(payload)
            if path in RESTORE_ROUTES:
                # #227: restaurar a configuração a partir do backup salvo antes de gravar.
                try:
                    if path=="/api/firmware/restore/preview":return svc.restore_preview(payload)
                    if path=="/api/firmware/restore":return svc.restore(payload)
                    return svc.delete_backup(payload)
                except RuntimeError as exc:
                    return {"success":False,"error":str(exc)[:240]}
            return svc.cancel()
        except PermissionError as exc:
            return {"success":False,"error":str(exc),"needs_confirmation":True}
        except (urllib.error.URLError,TimeoutError,OSError) as exc:
            reason=getattr(exc,"reason",exc)
            text=str(reason)
            if "CERTIFICATE_VERIFY_FAILED" in text:text="certificado HTTPS não reconhecido"
            return {"success":False,"error":"Catálogo oficial de firmware indisponível: "+text[:160]}
    def elevations():
        # #179/#180: elevações do terreno com cache no SQLite.
        if not elevation_cache:
            from .survey import Elevations
            elevation_cache.append(Elevations(db,cache_dir=profile_dir()/"terrain-tiles"))
        return elevation_cache[0]
    surveys_running=[0]
    surveys_lock=threading.Lock()
    def busy_reason():
        """#230/#261: só a gravação de firmware adia a atualização automática (interromper pode inutilizar o rádio)."""
        if firmware_service and firmware_service[0].busy():
            return "gravação de firmware em andamento"
        return None
    def interrupted_work():
        """#261: o que a atualização interrompe sem esperar; vai para o update.log."""
        work=[]
        try:
            if bridge and bridge.status().get("running"):
                work.append("Mesh Gateway ativo")
        except Exception:
            pass
        if surveys_running[0]:
            work.append("análise de cobertura em andamento")
        try:
            if any(r.get("state") in ("sending","awaiting_reply") for r in sources.queries.status()):
                work.append("rádio enviando consultas")
        except Exception:
            pass
        return work
    terrain_tiles=[]
    def coverage_tiles():
        # Análise de cobertura: os mesmos tiles de relevo (e o mesmo cache em disco) do survey.
        if not terrain_tiles:
            from .survey import TerrainTiles
            terrain_tiles.append(TerrainTiles(profile_dir()/"terrain-tiles"))
        return terrain_tiles[0]
    def own_nodes():
        own={int(s["local_node_num"]) for s in sources.snapshot().values() if s.get("local_node_num")}
        own|={int(s["config"]["node_num"]) for s in db.sources(public=False) if s["config"].get("node_num")}
        return own
    def meshcore_overview(source=None):
        sid,iface=sources.meshcore_interface(source)
        if sid is None and source:sid=int(source)
        if sid is None:
            known=[x["id"] for x in db.sources(public=False) if (x.get("config") or {}).get("protocol")=="meshcore"]
            sid=known[0] if known else None
        auto=getattr(sources,"meshcore_auto",None)
        result={"connected":iface is not None,"source_id":sid,
                "logins":{str(k):v for k,v in iface.logins.items()} if iface is not None else {},
                "automation":auto.overview() if auto else None}
        if sid is not None:result.update(sources.meshcore.overview(sid))
        return result

    def meshcore_action(payload):
        """Operações MeshCore no rádio conectado (#190). Algumas esperam resposta da malha (até ~1 min)."""
        sid,iface=sources.meshcore_interface(payload.get("source_id"))
        if iface is None:raise ValueError("Conecte um rádio MeshCore para usar esta função")
        action=str(payload.get("action") or "")
        node=payload.get("node")
        node=int(node,0) if isinstance(node,str) else node
        simple={"reset_path":"reset_path","discover":"path_discovery","status":"status","telemetry":"telemetry",
                "neighbours":"neighbours","trace":"trace","remove":"remove_contact"}
        if action in simple:
            if not node:raise ValueError("Escolha o contato")
            result=getattr(iface,simple[action])(node)
            db.log("MeshCore: "+action+" para !%08x"%int(node),source_id=sid)
            return result
        if action=="login":
            auto=getattr(sources,"meshcore_auto",None)
            password=payload.get("password")
            if password is None and auto:password=auto._passwords(db).get(str(int(node)),"")
            result=iface.login(node,password or "")
            if payload.get("remember") and auto:auto.set_password(node,password or "")
            return result
        if action=="room_auto":
            auto=getattr(sources,"meshcore_auto",None)
            if not auto or not iface.is_room(int(node or 0)):raise ValueError("Escolha um room server")
            return {"auto_rooms":auto.set_auto_room(node,payload.get("enabled") is True)}
        if action.startswith("admin_"):
            from . import meshcore_admin as admin
            if not node:raise ValueError("Escolha o contato")
            if action=="admin_fields":
                return {"fields":admin.fields_for(admin._target(iface,node)),"login":iface.logins.get(int(node))}
            if action=="admin_read":return admin.read_field(iface,node,str(payload.get("field") or ""))
            name=str(payload.get("field") or payload.get("name") or "")
            if action=="admin_write":result=admin.write_field(iface,node,name,payload.get("value"))
            elif action=="admin_password":
                result=admin.set_admin_password(iface,node,payload.get("password"))
                auto=getattr(sources,"meshcore_auto",None)
                # A senha guardada neste computador acompanha a troca.
                if auto and str(int(node)) in auto._passwords(db):auto.set_password(node,payload.get("password"))
                name="senha"
            elif action=="admin_action":result=admin.action(iface,node,name)
            else:raise ValueError("Operação MeshCore desconhecida")
            db.log("MeshCore: administração de !%08x (%s)"%(int(node),name),source_id=sid)
            return result
        if action=="settings":
            from . import meshcore_settings
            return meshcore_settings.read(iface)
        if action=="settings_save":
            from . import meshcore_settings
            result=meshcore_settings.apply(iface,payload.get("changes"))
            db.log("MeshCore: ajustes do rádio gravados: "+", ".join(r["field"]+" "+r["state"] for r in result["results"]),source_id=sid)
            return result
        if action=="reboot":return iface.reboot()
        if action=="cli":return iface.cli(node,payload.get("command"))
        if action=="advert":return iface.send_advert(payload.get("flood") is True)
        if action=="autoadd":return iface.autoadd(payload.get("enabled") if "enabled" in payload else None)
        if action=="channels":return {"channels":iface.channels()}
        if action=="set_channel":return iface.set_channel(payload.get("index"),payload.get("name"))
        if action=="uri":return iface.contact_uri(node)
        if action=="stats":return iface.stats()
        raise ValueError("Operação MeshCore desconhecida")

    def survey_link(item):
        from . import survey
        node=lambda v:int(v,0) if isinstance(v,str) and v else (int(v) if isinstance(v,int) else None)
        observed=survey.observed_link(db,own_nodes(),node(item.get("node_a")),node(item.get("node_b")))
        return survey.link_analysis(elevations(),item.get("a"),item.get("b"),item.get("params") or {},observed)
    def best_points(payload):
        from . import coverage, survey, survey_pdf
        result=survey.best_points(elevations(),payload.get("polygon"),payload.get("reference"),payload.get("count") or 10)
        order="altitude" if payload.get("order")=="altitude" else "coverage"
        radio=survey.radio_defaults(sources)
        params={k:radio[k] for k in ("freq_mhz","tx_power_dbm","preset")}
        if payload.get("tx_height_m") not in (None,""):params["tx_height_m"]=payload["tx_height_m"]
        return coverage.rank_by_reach(coverage_tiles(),result,survey_pdf.known_nodes(db),params,order)
    def coverage_check(result,node):
        """Compara a cobertura com o que a malha mostrou do nó transmissor; None sem um nó."""
        if not isinstance(node,int) or isinstance(node,bool):return None
        from . import coverage, survey_pdf
        mine=[int(sid) for sid,s in sources.snapshot().items() if s.get("local_node_num")==node]
        mine+=[int(s["id"]) for s in db.sources(public=False) if s["config"].get("node_num")==node and int(s["id"]) not in mine]
        found=coverage.compare(result,survey_pdf.known_nodes(db),coverage.observed_nodes(db,node,mine),node)
        try:found["calibration"]=coverage.calibrate(coverage_tiles(),result,found)
        except RuntimeError:found["calibration"]=None
        return found
    def streets():
        from .basemap import Streets
        return Streets(profile_dir()/"map-tiles")
    from .coverage import Recent
    coverage_recent=Recent()
    class Handler(BaseHTTPRequestHandler):
        server_version="PT2VHF-Mesh-Analyzer/" + __version__

        def _pdf(self,body,filename):
            self.send_response(200)
            self.send_header("Content-Type","application/pdf")
            self.send_header("Content-Disposition","attachment; filename="+filename)
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self,fmt,*args):
            # #247: num pedido que não é HTTP o erro é registrado antes de existir self.path. O texto
            # vem de quem está na rede, por isso a linha do registro tem tamanho limitado.
            if not str(getattr(self,"path","")).startswith("/api/"):
                LOG.info("HTTP %s", (fmt % args)[:200])

        def setup(self):
            # #3: quem vem da rede não pode segurar uma conexão aberta indefinidamente.
            if getattr(self.server,"remote",False):self.timeout=30
            super().setup()

        def _json(self,body,status=200,headers=()):
            data=json.dumps(body,ensure_ascii=False,default=str).encode("utf-8")
            self.send_response(status)
            for name,value in headers:self.send_header(name,value)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            try:self.wfile.write(data)
            except (ConnectionAbortedError,BrokenPipeError,ConnectionResetError):pass

        def _error(self,exc,status=400):
            return self._json({"success":False,"error":str(exc)[:240]},status)

        def _local_host(self):
            host=self.headers.get("Host","").split(":")[0].strip("[]").lower()
            return host in ("127.0.0.1","localhost","::1")

        # --- #3: escuta da rede. Nada aqui vale para a janela local (127.0.0.1). ---
        def _remote_gate(self,method,path):
            """Devolve (token, sessão) quando a rota pode seguir; None quando já respondeu."""
            if not web or not web.host_allowed(self.headers.get("Host")):
                self._error("Host não autorizado",403);return None
            from http.cookies import SimpleCookie
            try:
                jar=SimpleCookie(self.headers.get("Cookie",""))
                token=jar[COOKIE].value if COOKIE in jar else ""
            except Exception:token=""
            session=web.session(token)
            verdict=web.decide(method,path,session)[0]
            if verdict=="login":
                self._json({"success":False,"error":"Entre com a senha para ver esta seção","login_required":True},401);return None
            if verdict!="allow":
                self._error("Não publicado para acesso pela rede",403);return None
            return token,session

        def _remote_get(self,path,session):
            """Rotas que a rede recebe filtradas. Devolve True quando já respondeu."""
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            denied=lambda:self._error("Não publicado para acesso pela rede",403)
            if path in PAGES or path == LOGIN_PAGE or path.startswith("/estatisticas/"):
                visitor=web.visitor(session)
                # Só a origem, nunca o caminho, igual à janela local: sem Referer o OpenStreetMap
                # devolve a imagem "Access blocked" e o mapa fica todo bloqueado.
                referrer="strict-origin-when-cross-origin"
                policy="frame-ancestors 'none'"
                if path == LOGIN_PAGE or not any(visitor["sections"].values()):
                    # Quem ainda não pode ver nada recebe só a página de entrada, não a aplicação.
                    nonce=secrets.token_urlsafe(16);referrer="no-referrer"
                    content=login_page(db.system_settings().get("language"),nonce,visitor).encode("utf-8")
                    policy=("default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; "
                            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")%(nonce,nonce)
                else:
                    # A página da rede nunca recebe o token da janela local: só o da própria sessão.
                    marks=('<meta name="pt2vhf-remote" content="1"><meta name="pt2vhf-visitor" content="%s">'
                           '<meta name="pt2vhf-csrf"')%html.escape(json.dumps(visitor),quote=True)
                    content=doc.replace('<meta name="pt2vhf-csrf"',marks,1)
                    content=content.replace("__CSRF_TOKEN__",html.escape(session["csrf"] if session else "",quote=True)).encode("utf-8")
                self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("X-Frame-Options","DENY")
                self.send_header("Content-Security-Policy",policy)
                self.send_header("Referrer-Policy",referrer)
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Cache-Control","no-store")
                self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
            elif path == "/api/remote/session":
                self._json({"success":True,"remote":web.visitor(session),"csrf":session["csrf"] if session else ""})
            elif path == "/api/state":
                self._json(web.state({"version":__version__,"sources":db.sources(),"connections":sources.snapshot(),
                                      "counts":db.stats(view_source(self.path)),"retention":db.retention(),
                                      "system":db.system_settings()},session))
            elif path == "/api/activity":
                self._json({"success":True,"sources":web.connections(sources.snapshot())})
            elif path == "/api/messages":
                sources.message_receipts.expire()
                self._json({"success":True,"data":web.messages(db.message_rows(source_id=view_source(self.path)),session)})
            elif path == "/api/messages/search":
                node=query.get("node",[""])[0]
                days=query.get("days",[""])[0]
                found=db.search_messages(query.get("q",[""])[0][:200],int(node,0) if node else None,int(days) if days else None)
                self._json({"success":True,"data":web.messages(found,session)})
            elif path in ("/api/messages/context","/api/messages/delivery"):
                # A conversa inteira tem a mesma classe (canal ou particular) da mensagem pedida.
                row=db._rows("SELECT to_node FROM messages WHERE id=?",(int(query.get("id",["0"])[0]),))
                if row and web.messages(row,session):return False
                denied()
            elif path == "/api/packets":
                self._json({"success":True,"data":web.packets(db.packet_rows(source_id=view_source(self.path)),session)})
            elif path == "/api/packet":
                row=db._rows("SELECT port,to_node,text_preview FROM packets WHERE id=?",(int(query.get("id",["0"])[0]),))
                if not row or web.packet_detail_allowed(row[0],session):return False
                denied()
            elif path == "/api/stats":
                self._json({"success":True,"counts":db.stats(),"connections":web.connections(sources.snapshot())})
            elif path == "/api/insights/terrain":
                denied()            # baixa relevo da internet: só a janela local dispara
            else:return False
            return True

        def _remote_post(self,path):
            """Devolve True quando já respondeu; False quando um envio autorizado pode seguir."""
            gate=self._remote_gate("POST",path)
            if gate is None:return True
            token,session=gate
            origin=self.headers.get("Origin","")
            if not origin or urllib.parse.urlparse(origin).netloc!=self.headers.get("Host",""):
                self._error("Origem não autorizada",403);return True
            cookie="%s=%s; Max-Age=%d; Path=/; HttpOnly; SameSite=Strict"
            if path == "/api/remote/login":
                size=int(self.headers.get("Content-Length","0") or 0)
                body=json.loads(self.rfile.read(size).decode("utf-8")) if 1<=size<=2000 else None
                password=body.get("password") if isinstance(body,dict) else None
                if not isinstance(password,str) or not password:
                    self._error("Informe a senha",400);return True
                try:new_token,new_csrf=web.login(self.client_address[0],password)
                except AuthError as exc:
                    if exc.retry_after:
                        self._json({"success":False,"error":str(exc),"retry_after":exc.retry_after},429,
                                   [("Retry-After",str(exc.retry_after))])
                    else:self._json({"success":False,"error":str(exc)},401)
                    return True
                self._json({"success":True,"csrf":new_csrf,"remote":web.visitor({"csrf":new_csrf})},200,
                           [("Set-Cookie",cookie%(COOKIE,new_token,SESSION_SECONDS))])
                return True
            if path == "/api/remote/logout":
                web.logout(token)
                self._json({"success":True},200,[("Set-Cookie",cookie%(COOKIE,"",0))])
                return True
            sent=self.headers.get("X-PT2VHF-CSRF","").encode("utf-8","replace")
            if not session or not secrets.compare_digest(sent,session["csrf"].encode("utf-8")):
                self._refuse("Token de segurança inválido");return True
            return False

        def do_GET(self):
            remote=bool(getattr(self.server,"remote",False))
            path=urllib.parse.urlsplit(self.path).path
            if remote:
                try:
                    gate=self._remote_gate("GET",path)
                    if gate is None or self._remote_get(path,gate[1]):return
                except Exception:
                    LOG.exception("Erro GET pela rede %s",path)
                    return self._error("Falha interna",500)
            elif not self._local_host():return self._error("Host não autorizado",403)
            try:
                if path in ("/","/mapa","/nos","/trafego","/mensagens","/estatisticas","/automacoes","/configuracoes","/ajuda") or path.startswith("/estatisticas/") or path.startswith("/configuracoes/") or path.startswith("/ferramentas/"):
                    content=doc.replace("__CSRF_TOKEN__",html.escape(csrf,quote=True)).encode("utf-8")
                    self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
                    self.send_header("X-Frame-Options","DENY")
                    self.send_header("Content-Security-Policy","frame-ancestors 'none'")
                    self.send_header("Cache-Control","no-cache")
                    self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
                elif path == "/health":self._json({"success":True,"version":__version__,"database":"ok","update_nonce":os.environ.get("PT2VHF_UPDATE_NONCE",""),"ui_ready":bool(ready_event and ready_event.is_set())})
                elif path == "/api/state":self._json({"success":True,"version":__version__,"sources":db.sources(),"connections":sources.snapshot(),"counts":db.stats(view_source(self.path)),"retention":db.retention(),"system":db.system_settings(),
                                                     "bridge":bridge.status() if bridge else None})
                elif path == "/api/bridge":
                    # #220: configuração, contadores e registro da ponte Meshtastic ⇄ MeshCore.
                    if not bridge:raise RuntimeError("Ponte indisponível")
                    self._json({"success":True,"data":bridge.status(log=True)})
                elif path == "/api/nodes":self._json({"success":True,"data":db.node_rows()})
                elif path == "/api/nodes/pki":self._json({"success":True,"data":db.node_pki_rows()})
                elif path == "/api/nodes/hops":self._json({"success":True,"data":db.node_hop_rows()})
                elif path == "/api/nodes/sources":
                    self._json({"success":True,"data":db.node_source_rows()})
                elif path == "/api/topology/diagnostics":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    source=query.get("source_id",[None])[0]
                    self._json({"success":True,"data":db.topology_diagnostics(source)})
                elif path == "/api/packets":
                    self._json({"success":True,"data":db.packet_rows(source_id=view_source(self.path))})
                elif path == "/api/packet":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json({"success":True,"data":db.packet_detail(int(query.get("id",["0"])[0]))})
                elif path == "/api/messages":
                    sources.message_receipts.expire()
                    self._json({"success":True,"data":db.message_rows(source_id=view_source(self.path))})
                elif path == "/api/links":self._json({"success":True,"data":db.link_rows()})
                elif path == "/api/communications":
                    self._json({"success":True,"data":db.communication_rows()})
                elif path == "/api/waypoints":self._json({"success":True,"data":db.waypoint_rows()})
                elif path == "/api/events":self._json({"success":True,"data":db.event_rows()})
                elif path == "/api/ports":self._json({"success":True,"data":available_serial_ports()})
                elif path == "/api/radios/available":
                    self._json({"success":True,"data":radios_available(db,sources),
                                "switch":sources.switch_status()})
                elif path == "/api/radios/switch":self._json({"success":True,"data":sources.switch_status()})
                elif path == "/api/devices/detected":
                    notices=[{k:v for k,v in n.items() if k not in ("candidate","key")} for n in watcher.notices()] if watcher else []
                    self._json({"success":True,"data":notices})
                elif path.startswith("/api/insights/"):
                    from . import insights
                    q={k:v[0] for k,v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
                    hours=int(q.get("hours",24) or 24)
                    if q.get("hours")=="0":hours=0  # todo o período
                    kind=path.rsplit("/",1)[1]
                    if kind=="timeline":data=insights.node_timeline(db,int(q["node"],0),hours)
                    elif kind=="repeaters":data=insights.repeaters(db,hours)
                    elif kind=="coverage":data=insights.coverage(db,hours,float(q.get("cell") or 0.01))
                    elif kind=="routes":data=insights.routes(db,hours)
                    elif kind=="terrain":
                        pos={}
                        for key in ("a","b"):
                            row=db._rows("SELECT latitude,longitude FROM nodes WHERE node_num=?",(int(q[key],0),))
                            if not row or row[0]["latitude"] is None:raise ValueError("Os dois nós precisam ter posição conhecida")
                            pos[key]=(row[0]["latitude"],row[0]["longitude"])
                        data=insights.terrain_profile(pos["a"],pos["b"],float(q.get("freq") or 915),
                            float(q.get("ha") or 2),float(q.get("hb") or 2),elevations=elevations().get)
                    else:raise LookupError("Análise desconhecida")
                    self._json({"success":True,"data":data})
                elif path == "/api/channels":
                    self._json({"success":True,**sources.channel_list()})
                elif path == "/api/meshcore":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json({"success":True,**meshcore_overview(query.get("source",[None])[0])})
                elif path == "/api/meshcore/results":
                    query={k:v[0] for k,v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
                    sid,_=sources.meshcore_interface()
                    sid=int(query.get("source") or sid or 0)
                    self._json({"success":True,"data":sources.meshcore.results(sid,int(query.get("node") or "0",0) or None,
                        query.get("kind") or None,min(200,int(query.get("limit") or 50)))})
                elif path == "/api/msgauto":
                    if not msgauto:raise ValueError("Mensagens automáticas indisponíveis")
                    self._json({"success":True,**msgauto.overview()})
                elif path == "/api/alerts":
                    self._json({"success":True,**alerts.list()} if alerts else {"success":True,"alerts":[],"unread":0})
                elif path == "/api/alerts/config":
                    if not alerts:raise ValueError("Alertas indisponíveis")
                    self._json({"success":True,"config":alerts.config(public=True)})
                elif path == "/api/messages/search":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    node=query.get("node",[""])[0]
                    days=query.get("days",[""])[0]
                    self._json({"success":True,"data":db.search_messages(query.get("q",[""])[0][:200],
                        int(node,0) if node else None,int(days) if days else None)})
                elif path == "/api/survey/defaults":
                    from . import survey
                    radio=survey.radio_defaults(sources)
                    presets=list(survey.PRESETS)+([radio["preset"]] if radio["preset"] not in survey.PRESETS else [])
                    self._json({"success":True,"radio":radio,"presets":presets,
                                "sensitivity":{p:survey.sensitivity_dbm(p) for p in presets},
                                "saved":survey.saved_surveys(db)})
                elif path == "/api/messages/context":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json({"success":True,"data":db.message_context(int(query.get("id",["0"])[0]))})
                elif path == "/api/messages/delivery":
                    # #238: saltos, último retransmissor e sinal da mensagem (ou do ACK que voltou).
                    from .delivery import message_delivery
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json(message_delivery(db,int(query.get("id",["0"])[0])))
                elif path == "/api/backup/status":
                    from .backup import last_restore, pending_restore
                    self._json({"success":True,"pending":pending_restore(profile_dir()),
                                "last":last_restore(profile_dir()),"container":in_container()})
                elif path == "/api/diagnostics/status":
                    from .diagnostics import RING
                    self._json({"success":True,**RING.status()})
                elif path == "/api/diagnostics/download":
                    from .diagnostics import diagnostic_file
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    file=diagnostic_file(profile_dir(),query.get("file",[""])[0])
                    body=file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type","application/zip")
                    self.send_header("Content-Disposition","attachment; filename="+file.name)
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(body)))
                    self.end_headers();self.wfile.write(body)
                elif path == "/api/backup/download":
                    from .backup import backup_file
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    file=backup_file(profile_dir(),query.get("file",[""])[0])
                    body=file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type","application/zip")
                    self.send_header("Content-Disposition","attachment; filename="+file.name)
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(body)))
                    self.end_headers();self.wfile.write(body)
                elif path == "/api/devices/autoadd":
                    self._json({"success":True,"data":autoadd.status() if autoadd else {"running":False,"phase":"idle","results":[]}})
                elif path == "/api/discovery":self._json({"success":True,"data":discovery.snapshot() if discovery else {"running":False,"items":[],"errors":["Serviço indisponível"]}})
                elif path == "/api/db/health":
                    check=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("check",["0"])[0]=="1"
                    self._json({"success":True,"data":db.health(check=check)})
                elif path == "/api/queries":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json({"success":True,"data":sources.queries.status(query.get("node",[None])[0])})
                elif path == "/api/tasks":
                    from .task_status import snapshot
                    self._json(snapshot(db,sources,automation))
                elif path == "/api/automation":
                    self._json(automation.overview() if automation else
                               {"success":False,"error":"Automação não disponível"})
                elif path == "/api/activity":
                    self._json({"success":True,"sources":sources.snapshot()})
                elif path == "/api/device/config":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    source_id=int(query.get("source_id",[0])[0])
                    self._json({"success":True,"data":sources.radio_config(source_id)})
                elif path == "/api/device/check":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    self._json({"success":True,"data":sources.config_check(int(query.get("source_id",[0])[0]))})
                elif path == "/api/update/latest":
                    self._json(updates.status() if updates else latest_release())
                elif path == "/api/firmware/status":
                    self._json(firmware().status())
                elif path == "/api/firmware/backups":
                    self._json(firmware().backups())
                elif path == "/api/firmware/backups/download":
                    # #227: o arquivo contém as chaves dos canais; só sai por download explícito.
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    file=firmware().backup_path(query.get("file",[""])[0])
                    body=file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type","application/json; charset=utf-8")
                    self.send_header("Content-Disposition","attachment; filename="+file.name)
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(body)))
                    self.end_headers();self.wfile.write(body)
                elif path == "/api/update/progress":
                    self._json(updater.status() if updater else {"success":False,"error":"Atualizador indisponível"})
                elif path == "/api/update/notice":
                    self._json(updater.notice() if updater else {"success":True,"notice":None})
                elif path == "/api/support/status":
                    # Só devolve o que passou pela assinatura Ed25519; nunca bloqueia a interface.
                    self._json(support_api().status())
                elif path == "/api/whats-new":
                    # #230: novidades desta versão, mostradas uma única vez.
                    from .updater import whats_new
                    info=whats_new(__version__)
                    self._json({"success":True,"data":info,
                                "seen":db._setting("whats_new_seen")==__version__})
                elif path == "/api/system/settings":
                    self._json({"success":True,"settings":db.system_settings()})
                elif path == "/api/web-access":
                    # #3: só a janela local administra o acesso pela rede.
                    if not web:raise RuntimeError("Acesso pela rede indisponível")
                    self._json({"success":True,"data":{**web.config(),**web.status()}})
                elif path == "/api/preferences/map":
                    self._json({"success":True,"settings":db.ui_preferences()})
                elif path == "/api/retention":self._json({"success":True,"data":db.retention()})
                elif path == "/api/retention/counts":self._json({"success":True,"data":db.retention_counts()})
                elif path == "/api/stats":self._json({"success":True,"counts":db.stats(),"connections":sources.snapshot()})
                elif path == "/api/analytics":
                    query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    filters={k:v[0] for k,v in query.items()}
                    self._json(calculate(db,filters,sources.snapshot()))
                else:self._error("Rota não encontrada",404)
            except (ValueError,LookupError) as exc:
                self._error(exc,400)
            except Exception as exc:
                LOG.exception("Erro GET %s",path)
                self._error("Falha interna" if remote else exc,500)

        def _refuse(self,message):
            # Fechar com o corpo por ler derruba a conexão no Windows, e a página não vê o motivo.
            try:self.rfile.read(min(max(int(self.headers.get("Content-Length","0") or 0),0),20000))
            except (ValueError,OSError):pass
            self._error(message,403)
        def do_POST(self):
            remote=bool(getattr(self.server,"remote",False))
            if not remote and not self._local_host():return self._error("Host não autorizado",403)
            path=urllib.parse.urlsplit(self.path).path
            try:
                if remote:
                    # #3: sessão e token próprios; o token da janela local não vale pela rede.
                    if self._remote_post(path):return
                elif self.headers.get("X-PT2VHF-CSRF","") != csrf:
                    return self._refuse("Token de segurança inválido")
                origin=self.headers.get("Origin","")
                host=self.headers.get("Host","")
                if origin and urllib.parse.urlparse(origin).netloc!=host:
                    return self._refuse("Origem não autorizada")
                if path == "/api/backup/restore":
                    # #166: o .zip vem como corpo bruto (não cabe no limite de JSON).
                    if "application/zip" not in self.headers.get("Content-Type",""):
                        return self._error("Envie o arquivo .zip do backup",415)
                    from .backup import stage_restore
                    meta=stage_restore(profile_dir(),self.rfile,int(self.headers.get("Content-Length","0")))
                    return self._json({"success":True,"pending":meta})
                if "application/json" not in self.headers.get("Content-Type",""):
                    return self._error("Content-Type application/json necessário",415)
                size=int(self.headers.get("Content-Length","0"))
                if not 1<=size<=20000:return self._error("Corpo inválido",413)
                payload=json.loads(self.rfile.read(size).decode("utf-8"))
                if not isinstance(payload,dict):return self._error("JSON inválido")
                if path == "/api/window/ready":
                    if ready_event:ready_event.set()
                    self._json({"success":True})
                elif path == "/api/report/pdf":
                    from .reporting import generate
                    body=generate(db,payload,sources.snapshot())
                    self.send_response(200)
                    self.send_header("Content-Type","application/pdf")
                    self.send_header("Content-Disposition","attachment; filename=PT2VHF-Mesh-Analyzer-Relatorio.pdf")
                    self.send_header("X-Content-Type-Options","nosniff")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/sources/save":
                    existing_id=int(payload.get("id") or 0)
                    existing=db.source(existing_id) if existing_id else None
                    obj=db.upsert_source(payload)
                    if existing_id:sources.disconnect(existing_id)
                    if obj["enabled"]:sources.connect(obj["id"])
                    self._json({"success":True,"source":obj})
                elif path == "/api/sources/enable":
                    source_id=int(payload["id"])
                    src=db.source(source_id)
                    if not src:raise ValueError("Fonte não encontrada")
                    src["enabled"]=bool(payload.get("enabled"))
                    obj=db.upsert_source(src)
                    if obj["enabled"]:sources.connect(source_id)
                    else:sources.disconnect(source_id)
                    self._json({"success":True,"source":obj})
                elif path == "/api/radios/activate":
                    self._json({"success":True,"data":sources.activate(payload["id"])})
                elif path == "/api/devices/accept":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.accept(str(payload.get("id",""))))
                elif path == "/api/devices/pair":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.pair(str(payload.get("id","")),str(payload.get("pin",""))))
                elif path == "/api/devices/pair-address":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.pair_address(payload.get("address"),str(payload.get("pin","")),payload.get("name","")))
                elif path == "/api/devices/cancel":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.cancel(str(payload.get("id",""))))
                elif path == "/api/devices/undo":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.undo(str(payload.get("id",""))))
                elif path == "/api/devices/autoadd/cancel":
                    if not autoadd:raise ValueError("Adição automática indisponível")
                    self._json({"success":True,"data":autoadd.cancel()})
                elif path == "/api/devices/dismiss":
                    if not watcher:raise ValueError("Detecção automática indisponível")
                    self._json(watcher.dismiss(str(payload.get("id","")),payload.get("never") is True))
                elif path == "/api/devices/autoadd/start":
                    if not autoadd:raise ValueError("Adição automática indisponível")
                    self._json({"success":True,"data":autoadd.start(first_run=payload.get("first_run") is True)})
                elif path == "/api/discovery/start":
                    if not discovery:raise ValueError("Descoberta indisponível")
                    self._json({"success":True,"data":discovery.start()})
                elif path == "/api/sources/reconnect":
                    result=sources.restart(payload["id"])
                    self._json({"success":True,"data":result})
                elif path == "/api/sources/delete":
                    source_id=int(payload["id"])
                    sources.disconnect(source_id)
                    db.delete_source(source_id)
                    self._json({"success":True})
                elif path == "/api/retention":
                    result=db.set_retention(payload)
                    self._json({"success":True,"retention":result})
                elif path == "/api/alerts/config":
                    if not alerts:raise ValueError("Alertas indisponíveis")
                    self._json({"success":True,"config":alerts.save(payload)})
                elif path == "/api/channels/save":
                    active=sources.active_radio()
                    if active is None:raise ValueError("Conecte um rádio para editar os canais")
                    self._json(sources.set_channel(active,payload.get("index"),payload.get("name",""),
                        payload.get("enabled") is not False,payload.get("psk","keep"),payload.get("psk_value","")))
                elif path == "/api/channels/precision":
                    active=sources.active_radio()
                    if active is None:raise ValueError("Conecte um rádio para editar os canais")
                    self._json(sources.set_channel_precision(active,payload.get("index"),payload.get("bits")))
                elif path == "/api/device/ready":
                    self._json({"success":True,"data":sources.ready_setup(payload.get("source_id"),payload.get("setup"))})
                elif path == "/api/msgauto/config":
                    self._json({"success":True,"config":msgauto.save_config(payload)})
                elif path == "/api/msgauto/schedule":
                    self._json({"success":True,"schedule":msgauto.save_schedule(payload)})
                elif path == "/api/msgauto/schedule/delete":
                    self._json(msgauto.delete_schedule(payload["id"]))
                elif path == "/api/msgauto/reply":
                    self._json({"success":True,"reply":msgauto.save_reply(payload)})
                elif path == "/api/msgauto/reply/delete":
                    self._json(msgauto.delete_reply(payload["id"]))
                elif path == "/api/diagnostics/build":
                    # #198: diagnóstico para suporte, gerado e guardado só neste computador.
                    from . import diagnostics
                    body=diagnostics.build(db,sources,watcher,autoadd,automation,msgauto,alerts,
                                           scan=payload.get("scan") is not False)
                    saved=diagnostics.save(profile_dir(),body)
                    self._json({"success":True,"file":saved.name,"bytes":len(body),"path":str(saved)})
                elif path == "/api/diagnostics/verbose":
                    from .diagnostics import RING
                    self._json({"success":True,**RING.verbose(int(payload.get("minutes") or 10))})
                elif path == "/api/survey/link":
                    self._json({"success":True,"data":survey_link(payload)})
                elif path == "/api/meshcore/action":
                    self._json({"success":True,"data":meshcore_action(payload)})
                elif path == "/api/meshcore/automation":
                    auto=getattr(sources,"meshcore_auto",None)
                    if not auto:raise ValueError("Coleta MeshCore indisponível")
                    if "password" in payload:
                        auto.set_password(payload.get("node_num"),payload.get("password"))
                    else:auto.save(payload)
                    self._json({"success":True,**auto.overview()})
                elif path == "/api/meshcore/automation/run":
                    auto=getattr(sources,"meshcore_auto",None)
                    if not auto:raise ValueError("Coleta MeshCore indisponível")
                    self._json({"success":True,"result":auto.tick()})
                elif path == "/api/survey/coverage":
                    from . import coverage
                    with surveys_lock:surveys_running[0]+=1
                    try:result=coverage_recent.get(coverage_tiles(),payload.get("center"),
                        payload.get("params") or {})
                    finally:
                        with surveys_lock:surveys_running[0]-=1
                    self._json({"success":True,"data":result})
                elif path == "/api/survey/compare":
                    # Previsão × malha: usa a cobertura que está na tela, sem recalcular.
                    result=coverage_recent.get(coverage_tiles(),payload.get("center"),payload.get("params") or {})
                    self._json({"success":True,"data":coverage_check(result,payload.get("node"))})
                elif path == "/api/survey/highest":
                    from . import coverage
                    self._json({"success":True,"data":coverage.highest_point(coverage_tiles(),payload.get("center"),
                        payload.get("radius_km"))})
                elif path == "/api/survey/best":
                    from . import survey
                    self._json({"success":True,"data":best_points(payload)})
                elif path == "/api/survey/save":
                    from . import survey
                    self._json({"success":True,"item":survey.save_survey(db,payload),"saved":survey.saved_surveys(db)})
                elif path == "/api/survey/delete":
                    from . import survey
                    survey.delete_survey(db,payload.get("id"))
                    self._json({"success":True,"saved":survey.saved_surveys(db)})
                elif path == "/api/survey/pdf":
                    from . import survey, survey_pdf
                    name=str(payload.get("name") or "")[:60]
                    if payload.get("kind")=="link":
                        body=survey_pdf.link_pdf(survey_link(payload),name,streets())
                        return self._pdf(body,"PT2VHF-Analise-de-Enlace.pdf")
                    if payload.get("kind")=="coverage":
                        from . import coverage
                        result=coverage_recent.get(coverage_tiles(),payload.get("center"),payload.get("params") or {})
                        node=payload.get("node")
                        groups=coverage.classify_nodes(result,survey_pdf.known_nodes(db),
                                                       int(node) if isinstance(node,int) else None)
                        body=survey_pdf.coverage_pdf(result,payload.get("display"),name,*groups,
                                                     check=coverage_check(result,node),streets=streets())
                        return self._pdf(body,"PT2VHF-Analise-de-Cobertura.pdf")
                    result=best_points(payload)
                    links=[]
                    for item in (payload.get("links") or [])[:20]:
                        links.append({"rank":item.get("rank"),"target":str(item.get("target") or "B")[:40],"link":survey_link(item)})
                    body=survey_pdf.survey_pdf(result,name,links,survey_pdf.nearby_nodes(db,result),streets())
                    return self._pdf(body,"PT2VHF-Survey-Melhor-Ponto.pdf")
                elif path == "/api/msgauto/preview":
                    sample={"from_node":None,"channel":0,"text":str(payload.get("command",""))}
                    self._json({"success":True,"text":msgauto.render(str(payload.get("template",""))[:400],sample)})
                elif path == "/api/alerts/read":
                    if not alerts:raise ValueError("Alertas indisponíveis")
                    self._json(alerts.mark_read())
                elif path == "/api/alerts/test":
                    if not alerts:raise ValueError("Alertas indisponíveis")
                    self._json(alerts.test(str(payload.get("channel",""))))
                elif path == "/api/backup/export":
                    from .backup import export_backup
                    self._json({"success":True,"backup":export_backup(db,profile_dir())})
                elif path == "/api/backup/cancel":
                    from .backup import cancel_restore
                    cancel_restore(profile_dir());self._json({"success":True})
                elif path == "/api/backup/restart":
                    if not restart:raise ValueError("Reinício indisponível")
                    restart();self._json({"success":True})
                elif path == "/api/db/backup":
                    self._json({"success":True,"backup":db.backup()})
                elif path == "/api/nodes/delete":
                    self._json(sources.node_deletion.delete(payload.get("source_id"),
                        payload.get("node_num"), payload.get("confirmed")))
                elif path == "/api/nodes/friendly":
                    self._json({"success":True,"node":db.set_node_friendly_name(
                        payload.get("node_num"),payload.get("friendly_name",""))})
                elif path == "/api/nodes/favorite":
                    self._json(sources.set_app_favorite(payload.get("node_num"),payload.get("is_favorite")))
                elif path == "/api/favorites/sync":
                    active=sources.active_radio()
                    if active is None:raise ValueError("Conecte um rádio para sincronizar favoritos")
                    changed=sources.sync_favorites_from_radio(active,max_commands=20)
                    self._json({"success":True,"source_id":active,"imported":changed,
                                "state":sources.snapshot().get(str(active),{})})
                elif path == "/api/retention/cleanup":
                    self._json({"success":True,"removed":db.cleanup()})
                elif path == "/api/retention/purge":
                    # #229: apaga toda a categoria; a categoria é validada pela lista fixa.
                    self._json({"success":True,"removed":db.purge(payload.get("category"))})
                elif path in ("/api/web-access/save","/api/web-access/password"):
                    if not web:raise RuntimeError("Acesso pela rede indisponível")
                    if path.endswith("/password"):web.set_password(payload.get("password") if isinstance(payload,dict) else None)
                    else:web.save(payload)
                    self._json({"success":True,"data":{**web.config(),**web.status()}})
                elif path == "/api/system/settings":
                    data=db.set_system_settings(payload)
                    if updates:updates.changed()
                    self._json({"success":True,"settings":data})
                elif path == "/api/preferences/map":
                    self._json({"success":True,"settings":db.save_ui_preferences(payload)})
                elif path in ("/api/firmware/check","/api/firmware/start","/api/firmware/cancel")+RESTORE_ROUTES:
                    result=firmware_post(path,payload)
                    self._json(result,200 if result.get("success") else 409)
                elif path == "/api/update/check":
                    self._json(updates.check(force=True) if updates else latest_release(force=True))
                elif path == "/api/update/prepare":
                    if not updater:raise ValueError("Atualização interna indisponível")
                    self._json(updater.start(str(payload.get("version") or "")))
                elif path == "/api/update/cancel":
                    if not updater:raise ValueError("Atualizador indisponível")
                    self._json(updater.cancel())
                elif path == "/api/update/install":
                    if not updater or not shutdown:raise ValueError("Atualização interna indisponível")
                    self._json(updater.launch())
                    # The external updater only proceeds once every handle closes.
                    threading.Timer(0.8,shutdown).start()
                elif path == "/api/support/pix":
                    # O valor escolhido fica nesta máquina: não vai ao site PT2VHF nem para o log.
                    self._json(support_api().pix(payload.get("amount")))
                elif path == "/api/support/open":
                    # Abre no navegador padrão um endereço já validado; o cliente não escolhe a URL.
                    url=support_api().url(payload.get("method"))
                    opened=False
                    if not in_container():
                        try:opened=bool(webbrowser.open(url))
                        except Exception:opened=False
                    self._json({"success":True,"opened":opened,"url":url})
                elif path == "/api/whats-new/ack":
                    db._set_setting("whats_new_seen",__version__)
                    self._json({"success":True})
                elif path == "/api/update/ack":
                    self._json(updater.dismiss() if updater else {"success":True})
                elif path == "/api/device/apply":
                    result=sources.update_device(payload.get("source_id"),
                            payload.get("revision"),payload.get("changes"))
                    self._json(result)
                elif path == "/api/device/lora":
                    result=sources.update_lora(payload.get("source_id"),payload.get("revision"),
                                               payload.get("changes"))
                    self._json(result)
                elif path == "/api/queries/send":
                    result=sources.queries.start(payload.get("source_id"),payload.get("node"),payload.get("kind"),payload.get("channel",0))
                    self._json({"success":True,"data":result},201)
                elif path == "/api/automation/settings":
                    if not automation:raise ValueError("Automação indisponível")
                    self._json({"success":True,"config":automation.save(payload)})
                elif path == "/api/automation/run":
                    if not automation:raise ValueError("Automação indisponível")
                    self._json({"success":True,"result":automation.tick(
                        dry_run=payload.get("simulate") is True)})
                elif path == "/api/bridge/config":
                    if not bridge:raise RuntimeError("Ponte indisponível")
                    bridge.save(payload)
                    self._json({"success":True,"data":bridge.status(log=True)})
                elif path == "/api/messages/send":
                    result=sources.write_message(payload.get("source_id"),payload.get("to_node"),payload.get("text"),payload.get("channel",0))
                    self._json(result,201)
                elif path == "/api/messages/react":
                    self._json(sources.react(payload.get("message_id"),payload.get("emoji")),201)
                elif path == "/api/messages/retry":
                    # Mensagem que espera novo envio: mandar agora ou parar de insistir.
                    if sources.retry is None:raise ValueError("Novas tentativas indisponíveis")
                    handle=sources.retry.stop_message if payload.get("stop") is True else sources.retry.send_now
                    self._json(handle(payload.get("message_id")))
                else:self._error("Operação não encontrada",404)
            except (ValueError,LookupError,TypeError) as exc:
                self._error(exc,400)
            except RuntimeError as exc:
                LOG.exception("Falha operacional no POST %s",path)
                self._error(str(exc)[:240] or "Falha operacional",500)
            except Exception as exc:
                LOG.exception("Falha no POST %s",path)
                self._error("Falha interna: "+type(exc).__name__,500)
    Handler.busy_reason=staticmethod(busy_reason)
    Handler.interrupted_work=staticmethod(interrupted_work)
    return Handler


def desktop_failed(exc, address, open_browser, platform=None):
    """A janela desktop não abriu. Devolve True quando o aplicativo segue no navegador padrão."""
    linux=(platform or sys.platform).startswith("linux")
    # #247: o pacote Linux não traz WebView (GTK/Qt). Seguir no navegador é o caminho normal:
    # sem rastreamento de erro e sem mandar reinstalar. Qualquer outra falha continua registrada.
    if not (linux and isinstance(exc.__cause__,ImportError)):
        LOG.error("Não foi possível iniciar a janela desktop",exc_info=exc)
    if linux:
        # Linux packages do not bundle GTK/Qt: use the default
        # browser and keep serving until the process is stopped.
        LOG.warning("Abrindo %s no navegador padrão", address)
        if not open_browser:webbrowser.open(address)
    return linux

def system_language():
    """Idioma do sistema operacional, como "pt_BR"; vazio quando não dá para saber."""
    import locale
    try:
        if os.name=="nt":
            import ctypes
            return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(),"")
        if sys.platform=="darwin":
            import subprocess
            found=subprocess.run(["defaults","read","-g","AppleLanguages"],capture_output=True,text=True,timeout=5).stdout
            code=re.search(r"[A-Za-z]{2,3}(?:[-_][A-Za-z]+)*",found)
            return code.group(0) if code else ""
        for name in ("LC_ALL","LC_MESSAGES","LANG"):
            value=os.environ.get(name,"").split(".")[0]
            if value:return "" if value in ("C","POSIX") else value
    except Exception:
        LOG.info("Idioma do sistema não identificado",exc_info=True)
    return ""

def run(host="127.0.0.1", port=8789, launch_browser=None, database=None,
        desktop=True):
    """A private loopback backend serves the desktop WebView2 window."""
    data=profile_dir()
    from .backup import apply_pending_restore
    restored=apply_pending_restore(database or (data/"mesh-analyzer.sqlite3"))  # #166
    db=Database(database or (data/"mesh-analyzer.sqlite3"))
    if restored:db.log("Restauração de backup: "+restored.get("status",""),
                       "info" if restored.get("status")=="applied" else "error")
    if desktop:db.start_language(system_language())
    db.recover_node_roles()
    drivers=SourceManager(db)
    updates=ReleaseMonitor(db)
    from .updater import UpdateManager
    updater=UpdateManager(data,updates)
    from .automations import NodeEnrichment
    automation=NodeEnrichment(db,drivers)
    from .discovery import DeviceDiscovery
    discovery=DeviceDiscovery()
    from .device_detection import AutoAdd, DeviceWatcher
    watcher=DeviceWatcher(db,drivers)
    autoadd=AutoAdd(db,drivers,watcher)
    from .alerts import AlertCenter
    alerts=AlertCenter(db,drivers)
    from .msgauto import MessageAutomation
    msgauto=MessageAutomation(db,drivers)
    from .message_retry import MessageRetry
    drivers.retry=drivers.message_receipts.retry=MessageRetry(db,drivers)
    from .diagnostics import RING
    RING.install()  # #198: últimas linhas de log para o diagnóstico
    from .meshcore_data import MeshCoreAutomation
    drivers.meshcore_auto=MeshCoreAutomation(db,drivers)
    from .bridge_service import BridgeService
    bridge=BridgeService(db,drivers)  # #220: desligada até o usuário ativar
    server=None
    lan_listener=None
    done=threading.Event()
    try:
        bridge.start()
        drivers.start()
        # Replay previously archived protobuf/JSON once in a bounded background
        # migration. The record key prevents the same packet from replaying twice.
        from .topology import extract_topology
        def topology_migration():
            try:
                info=db.reprocess_archived_topology(extract_topology)
                db.log("Reprocessamento histórico de topologia: "+
                       str(info["processed"])+" pacotes, "+
                       str(info["candidate_edges"])+" relações analisadas")
            except Exception:
                LOG.exception("Falha ao reprocessar topologia histórica")
        replay=threading.Thread(target=topology_migration,
                                name="topology-backfill",daemon=True)
        replay.start()
        def passive_migration():
            try:
                processed=observed=0
                while not done.is_set():
                    result=db.reprocess_archived_communications(limit=1200)
                    processed+=result["processed"]
                    observed+=result["communications"]
                    if not result["remaining"]:break
                    # Keep interactive reception responsive on large databases.
                    time.sleep(0.025)
                db.log("Comunicações passivas recuperadas do histórico: "+
                       str(processed)+" pacotes analisados; "+
                       str(observed)+" registros de fluxo.")
            except Exception:
                LOG.exception("Falha ao recuperar comunicações históricas")
        passive_replay=threading.Thread(target=passive_migration,
                      name="passive-traffic-backfill",daemon=True)
        passive_replay.start()
        csrf=secrets.token_urlsafe(32)
        doc=Path(__file__).with_name("ui.html").read_text(encoding="utf-8")
        # One image source shared by HTML logo and favicon, with no external
        # request. PyInstaller bundles the exact same image used to build its
        # icon resource and the Inno Setup executable/desktop shortcuts.
        import base64
        from .branding import brand_image_data_uri
        doc=doc.replace("__PT2VHF_MESH_LOGO__",brand_image_data_uri())
        from .branding import welcome_banner_data_uri
        doc=doc.replace("__PT2VHF_WELCOME_BANNER__",welcome_banner_data_uri())
        ui_ready_event=threading.Event()
        shutdown_requested=threading.Event()
        shutdown_started=threading.Event()
        shutdown_complete=threading.Event()
        shutdown_mutex=threading.Lock()
        def request_shutdown():
            # Calling webview.destroy() from a Timer thread did not reliably
            # terminate the desktop loop. The coordinator below shuts down
            # every resource before ending this *specific* process.
            shutdown_requested.set()
        def clean_up_once():
            with shutdown_mutex:
                if shutdown_complete.is_set():return
                done.set()
                updates.stop()
                if updates.auto:updates.auto.stop()
                watcher.close()
                alerts.close()
                msgauto.close()
                drivers.retry.close()
                drivers.meshcore_auto.close()
                automation.close()
                if lan_listener:lan_listener.stop()
                if server:
                    server.shutdown()
                    server.server_close()
                bridge.stop()
                drivers.close()
                for t in list(drivers._threads.values()):
                    if t.is_alive() and t is not threading.current_thread():t.join(timeout=2)
                replay.join(timeout=4)
                passive_replay.join(timeout=4)
                db.close()
                shutdown_complete.set()
        def update_shutdown_coordinator():
            shutdown_requested.wait()
            shutdown_started.set()
            # #276: se algo travar ao fechar (rádio, WebView2), a saída é forçada em 8 s; o atualizador
            # externo só segue quando este processo some.
            hard_exit=threading.Timer(8,lambda:os._exit(0))
            hard_exit.daemon=True
            hard_exit.start()
            try:
                # Stop accepting new requests, close radio/SQLite *before*
                # the updater sees our PID exit. The windowed main thread can
                # remain in webview.start(), hence an explicit local self-exit
                # is required once all managed resources are closed.
                clean_up_once()
                LOG.warning("Update shutdown complete, exiting only Mesh Analyzer PID=%s",os.getpid())
                os._exit(0)
            except Exception:
                LOG.exception("Update shutdown incomplete; keeping current version running")
        threading.Thread(target=update_shutdown_coordinator,
                         name="update-clean-shutdown",daemon=True).start()
        def request_restart():
            """#166: reabre o app (aplicando a restauração pendente) e encerra este processo."""
            from .backup import restart_command
            from .updater import restart_environment
            env=restart_environment();env["PT2VHF_RESTARTED"]="1"
            command=restart_command()+updater.restart_arguments
            if in_container():
                # O container reinicia o processo (restart: unless-stopped).
                threading.Timer(0.5,request_shutdown).start();return
            import subprocess
            kwargs={"env":env,"cwd":os.getcwd()}
            if os.name=="nt":kwargs["creationflags"]=getattr(subprocess,"DETACHED_PROCESS",0)|getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)
            else:kwargs["start_new_session"]=True
            subprocess.Popen(command,**kwargs)
            threading.Timer(0.5,request_shutdown).start()
        web=WebAccess(db)
        handler=build_handler(db,drivers,csrf,doc,updates,updater,request_shutdown,ui_ready_event,automation,discovery,watcher,autoadd,request_restart,alerts,msgauto,bridge,web)
        for attempt in range(60):
            try:
                server=ThreadingHTTPServer((host,int(port)),handler)
                break
            except OSError:
                # Reaberto pelo próprio app: espera a instância anterior liberar a porta.
                if not os.environ.get("PT2VHF_RESTARTED") or attempt==59:raise
                time.sleep(0.5)
        server.daemon_threads=True
        server.remote=False
        # #3: outros computadores entram por uma escuta separada, só quando o dono liga e cria a senha.
        web.local_port=server.server_address[1]
        lan_listener=LanListener(handler,web)
        web.on_change=lan_listener.apply
        web.status=lan_listener.status
        lan_listener.apply()
        from .updater import AutoUpdater
        auto_updater=AutoUpdater(updater,updates,
            enabled=lambda:db.system_settings()["auto_update"],
            busy_reason=handler.busy_reason,
            interrupts=handler.interrupted_work,
            direct=lambda:bool(getattr(sys,"frozen",False)) and os.name=="nt" and not in_container(),
            shutdown=request_shutdown)
        updates.auto=auto_updater
        from .updater import run_selftest_ota, selftest_request
        selftest=selftest_request()
        if selftest and os.name=="nt":
            # CI (#276): o programa instalado aplica a si mesmo o Setup pelo caminho do OTA.
            threading.Thread(target=run_selftest_ota,args=(updater,request_shutdown,selftest),
                             name="selftest-ota",daemon=True).start()
        address="http://127.0.0.1:"+str(server.server_address[1])
        updater.health_url=address+"/health"
        updater.restart_arguments=['--data-dir',str(data),'--port',str(server.server_address[1]),'--no-browser']
        if not desktop:updater.restart_arguments.append('--headless')
        LOG.info("PT2VHF Mesh Analyzer v%s — %s",__version__,address)
        db.log("Aplicação iniciada v"+__version__)
        def janitor():
            while not done.wait(3600):
                try:db.cleanup()
                except Exception:LOG.exception("Falha no job de retenção")
        threading.Thread(target=janitor,name="retention-cleaner",daemon=True).start()
        updates.start()
        auto_updater.start()
        alerts.start()
        msgauto.start()
        drivers.retry.start()
        drivers.meshcore_auto.start()
        # #149: monitoramento de rádios novos só com interface (não em testes headless).
        if desktop and not os.environ.get("PT2VHF_DISABLE_AUTODETECT"):
            watcher.start()
            # #162: sem nenhuma conexão, procura e conecta o rádio antes do aviso
            # "Configure sua primeira conexão" (USB primeiro).
            if not db.sources():
                autoadd.start(first_run=True)
        server_thread=threading.Thread(target=server.serve_forever,
             kwargs={"poll_interval":0.3},name="mesh-http",daemon=True)
        server_thread.start()
        automation.start()
        open_browser=(db.system_settings()["open_browser_on_start"]
                     if launch_browser is None else launch_browser)
        if open_browser:
            webbrowser.open(address)
        browser_mode=False
        if desktop:
            try:
                from .desktop import open_desktop_window
                open_desktop_window(address, data)
            except Exception as exc:
                browser_mode=desktop_failed(exc,address,open_browser)
                # Windowed PyInstaller EXEs have no console. Show a visible
                # diagnosis rather than silently redirecting to a browser.
                if sys.platform == "win32":
                    try:
                        import ctypes
                        ctypes.windll.user32.MessageBoxW(
                            None, str(exc)[:600],
                            "PT2VHF Mesh Analyzer — Falha na interface", 0x10)
                    except Exception:pass
                if not browser_mode:raise
        if not desktop or browser_mode:
            # #160: "docker stop" envia SIGTERM; encerra fechando rádio e SQLite.
            def stop_requested(signum,frame):raise KeyboardInterrupt
            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGTERM,stop_requested)
            try:
                while server_thread.is_alive():
                    server_thread.join(timeout=0.5)
            except KeyboardInterrupt:
                pass
        return 0
    finally:
        # Normal close and update close share the same teardown. The
        # coordinator may already have completed it.
        if 'clean_up_once' in locals():
            clean_up_once()
        else:
            done.set()
            updates.stop()
            watcher.close()
            alerts.close()
            msgauto.close()
            drivers.retry.close()
            drivers.meshcore_auto.close()
            automation.close()
            if server:
                server.shutdown()
                server.server_close()
            bridge.stop()
            drivers.close()
            db.close()


def check_https():
    """#218: abrir a API oficial com o contexto TLS do app; 0 = certificado aceito."""
    from .net import ssl_backend
    from .updater import OFFICIAL_API
    try:
        import certifi
        bundle=certifi.where()
        bundle+=" (presente)" if os.path.isfile(bundle) else " (AUSENTE)"
    except Exception as exc:
        bundle="indisponível: "+str(exc)
    print("TLS: CAs via "+ssl_backend()+"; certifi "+bundle,flush=True)
    request=urllib.request.Request(OFFICIAL_API,headers={"User-Agent":"PT2VHF-Mesh-Analyzer/"+__version__})
    try:
        with urllib.request.urlopen(request,timeout=20,context=ssl_context()) as response:
            response.read(256)
    except urllib.error.HTTPError as exc:
        # Resposta HTTP (ex.: 429 por limite de uso) só chega depois do
        # handshake TLS com certificado verificado: o objetivo do teste foi atingido.
        print("HTTPS ok (certificado verificado); servidor respondeu HTTP %d"%exc.code,flush=True)
        return 0
    except Exception as exc:
        print("HTTPS falhou: "+net_reason(exc),flush=True)
        return 2
    print("HTTPS ok: "+OFFICIAL_API,flush=True)
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description="PT2VHF Mesh Analyzer v"+__version__)
    container=in_container()
    parser.add_argument("--host",default=os.environ.get("PT2VHF_HOST","127.0.0.1"),
                        help="Interface local; escuta externa não disponível")
    parser.add_argument("--port",type=int,default=int(os.environ.get("PT2VHF_PORT") or 8789))
    parser.add_argument("--browser",action="store_true",help="Abrir navegador externo adicional")
    parser.add_argument("--no-browser",action="store_true",help="Não abrir navegador externo")
    parser.add_argument("--headless",action="store_true",
                        help="Executar sem janela desktop (automação/testes)")
    parser.add_argument("--data-dir",default=None)
    parser.add_argument("--firmware-selftest",action="store_true",
                        help="Conferir se o esptool está empacotado e sair (#223)")
    parser.add_argument("--check-https",action="store_true",
                        help="Testar HTTPS até o site oficial e sair (diagnóstico/CI)")
    opts=parser.parse_args(argv)
    if opts.check_https:return check_https()
    if opts.firmware_selftest:
        from .firmware_io import run_esptool
        lines=run_esptool(["version"])
        if sys.stdout:print("firmware-selftest esptool "+" | ".join(lines))
        return 0 if lines else 1
    # #160: no container o servidor escuta em 0.0.0.0 *dentro* do container
    # para o mapeamento de porta funcionar; a checagem de Host (só localhost)
    # e o token CSRF continuam valendo, então a rede local segue bloqueada.
    allowed=("127.0.0.1","localhost","::1")+(("0.0.0.0",) if container else ())
    if opts.host not in allowed:
        parser.error("Este endereço fica só em 127.0.0.1. Para outros computadores, use Configurações → Sistema → Acesso pela rede.")
    if opts.browser and opts.no_browser:
        parser.error("Escolha apenas --browser ou --no-browser")
    if opts.data_dir:os.environ["PT2VHF_MESH_DATA"]=opts.data_dir
    logging.basicConfig(level=logging.WARNING,format="%(levelname)s: %(message)s")
    opening=True if opts.browser else False if opts.no_browser else None
    instance=None
    if os.name=="nt" and not container:
        from . import single_instance
        # #276: AppMutex do instalador; o Setup /OTA espera este mutex sumir antes de copiar arquivos.
        single_instance.hold_running_mutex()
        if not opts.headless:
            from .desktop import bring_to_front
            instance=single_instance.SingleInstance(on_show=bring_to_front)
            # Reaberto pelo próprio app (#166): espera a cópia antiga largar o canal.
            if not instance.acquire(wait_s=30 if os.environ.get("PT2VHF_RESTARTED") else 0):
                return 0
    try:
        return run(opts.host,opts.port,opening,desktop=not opts.headless)
    finally:
        if instance:instance.release()

if __name__=="__main__":raise SystemExit(main())
