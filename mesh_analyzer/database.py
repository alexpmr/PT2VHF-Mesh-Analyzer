"""SQLite application state and retention. No MeshMonitor dependency."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SOURCE_TYPES = {"serial", "tcp", "ble", "mqtt"}
LANGUAGES = ("pt", "en", "es", "de", "fr", "it", "pl", "ms", "tr")
RETAIN_KEYS = ("nodes", "packets", "messages", "positions", "traces", "links", "events", "waypoints")
DEFAULT_RETENTION = {key: 0 for key in RETAIN_KEYS}  # 0: never delete
# #231: sons do aviso de mensagem recebida (sintetizados na interface, sem arquivos).
MESSAGE_TONES = ("bip", "duplo", "sino", "cristal", "morse", "suave")


def now_ms() -> int:
    return int(time.time() * 1000)


def profile_dir() -> Path:
    root = os.environ.get("PT2VHF_MESH_DATA")
    if root:
        return Path(root).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PT2VHF-Mesh-Analyzer"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "PT2VHF-Mesh-Analyzer"


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=15)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=5000")
        with self._lock, self._db:
            self._db.executescript("""
            CREATE TABLE IF NOT EXISTS favorite_requests (
                source_id INTEGER NOT NULL,node_num INTEGER NOT NULL,
                desired INTEGER NOT NULL,requested_ms INTEGER NOT NULL,
                PRIMARY KEY(source_id,node_num));
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('serial','tcp','ble','mqtt')),
                config TEXT NOT NULL DEFAULT '{}',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_ms INTEGER NOT NULL,
                updated_ms INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_favorites (
                node_num INTEGER PRIMARY KEY,
                is_favorite INTEGER NOT NULL CHECK(is_favorite IN (0,1)),
                changed_ms INTEGER NOT NULL,
                origin TEXT NOT NULL DEFAULT 'app'
            );
            CREATE TABLE IF NOT EXISTS node_favorites (
                source_id INTEGER NOT NULL,
                node_num INTEGER NOT NULL,
                is_favorite INTEGER NOT NULL CHECK(is_favorite IN (0,1)),
                confirmed_ms INTEGER NOT NULL,
                PRIMARY KEY(source_id,node_num)
            );
            CREATE TABLE IF NOT EXISTS nodes (
                node_num INTEGER PRIMARY KEY,
                node_id TEXT NOT NULL,
                long_name TEXT NOT NULL DEFAULT '',
                short_name TEXT NOT NULL DEFAULT '',
                aliases TEXT NOT NULL DEFAULT '[]',
                latitude REAL,
                longitude REAL,
                altitude REAL,
                position_ms INTEGER,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                last_source_id INTEGER,
                hw_model TEXT DEFAULT '',
                role TEXT DEFAULT '',
                battery INTEGER,
                snr REAL
            );
            CREATE TABLE IF NOT EXISTS packets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                packet_id TEXT NOT NULL,
                source_packet_key TEXT NOT NULL UNIQUE,
                timestamp_ms INTEGER NOT NULL,
                from_node INTEGER,
                to_node INTEGER,
                port TEXT,
                channel INTEGER,
                rx_snr REAL,
                rx_rssi REAL,
                hop_start INTEGER,
                hop_limit INTEGER,
                via_mqtt INTEGER NOT NULL DEFAULT 0,
                encrypted INTEGER NOT NULL DEFAULT 0,
                direction TEXT NOT NULL DEFAULT 'rx',
                text_preview TEXT,
                raw_json TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_packets_time ON packets(timestamp_ms DESC);
            CREATE INDEX IF NOT EXISTS idx_packets_from ON packets(from_node);
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                packet_key TEXT NOT NULL UNIQUE,
                packet_id TEXT,
                timestamp_ms INTEGER NOT NULL,
                from_node INTEGER,
                to_node INTEGER,
                channel INTEGER NOT NULL DEFAULT 0,
                direction TEXT NOT NULL,
                text TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'received'
            );
            CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(timestamp_ms DESC);
            CREATE TABLE IF NOT EXISTS waypoints (
                source_id INTEGER NOT NULL,
                waypoint_id INTEGER NOT NULL,
                from_node INTEGER,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                icon INTEGER NOT NULL DEFAULT 0,
                expires_ms INTEGER NOT NULL DEFAULT 0,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                PRIMARY KEY(source_id, waypoint_id)
            );
            CREATE INDEX IF NOT EXISTS idx_waypoints_time ON waypoints(last_seen_ms DESC);
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_num INTEGER NOT NULL,
                source_id INTEGER NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                altitude REAL
            );
            CREATE INDEX IF NOT EXISTS idx_positions_time ON positions(timestamp_ms DESC);
            CREATE TABLE IF NOT EXISTS traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                origin INTEGER,
                destination INTEGER,
                route_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS node_sources (
                source_id INTEGER NOT NULL,
                node_num INTEGER NOT NULL,
                first_seen_ms INTEGER NOT NULL DEFAULT 0,
                last_seen_ms INTEGER NOT NULL DEFAULT 0,
                observed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(source_id,node_num)
            );
            CREATE INDEX IF NOT EXISTS idx_node_sources_node ON node_sources(node_num);
            CREATE TABLE IF NOT EXISTS node_pki (
                source_id INTEGER NOT NULL, node_num INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('known','absent','conflict')),
                fingerprint TEXT NOT NULL DEFAULT '', updated_ms INTEGER NOT NULL,
                PRIMARY KEY(source_id,node_num)
            );
            CREATE TABLE IF NOT EXISTS topology_processed (
                source_packet_key TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS links (
                source_id INTEGER NOT NULL,
                a INTEGER NOT NULL,
                b INTEGER NOT NULL,
                quality TEXT NOT NULL,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                observations INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(source_id,a,b,quality)
            );
            CREATE TABLE IF NOT EXISTS communications (
                source_id INTEGER NOT NULL,
                from_node INTEGER NOT NULL,
                to_node INTEGER NOT NULL,
                transport TEXT NOT NULL CHECK(transport IN ('radio','mqtt')),
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                observations INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(source_id,from_node,to_node,transport)
            );
            CREATE INDEX IF NOT EXISTS idx_communications_last ON communications(last_seen_ms DESC);
            CREATE TABLE IF NOT EXISTS communication_processed (
                source_packet_key TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_ms INTEGER NOT NULL,
                source_id INTEGER,
                level TEXT NOT NULL,
                description TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rf_samples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                node_num INTEGER NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                rx_good INTEGER,
                rx_bad INTEGER,
                channel_util REAL,
                air_util REAL,
                voltage REAL,
                battery INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_rf_samples_time
              ON rf_samples(source_id,node_num,timestamp_ms);
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)
            packet_columns = {row[1] for row in self._db.execute("PRAGMA table_info(packets)")}
            if "direction" not in packet_columns:
                self._db.execute("ALTER TABLE packets ADD COLUMN direction TEXT NOT NULL DEFAULT 'rx'")
            message_columns = {row[1] for row in self._db.execute("PRAGMA table_info(messages)")}
            if "radio_time_ms" not in message_columns:
                self._db.execute("ALTER TABLE messages ADD COLUMN radio_time_ms INTEGER")
            # wire_ts: horário do remetente como transmitido (MeshCore); author_node: quem escreveu o post
            # de um room server; as demais são das novas tentativas (message_retry).
            for name, kind in (("wire_ts", "INTEGER"), ("author_node", "INTEGER"), ("tries", "INTEGER NOT NULL DEFAULT 0"),
                               ("tried_ms", "INTEGER"), ("next_try_ms", "INTEGER")):
                if name not in message_columns:
                    self._db.execute("ALTER TABLE messages ADD COLUMN " + name + " " + kind)
            self._db.executescript("""
            CREATE TABLE IF NOT EXISTS message_sends (
                source_id INTEGER NOT NULL, packet_id TEXT NOT NULL, message_id INTEGER NOT NULL,
                sent_ms INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_message_sends ON message_sends(source_id,packet_id);
            CREATE INDEX IF NOT EXISTS idx_message_sends_message ON message_sends(message_id);
            CREATE TABLE IF NOT EXISTS message_reactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, source_id INTEGER NOT NULL,
                from_node INTEGER NOT NULL, emoji TEXT NOT NULL, direction TEXT NOT NULL, timestamp_ms INTEGER NOT NULL,
                UNIQUE(message_id,from_node,emoji));
            CREATE INDEX IF NOT EXISTS idx_messages_packet ON messages(source_id,packet_id);
            CREATE TRIGGER IF NOT EXISTS messages_children AFTER DELETE ON messages BEGIN
                DELETE FROM message_reactions WHERE message_id=OLD.id;
                DELETE FROM message_sends WHERE message_id=OLD.id;
            END;
            """)
            columns = {row[1] for row in self._db.execute("PRAGMA table_info(nodes)")}
            if "voltage" not in columns:
                self._db.execute("ALTER TABLE nodes ADD COLUMN voltage REAL")
            if "friendly_name" not in columns:
                self._db.execute("ALTER TABLE nodes ADD COLUMN friendly_name TEXT NOT NULL DEFAULT ''")
            self._db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('retention',?)", (json.dumps(DEFAULT_RETENTION),))
            # #157: favoritos passam a ser uma lista única do aplicativo; na
            # migração, une os favoritos já confirmados por qualquer rádio.
            if self._db.execute("SELECT 1 FROM settings WHERE key='app_favorites_v1'").fetchone() is None:
                self._db.execute("""INSERT OR IGNORE INTO app_favorites(node_num,is_favorite,changed_ms,origin)
                  SELECT node_num,1,MAX(confirmed_ms),'radio' FROM node_favorites WHERE is_favorite=1 GROUP BY node_num""")
                self._db.execute("INSERT INTO settings(key,value) VALUES('app_favorites_v1','1')")
            # Run heavy archival provenance import once, not on every startup.
            migrated=self._db.execute("SELECT 1 FROM settings WHERE key='migrated_node_sources_v1'").fetchone()
            if migrated is None:
                self._db.execute("""INSERT OR IGNORE INTO node_sources(source_id,node_num,first_seen_ms,last_seen_ms,observed)
                  SELECT last_source_id,node_num,first_seen_ms,last_seen_ms,0
                  FROM nodes WHERE last_source_id IS NOT NULL""")
                self._db.execute("""INSERT INTO node_sources(source_id,node_num,first_seen_ms,last_seen_ms,observed)
                  SELECT source_id,from_node,MIN(timestamp_ms),MAX(timestamp_ms),1 FROM packets
                  WHERE from_node IS NOT NULL AND from_node>0 AND from_node<4294967295
                  GROUP BY source_id,from_node
                  ON CONFLICT(source_id,node_num) DO UPDATE SET
                    first_seen_ms=MIN(first_seen_ms,excluded.first_seen_ms),
                    last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),
                    observed=MAX(observed,excluded.observed)""")
                self._db.execute("INSERT INTO settings(key,value) VALUES('migrated_node_sources_v1','true')")
            # v0.6.43 (#164): Bluetooth sem PIN passa a entrar sem clique. Uma única vez, liga a
            # opção também em perfis que gravaram o padrão antigo (desligado) ao mexer em outra.
            if self._db.execute("SELECT 1 FROM settings WHERE key='ble_autoconnect_v0643'").fetchone() is None:
                row = self._db.execute("SELECT value FROM settings WHERE key='system'").fetchone()
                try:
                    stored = json.loads(row[0]) if row else None
                except (TypeError, ValueError):
                    stored = None
                if isinstance(stored, dict) and isinstance(stored.get("device_autoconnect"), dict):
                    stored["device_autoconnect"]["ble"] = True
                    self._db.execute("UPDATE settings SET value=? WHERE key='system'", (json.dumps(stored),))
                self._db.execute("INSERT INTO settings(key,value) VALUES('ble_autoconnect_v0643','1')")

    def close(self):
        with self._lock:
            self._db.close()

    def _rows(self, query, args=()):
        with self._lock:
            return [dict(row) for row in self._db.execute(query, args).fetchall()]

    def log(self, text: str, level: str = "info", source_id: int | None = None):
        # Never store secrets, config objects, credentials or packet payloads in operational logs.
        with self._lock, self._db:
            self._db.execute("INSERT INTO events(timestamp_ms,source_id,level,description) VALUES(?,?,?,?)", (now_ms(), source_id, level, str(text)[:360]))

    @staticmethod
    def _public_source(row: dict) -> dict:
        result = dict(row)
        config = json.loads(result.pop("config") or "{}")
        result["config"] = {k: ("********" if "password" in k or "secret" in k or "token" in k else v) for k, v in config.items()}
        result["has_password"] = bool(config.get("password"))
        result["enabled"] = bool(result["enabled"])
        return result

    def sources(self, public=True):
        result = self._rows("SELECT * FROM sources ORDER BY id")
        if public:
            return [self._public_source(r) for r in result]
        for r in result:
            r["config"] = json.loads(r["config"] or "{}")
        return result

    def source(self, source_id, public=False):
        with self._lock:
            row = self._db.execute("SELECT * FROM sources WHERE id=?", (int(source_id),)).fetchone()
        if not row:
            return None
        obj = dict(row)
        if public:
            return self._public_source(obj)
        obj["config"] = json.loads(obj["config"] or "{}")
        return obj

    def upsert_source(self, payload: dict):
        if not isinstance(payload, dict):
            raise ValueError("Dados inválidos")
        source_id = int(payload.get("id") or 0)
        existing = self.source(source_id) if source_id else None
        if source_id and existing is None:
            raise ValueError("Fonte não encontrada")
        kind = str(payload.get("kind") or (existing or {}).get("kind") or "").lower().strip()
        name = str(payload.get("name") or (existing or {}).get("name") or "").strip()[:72]
        if kind not in SOURCE_TYPES or not name:
            raise ValueError("Informe nome e tipo de fonte válidos")
        if "enabled" in payload:
            enabled = bool(payload["enabled"])
        else:
            enabled = bool(existing["enabled"]) if existing else True
        config = dict((existing or {}).get("config") or {})
        update = payload.get("config") or {}
        if not isinstance(update, dict):
            raise ValueError("Configuração inválida")
        # node_num: Node ID lido do rádio ao cadastrar (#149/#151), evita duplicatas.
        # protocol (#185): "meshtastic" (padrão) ou "meshcore" para rádios MeshCore Companion.
        allowed = {"serial": {"port", "baudrate", "node_num", "favorite_sync", "protocol"},
                   "tcp": {"host", "port", "node_num", "favorite_sync", "protocol"},
                   "ble": {"address", "node_num", "favorite_sync", "protocol", "pin"},
                   # #220: "bridge" marca o perfil para o enlace da ponte (publica no broker).
                   "mqtt": {"host", "port", "topic", "username", "password", "tls", "bridge"}}[kind]
        config = {k: v for k, v in config.items() if k in allowed} if existing and existing["kind"] == kind else {}
        for key, value in update.items():
            if key not in allowed:
                continue
            if key == "password" and value == "********":
                continue
            config[key] = value
        if kind != "mqtt":
            protocol = str(config.get("protocol") or "meshtastic").lower().strip()
            if protocol not in ("meshtastic", "meshcore"):
                raise ValueError("Protocolo deve ser Meshtastic ou MeshCore")
            config["protocol"] = protocol
            if kind == "ble" and config.get("pin") not in (None, ""):
                pin = str(config["pin"]).strip()
                if not pin.isdigit() or not 4 <= len(pin) <= 8:
                    raise ValueError("PIN Bluetooth: 4 a 8 dígitos")
                config["pin"] = pin
        if kind == "serial" and not str(config.get("port") or "").strip():
            raise ValueError("Informe a porta COM/serial")
        if kind == "tcp":
            if not str(config.get("host") or "").strip():
                raise ValueError("Informe o IP ou hostname")
            port = int(config.get("port") or (5000 if config.get("protocol") == "meshcore" else 4403))
            if not 1 <= port <= 65535: raise ValueError("Porta inválida")
            config["port"] = port
        if kind == "ble" and not str(config.get("address") or "").strip():
            raise ValueError("Informe o endereço/identificador Bluetooth LE")
        if kind == "mqtt":
            if not str(config.get("host") or "").strip(): raise ValueError("Informe o host MQTT")
            if not str(config.get("topic") or "").strip(): raise ValueError("Informe tópico MQTT")
            config["port"] = int(config.get("port") or (8883 if config.get("tls") else 1883))
            if not 1 <= config["port"] <= 65535: raise ValueError("Porta MQTT inválida")
            config["tls"] = bool(config.get("tls"))
            config["bridge"] = config.get("bridge") is True
        with self._lock, self._db:
            now = now_ms()
            if existing:
                self._db.execute("UPDATE sources SET name=?,kind=?,config=?,enabled=?,updated_ms=? WHERE id=?",
                                 (name,kind,json.dumps(config),int(enabled),now,source_id))
            else:
                source_id = self._db.execute("INSERT INTO sources(name,kind,config,enabled,created_ms,updated_ms) VALUES(?,?,?,?,?,?)",
                                             (name,kind,json.dumps(config),int(enabled),now,now)).lastrowid
        return self.source(source_id,public=True)

    def add_rf_sample(self, source_id, node_num, timestamp_ms, **fields):
        if node_num is None:
            return
        allowed = ("rx_good", "rx_bad", "channel_util", "air_util", "voltage", "battery")
        values = [fields.get(key) for key in allowed]
        if all(v is None for v in values):
            return
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO rf_samples(source_id,node_num,timestamp_ms," +
                ",".join(allowed) + ") VALUES(" + ",".join("?" for _ in range(3+len(allowed))) + ")",
                [int(source_id), int(node_num), int(timestamp_ms)] + values)

    def delete_source(self, source_id):
        # Maintain historical packet source_id for auditability; no ON DELETE CASCADE.
        with self._lock,self._db:
            self._db.execute("DELETE FROM sources WHERE id=?", (int(source_id),))

    SYSTEM_DEFAULTS = {"open_browser_on_start": False, "allow_lan_access": False,
                       "update_minutes": 15, "theme": "dark",
                       # #176: idioma da interface (português, inglês ou espanhol).
                       "language": "pt",
                       # #149: aviso ao detectar rádio novo, por tipo de conexão.
                       "device_autodetect": {"serial": True, "tcp": True, "ble": True},
                       # #155: USB verificado é adicionado e conectado sem clique e tem
                       # prioridade sobre Wi-Fi/BLE. #164: Bluetooth sem PIN também é pareado
                       # e incluído sem clique; Wi-Fi mantém o aviso por padrão.
                       "device_autoconnect": {"serial": True, "tcp": False, "ble": True},
                       "usb_priority": True,
                       # Mensagem particular sem confirmação vai de novo sozinha (message_retry).
                       "message_retry": True,
                       # #230: OTA automático (baixa, confere, fecha, instala e reabre).
                       "auto_update": True,
                       # Como no SDR Tool 1.0.10: desligado, só procura em "Verificar agora".
                       "check_updates": True}

    def ui_preferences(self):
        """Validated persisted map presentation options, independent of browser."""
        with self._lock:
            row=self._db.execute("SELECT value FROM settings WHERE key='ui_preferences'").fetchone()
        try:
            value=json.loads(row[0]) if row else {}
            return value if isinstance(value,dict) else {}
        except (TypeError,ValueError):
            return {}

    def save_ui_preferences(self,options):
        if not isinstance(options,dict):raise ValueError("Preferências inválidas")
        allowed={
            "mapWindow","mapMinObservations","mapBrightness","mapTerrainMaxSetting",
            "mapRfColor","mapRfWidth","mapInternetColor","mapInternetWidth",
            "mapShowLinksSetting","showMapMqttLinks","mapShowNodesSetting","mapShowWaypointsSetting","mapHeatmap","mapShowNamesSetting",
            "mapIdentifiedOnly","mapAutoZoom","soundEnabled","soundTheme","soundVolume",
            "soundDensity","soundMinInterval","soundMaxVoices","soundRouting","soundMessages",
            "soundAlerts","soundStereo","mapAnimateNodes","mapHighlightSource","mapHighlightRelay",
            "mapPulseSeconds","mapAnimationSpeed","mapType","mapRadar","mapRadarOpacity",
            "mapCoverage","mapRoutes","mapInsightHours","mapMeshcorePaths",
            "mapTerrain","terrainCut","terrainMax","terrainOpacity","terrainColor",
            "msgSoundEnabled","msgSoundPrivate","msgSoundChannel","msgSoundTone","msgSoundVolume"}
        # v0.6.61: o Relevo sombreado foi removido; a preferência antiga é descartada.
        options={k:v for k,v in options.items() if k!="mapHillshade"}
        if set(options)-allowed:raise ValueError("Opção de mapa desconhecida")
        if len(json.dumps(options))>12000:raise ValueError("Preferências excedem o limite")
        for k,v in options.items():
            if isinstance(v,(dict,list)) or v is None:raise ValueError("Valor inválido em "+k)
            if isinstance(v,str) and len(v)>100:raise ValueError("Valor muito longo em "+k)
        if "mapWindow" in options and options["mapWindow"] not in ("all","1h","12h","24h","7d","30d"):
            raise ValueError("Período do mapa inválido")
        if "mapInsightHours" in options and str(options["mapInsightHours"]) not in ("0","24","168","720"):
            raise ValueError("Período da análise inválido")
        if "msgSoundTone" in options and options["msgSoundTone"] not in MESSAGE_TONES:
            raise ValueError("Som de mensagem inválido")
        if "mapType" in options and options["mapType"] not in ("osm","topo","satellite","light","dark"):
            raise ValueError("Tipo de mapa inválido")
        for name,low,high in (("mapMinObservations",1,99999),("mapBrightness",20,150),
             ("mapTerrainMaxSetting",100,9000),("mapRfWidth",1,12),
             ("mapInternetWidth",1,12),("soundVolume",0,100),
             ("soundMinInterval",40,1000),("soundMaxVoices",1,12),("msgSoundVolume",0,100),
             ("terrainCut",0,9000),("terrainMax",100,9000),("terrainOpacity",20,100),
             ("mapRadarOpacity",10,100)):
            if name in options:
                try:num=float(options[name])
                except (TypeError,ValueError):raise ValueError("Número inválido em "+name)
                if not low<=num<=high:raise ValueError("Fora do intervalo em "+name)
        import re
        for color in ("mapRfColor","mapInternetColor","terrainColor"):
            if color in options and not re.fullmatch(r"#[0-9a-fA-F]{6}",str(options[color])):
                raise ValueError("Cor inválida: "+color)
        merged=self.ui_preferences()
        merged.update(options)
        with self._lock,self._db:
            self._db.execute("INSERT INTO settings(key,value) VALUES('ui_preferences',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (json.dumps(merged,ensure_ascii=False),))
        return merged

    def start_language(self, language):
        """Primeiro uso: abre no idioma do sistema, ou em inglês se ele não existir aqui.

        Quem já usava o programa, ou já escolheu um idioma, continua como está."""
        with self._lock:
            used = self._db.execute("SELECT EXISTS(SELECT 1 FROM settings WHERE key='system') "
                                    "OR EXISTS(SELECT 1 FROM sources) OR EXISTS(SELECT 1 FROM nodes)").fetchone()[0]
        if used or not language:
            return
        code = str(language).replace("-", "_").split("_")[0].lower()
        self.set_system_settings({"language": code if code in LANGUAGES else "en"})

    def system_settings(self):
        """Global per-profile preferences shared across desktop and local web UI."""
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key='system'").fetchone()
        try:
            stored = json.loads(row[0]) if row else {}
            if not isinstance(stored, dict): stored = {}
        except (TypeError, ValueError):
            stored = {}
        data = dict(self.SYSTEM_DEFAULTS)
        data.update({k: stored[k] for k in data if k in stored})
        data["open_browser_on_start"] = data["open_browser_on_start"] is True
        # LAN access is not implemented without authenticated sessions.
        data["allow_lan_access"] = False
        n = data["update_minutes"]
        data["update_minutes"] = n if type(n) is int and 5 <= n <= 1440 else 15
        if data["theme"] not in ("dark", "gray", "light"):
            data["theme"] = "dark"
        if data["language"] not in LANGUAGES:
            data["language"] = "pt"
        detect = data["device_autodetect"] if isinstance(data["device_autodetect"], dict) else {}
        data["device_autodetect"] = {k: detect.get(k, True) is not False for k in ("serial", "tcp", "ble")}
        auto = data["device_autoconnect"] if isinstance(data["device_autoconnect"], dict) else {}
        defaults = self.SYSTEM_DEFAULTS["device_autoconnect"]
        data["device_autoconnect"] = {k: auto[k] if type(auto.get(k)) is bool else defaults[k]
                                      for k in ("serial", "tcp", "ble")}
        data["usb_priority"] = data["usb_priority"] is not False
        data["message_retry"] = data["message_retry"] is not False
        data["auto_update"] = data["auto_update"] is not False
        data["check_updates"] = data["check_updates"] is not False
        return data

    def set_system_settings(self, changes):
        if not isinstance(changes, dict) or not changes:
            raise ValueError("Informe preferências de Sistema")
        allowed = set(self.SYSTEM_DEFAULTS)
        if set(changes)-allowed:
            raise ValueError("Preferência desconhecida")
        if "allow_lan_access" in changes and changes["allow_lan_access"] is True:
            raise ValueError("Acesso LAN por esta opção antiga continua desligado. Use Configurações → Sistema → Acesso pela rede.")
        if "open_browser_on_start" in changes and type(changes["open_browser_on_start"]) is not bool:
            raise ValueError("Opção do navegador deve ser sim ou não")
        if "update_minutes" in changes and (type(changes["update_minutes"]) is not int or not 5 <= changes["update_minutes"] <= 1440):
            raise ValueError("Intervalo de atualização: 5 a 1440 minutos")
        if "check_updates" in changes and type(changes["check_updates"]) is not bool:
            raise ValueError("Procurar versão nova deve ser sim ou não")
        if "auto_update" in changes and type(changes["auto_update"]) is not bool:
            raise ValueError("Atualização automática deve ser sim ou não")
        if "theme" in changes and (not isinstance(changes["theme"], str) or
                                   changes["theme"] not in ("dark", "gray", "light")):
            raise ValueError("Tema deve ser Escuro, Cinza ou Claro")
        if "language" in changes and changes["language"] not in LANGUAGES:
            raise ValueError("Idioma deve ser um destes: " + ", ".join(LANGUAGES))
        if "device_autodetect" in changes:
            detect = changes["device_autodetect"]
            if (not isinstance(detect, dict) or set(detect) - {"serial", "tcp", "ble"}
                    or any(type(v) is not bool for v in detect.values())):
                raise ValueError("Detecção automática: informe sim ou não para USB, Wi-Fi e Bluetooth")
            changes = dict(changes)
            changes["device_autodetect"] = {**self.system_settings()["device_autodetect"], **detect}
        if "device_autoconnect" in changes:
            auto = changes["device_autoconnect"]
            if (not isinstance(auto, dict) or set(auto) - {"serial", "tcp", "ble"}
                    or any(type(v) is not bool for v in auto.values())):
                raise ValueError("Conexão automática: informe sim ou não para USB, Wi-Fi e Bluetooth")
            changes = dict(changes)
            changes["device_autoconnect"] = {**self.system_settings()["device_autoconnect"], **auto}
        if "usb_priority" in changes and type(changes["usb_priority"]) is not bool:
            raise ValueError("Prioridade USB deve ser sim ou não")
        if "message_retry" in changes and type(changes["message_retry"]) is not bool:
            raise ValueError("Insistir nas mensagens deve ser sim ou não")
        updated = self.system_settings()
        updated.update(changes)
        updated["allow_lan_access"] = False
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO settings(key,value) VALUES('system',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(updated),))
        return updated

    def _setting(self, key, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        try:
            return json.loads(row[0]) if row else default
        except (TypeError, ValueError):
            return default

    def _set_setting(self, key, value):
        with self._lock, self._db:
            self._db.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (key, json.dumps(value)))

    def bridge_settings(self):
        """#220: configuração da ponte Meshtastic ⇄ MeshCore (desligada por padrão)."""
        from .bridge import normalize_config
        stored = self._setting("bridge", {})
        try:
            return normalize_config(stored if isinstance(stored, dict) else {})
        except ValueError:
            # Configuração gravada que deixou de valer (ex.: conexão excluída): fica desligada.
            try:
                return normalize_config(dict(stored, enabled=False))
            except (ValueError, TypeError):
                return normalize_config({})

    def set_bridge_settings(self, changes):
        from .bridge import normalize_config
        if not isinstance(changes, dict):
            raise ValueError("Configuração da ponte inválida")
        current = self._setting("bridge", {})
        merged = dict(current if isinstance(current, dict) else {})
        merged.update(changes)
        cfg = normalize_config(merged)
        checks = (("meshtastic_source", "rádio Meshtastic"), ("meshcore_source", "rádio MeshCore"),
                  ("mqtt_source", "perfil MQTT"))
        for key, label in checks:
            sid = cfg[key]
            if not sid:
                continue
            src = self.source(sid)
            if not src:
                raise ValueError("A conexão escolhida como " + label + " não existe mais")
            conf = src["config"] or {}
            if key == "mqtt_source":
                if src["kind"] != "mqtt" or conf.get("bridge") is not True:
                    raise ValueError("Escolha um perfil MQTT com a opção \"usar para ponte (publicar)\" marcada")
            else:
                protocol = "meshcore" if key == "meshcore_source" else "meshtastic"
                if src["kind"] == "mqtt" or str(conf.get("protocol") or "meshtastic") != protocol:
                    raise ValueError("A conexão " + src["name"] + " não é um " + label)
        self._set_setting("bridge", cfg)
        return cfg

    def preferred_radio(self):
        """#152: rádio escolhido pelo usuário no seletor da barra superior."""
        value = self._setting("preferred_radio_source")
        return value if type(value) is int and value > 0 else None

    def set_preferred_radio(self, source_id, manual=True):
        self._set_setting("preferred_radio_source", int(source_id) if source_id else None)
        # v0.6.62: escolha manual no seletor vale enquanto o meio estiver disponível; trocas
        # automáticas (USB → BLE → Wi-Fi) não a substituem como "manual".
        self._set_setting("preferred_radio_manual", bool(source_id) and bool(manual))

    def preferred_radio_manual(self):
        return self._setting("preferred_radio_manual", True) is True

    def ignored_devices(self):
        """#149: dispositivos dispensados com "Nunca para este dispositivo"."""
        value = self._setting("device_detection_ignored", [])
        return {str(x) for x in value} if isinstance(value, list) else set()

    def ignore_device(self, key):
        keys = self.ignored_devices()
        keys.add(str(key)[:200])
        self._set_setting("device_detection_ignored", sorted(keys)[-500:])

    def retention(self):
        with self._lock:
            row = self._db.execute("SELECT value FROM settings WHERE key='retention'").fetchone()
        try:
            value = json.loads(row[0]) if row else {}
            return {k: int(value.get(k, 0)) for k in RETAIN_KEYS}
        except Exception:
            return dict(DEFAULT_RETENTION)

    def set_retention(self, payload):
        if not isinstance(payload,dict): raise ValueError("Retenções inválidas")
        updated = self.retention()
        for k,v in payload.items():
            if k not in RETAIN_KEYS: raise ValueError("Categoria de retenção desconhecida: " + k)
            v = int(v)
            if v < 0 or v > 36500: raise ValueError("Prazo inválido")
            updated[k] = v
        with self._lock,self._db:
            self._db.execute("INSERT INTO settings(key,value) VALUES('retention',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(updated),))
        return updated

    # #229: botão "Limpar" por categoria. Tabelas fixas por categoria; o nome da
    # tabela nunca vem do cliente. Favoritos, conexões, configurações e retenções ficam.
    PURGE_TABLES = {"nodes": ("nodes", "node_sources"), "packets": ("packets", "rf_samples"),
                    "messages": ("messages",), "positions": ("positions",), "traces": ("traces",),
                    "links": ("links",), "events": ("events",), "waypoints": ("waypoints",)}

    def retention_counts(self):
        """Quantos registros cada categoria de retenção tem agora (para a confirmação)."""
        with self._lock:
            return {key: sum(int(self._db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])
                             for table in tables if table != "node_sources")
                    for key, tables in self.PURGE_TABLES.items()}

    def purge(self, category):
        """Apaga todos os registros de uma categoria, sem considerar o prazo."""
        if not isinstance(category, str) or category not in self.PURGE_TABLES:
            raise ValueError("Categoria de limpeza desconhecida")
        removed = {}
        with self._lock, self._db:
            for table in self.PURGE_TABLES[category]:
                removed[table] = self._db.execute("DELETE FROM " + table).rowcount
        removed.pop("node_sources", None)
        return removed

    def cleanup(self):
        removed = {}
        days = self.retention()
        columns = {"nodes":"last_seen_ms", "packets":"timestamp_ms", "messages":"timestamp_ms",
                   "positions":"timestamp_ms", "traces":"timestamp_ms", "links":"last_seen_ms", "events":"timestamp_ms",
                   "rf_samples":"timestamp_ms","waypoints":"last_seen_ms"}
        with self._lock,self._db:
            for table,col in columns.items():
                if days["packets" if table == "rf_samples" else table] == 0:
                    removed[table] = 0
                else:
                    cutoff = now_ms() - days["packets" if table == "rf_samples" else table] * 86400000
                    cur = self._db.execute(f"DELETE FROM {table} WHERE {col} < ?",(cutoff,))
                    removed[table] = cur.rowcount
        return removed

    def upsert_node(self, num, source_id, timestamp_ms=None, observed=False, **kwargs):
        try:
            num = int(num)
            if num <= 0 or num >= 0xffffffff: return
        except (ValueError,TypeError):
            return
        ts = int(now_ms() if timestamp_ms is None else timestamp_ms)
        node_id=f"!{num & 0xffffffff:08x}"
        with self._lock,self._db:
            old = self._db.execute("SELECT * FROM nodes WHERE node_num=?",(num,)).fetchone()
            if old is None:
                self._db.execute("INSERT INTO nodes(node_num,node_id,first_seen_ms,last_seen_ms,last_source_id) VALUES(?,?,?,?,?)",
                                 (num,node_id,ts,ts,source_id))
                old = self._db.execute("SELECT * FROM nodes WHERE node_num=?",(num,)).fetchone()
            fields = {k: v for k,v in kwargs.items() if k in {"long_name","short_name","latitude","longitude","altitude","hw_model","role","battery","snr","voltage"} and v is not None and v != ""}
            aliases = json.loads(old["aliases"] or "[]")
            for name in (old["long_name"],old["short_name"],fields.get("long_name"),fields.get("short_name")):
                if isinstance(name,str) and name.strip() and name not in aliases and not name.startswith("!"):
                    aliases.append(name[:80])
            if aliases: fields["aliases"] = json.dumps(aliases[-48:],ensure_ascii=False)
            lat=fields.get("latitude")
            lon=fields.get("longitude")
            if lat is not None or lon is not None:
                if lat is None or lon is None or not (-90<=float(lat)<=90 and -180<=float(lon)<=180) or (abs(float(lat))<0.01 and abs(float(lon))<0.01):
                    fields.pop("latitude",None);fields.pop("longitude",None)
                elif ts >= int(old["position_ms"] or 0):
                    fields["position_ms"] = ts
                else:
                    fields.pop("latitude",None);fields.pop("longitude",None)
            fields["last_seen_ms"] = max(ts,int(old["last_seen_ms"] or 0))
            fields["last_source_id"] = source_id
            cols=list(fields)
            args=list(fields.values())+[num]
            self._db.execute("UPDATE nodes SET "+",".join(k+"=?" for k in cols)+" WHERE node_num=?",args)
            self._db.execute("""INSERT INTO node_sources(source_id,node_num,first_seen_ms,last_seen_ms,observed)
                VALUES(?,?,?,?,?) ON CONFLICT(source_id,node_num) DO UPDATE SET
                first_seen_ms=MIN(first_seen_ms,excluded.first_seen_ms),
                last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),
                observed=MAX(observed,excluded.observed)""",
                (int(source_id),num,ts,ts,int(bool(observed))))

    def set_node_pki(self, source_id, node_num, public_key):
        """Status of the remote public key in one radio's NodeDB; not proof of mutual exchange."""
        import base64
        import binascii
        import hashlib

        sid, num = int(source_id), int(node_num)
        if sid <= 0 or not 0 < num < 0xffffffff:
            raise ValueError("Identificador de chave pública inválido")
        key = None
        if isinstance(public_key, (bytes, bytearray)):
            key = bytes(public_key)
        elif isinstance(public_key, (list, tuple)) and len(public_key) == 32:
            if all(type(x) is int and 0 <= x <= 255 for x in public_key):
                key = bytes(public_key)
        elif isinstance(public_key, str) and public_key:
            try: key = base64.b64decode(public_key, validate=True)
            except (ValueError, binascii.Error): pass
        if key is not None and len(key) != 32:
            key = None
        fingerprint = hashlib.sha256(key).hexdigest() if key and any(key) else ""
        with self._lock, self._db:
            old = self._db.execute(
                "SELECT status,fingerprint FROM node_pki WHERE source_id=? AND node_num=?",
                (sid,num)).fetchone()
            previous = str(old["fingerprint"] or "") if old else ""
            status = "known" if fingerprint else "absent"
            if old and old["status"] == "conflict":
                status, fingerprint = "conflict", previous
            elif previous and fingerprint and previous != fingerprint:
                status, fingerprint = "conflict", previous
            self._db.execute("""INSERT INTO node_pki(source_id,node_num,status,fingerprint,updated_ms)
                VALUES(?,?,?,?,?) ON CONFLICT(source_id,node_num) DO UPDATE SET
                status=excluded.status,fingerprint=excluded.fingerprint,
                updated_ms=excluded.updated_ms""",
                (sid,num,status,fingerprint,now_ms()))
        return status

    def node_pki_rows(self):
        """API returns status only. Public keys/fingerprints are not exposed."""
        return self._rows("SELECT source_id,node_num,status,updated_ms FROM node_pki ORDER BY source_id,node_num")

    def delete_node_catalog(self, node_num):
        """Delete catalog only; retain packets, messages, positions and topology."""
        num = int(node_num)
        if not 0 < num < 0xffffffff:
            raise ValueError("Node ID inválido")
        with self._lock, self._db:
            self._db.execute("DELETE FROM node_pki WHERE node_num=?", (num,))
            self._db.execute("DELETE FROM node_sources WHERE node_num=?", (num,))
            deleted = self._db.execute("DELETE FROM nodes WHERE node_num=?", (num,)).rowcount
        return bool(deleted)

    def set_node_friendly_name(self, node_num, friendly_name):
        """Persistent local nickname: never changes the Meshtastic Node ID."""
        num = int(node_num)
        if not 0 < num < 0xffffffff:
            raise ValueError("Identificador de nó inválido")
        name = str(friendly_name).strip()
        if len(name) > 80 or any(ord(c) < 32 for c in name):
            raise ValueError("Nome amigável inválido (máximo 80 caracteres)")
        with self._lock, self._db:
            row = self._db.execute("SELECT node_num FROM nodes WHERE node_num=?", (num,)).fetchone()
            if row is None:
                raise ValueError("Nó não cadastrado")
            self._db.execute("UPDATE nodes SET friendly_name=? WHERE node_num=?", (name, num))
        return {"node_num": num, "friendly_name": name}

    def health(self, check=False):
        """Read-only SQLite diagnostics. Integrity PRAGMAs run only by request."""
        tables = ("sources","nodes","node_sources","packets","messages","positions","waypoints","communications",
                  "traces","links","topology_processed","events","rf_samples")
        with self._lock:
            counts = {name: int(self._db.execute(
                "SELECT COUNT(*) FROM "+name).fetchone()[0]) for name in tables}
            pages = int(self._db.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(self._db.execute("PRAGMA page_size").fetchone()[0])
            free_pages = int(self._db.execute("PRAGMA freelist_count").fetchone()[0])
            journal = str(self._db.execute("PRAGMA journal_mode").fetchone()[0])
            integrity = None
            foreign_keys = None
            if check:
                integrity = [row[0] for row in self._db.execute("PRAGMA quick_check").fetchall()][:20]
                foreign_keys = len(self._db.execute("PRAGMA foreign_key_check").fetchall())
        files = {}
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.path)+suffix)
            try: files["db" if not suffix else suffix[1:]] = candidate.stat().st_size
            except OSError: files["db" if not suffix else suffix[1:]] = 0
        backup_dir = self.path.parent / "backups"
        snapshots = sorted(backup_dir.glob("mesh-analyzer-*.sqlite3"),reverse=True) if backup_dir.exists() else []
        try: free_disk = shutil.disk_usage(self.path.parent).free
        except OSError: free_disk = None
        return {"counts":counts, "files_bytes":files,
                "total_bytes":sum(files.values()),"free_disk_bytes":free_disk,
                "page_count":pages,"page_size":page_size,"free_pages":free_pages,
                "journal":journal,"integrity":integrity,"foreign_key_violations":foreign_keys,
                "last_backup":snapshots[0].name if snapshots else None,
                "retention":self.retention()}

    def backup(self):
        """Online SQLite backup uses sqlite3 backup API; never raw-copies a live WAL DB."""
        folder = self.path.parent / "backups"
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        name = "mesh-analyzer-" + time.strftime("%Y%m%d-%H%M%S",time.localtime()) + "-" + str(now_ms()%1000).zfill(3) + ".sqlite3"
        dest = folder / name
        tmp = folder / (name+".part")
        target = None
        try:
            with self._lock:
                target = sqlite3.connect(str(tmp))
                self._db.backup(target,pages=128,sleep=0.1)
                target.close()
                target = None
            validation = sqlite3.connect(str(tmp))
            try:
                if validation.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Backup inconsistente")
            finally:
                validation.close()
            os.replace(tmp,dest)
            return {"file":name,"bytes":dest.stat().st_size}
        finally:
            if target is not None: target.close()
            tmp.unlink(missing_ok=True)

    def node_hop_rows(self, limit=10000):
        """Last physically received hop count per origin node *and* radio source.

        hopStart-hopLimit counts forwarding but does not identify intermediary
        relays or prove one physical RF link. MQTT is intentionally excluded.
        """
        return self._rows("""SELECT from_node,source_id,timestamp_ms,hops
          FROM (
            SELECT from_node,source_id,timestamp_ms,(hop_start-hop_limit) AS hops,
              ROW_NUMBER() OVER (PARTITION BY from_node,source_id
                                 ORDER BY timestamp_ms DESC,id DESC) AS rank
            FROM packets
            WHERE from_node IS NOT NULL AND from_node>0 AND from_node<4294967295
              AND via_mqtt=0 AND hop_start IS NOT NULL AND hop_limit IS NOT NULL
              AND hop_start BETWEEN 0 AND 15 AND hop_limit BETWEEN 0 AND 15
              AND hop_start>=hop_limit
          ) WHERE rank=1 ORDER BY timestamp_ms DESC LIMIT ?""",
          (max(1,min(int(limit),25000)),))

    def recover_node_roles(self):
        """Backfill only missing roles from stored NodeInfo; never alter RX times."""
        from .node_roles import decoded_user,normalize_role
        with self._lock,self._db:
            if self._db.execute("SELECT 1 FROM settings WHERE key='role_backfill_v0628'").fetchone():return 0
            rows=self._db.execute("""SELECT p.from_node,p.raw_json FROM packets p JOIN nodes n
                ON n.node_num=p.from_node WHERE (n.role IS NULL OR n.role='')
                AND p.port IN ('NODEINFO_APP','4') ORDER BY p.timestamp_ms DESC,p.id DESC LIMIT 20000""").fetchall()
            seen=set();updated=0
            for row in rows:
                num=row['from_node']
                if num in seen:continue
                try:
                    packet=json.loads(row['raw_json'] or '{}')
                    decoded=packet.get('decoded') or {}
                    role=normalize_role(decoded_user(decoded).get('role')) if isinstance(decoded,dict) else None
                except (ValueError,TypeError,AttributeError):continue
                if role is None:continue
                self._db.execute("UPDATE nodes SET role=? WHERE node_num=? AND (role IS NULL OR role='')",(role,num))
                updated+=1;seen.add(num)
            self._db.execute("INSERT INTO settings(key,value) VALUES('role_backfill_v0628','1')")
        return updated

    def request_node_favorite(self,source_id,node_num,value):
        if type(value) is not bool:raise ValueError("Favorito inválido")
        with self._lock,self._db:
            self._db.execute("INSERT OR REPLACE INTO favorite_requests VALUES(?,?,?,?)",
                             (int(source_id),int(node_num),int(value),now_ms()))

    def app_favorites(self):
        """#157: {node_num: {"is_favorite", "changed_ms", "origin"}}, inclusive remoções."""
        return {int(r["node_num"]):{"is_favorite":bool(r["is_favorite"]),"changed_ms":int(r["changed_ms"]),
                                    "origin":r["origin"]}
                for r in self._rows("SELECT * FROM app_favorites")}

    def set_app_favorite(self,node_num,is_favorite,origin="app",changed_ms=None):
        if type(is_favorite) is not bool:raise ValueError("Favorito inválido")
        num=int(node_num)
        if not 0<num<0xffffffff:raise ValueError("Número do nó inválido")
        with self._lock,self._db:
            self._db.execute("""INSERT INTO app_favorites(node_num,is_favorite,changed_ms,origin) VALUES(?,?,?,?)
              ON CONFLICT(node_num) DO UPDATE SET is_favorite=excluded.is_favorite,
              changed_ms=excluded.changed_ms,origin=excluded.origin""",
              (num,int(is_favorite),int(changed_ms or now_ms()),str(origin)[:12]))

    def radio_favorites(self,source_id):
        """Último estado conhecido do NodeDB de um rádio: {node_num: (favorito, confirmado_ms)}."""
        return {int(r["node_num"]):(bool(r["is_favorite"]),int(r["confirmed_ms"]))
                for r in self._rows("SELECT node_num,is_favorite,confirmed_ms FROM node_favorites WHERE source_id=?",
                                    (int(source_id),))}

    def set_node_favorite_from_radio(self,source_id,node_num,is_favorite):
        """Import an EXPLICIT boolean from a radio's NodeDB; never guess a favorite."""
        if type(is_favorite) is not bool:
            return False
        sid,num=int(source_id),int(node_num)
        if sid<=0 or not (0<num<0xffffffff):
            return False
        with self._lock,self._db:
            self._db.execute("DELETE FROM favorite_requests WHERE source_id=? AND node_num=? AND desired=?",
                             (sid,num,int(is_favorite)))
            self._db.execute("""INSERT INTO node_favorites(source_id,node_num,is_favorite,confirmed_ms)
              VALUES(?,?,?,?) ON CONFLICT(source_id,node_num) DO UPDATE SET
              is_favorite=excluded.is_favorite,confirmed_ms=excluded.confirmed_ms""",
              (sid,num,int(is_favorite),now_ms()))
        return True

    def node_rows(self, limit=5000):
        rows=self._rows("SELECT * FROM nodes ORDER BY last_seen_ms DESC LIMIT ?",(min(int(limit),15000),))
        faves=self._rows("SELECT source_id,node_num,is_favorite FROM node_favorites")
        pending=self._rows("SELECT source_id,node_num,desired AS is_favorite FROM favorite_requests")
        merged={(x["source_id"],x["node_num"]):x for x in faves}
        merged.update({(x["source_id"],x["node_num"]):x for x in pending})
        by_num={};known_num={}
        for item in merged.values():
            num,sid=int(item["node_num"]),int(item["source_id"])
            known_num.setdefault(num,[]).append(sid)
            if item["is_favorite"]:by_num.setdefault(num,[]).append(sid)
        app=self.app_favorites()
        # #159: resultado da última checagem de presença (tabela da automação).
        try:
            presence={int(x["node_num"]):x for x in self._rows("""SELECT node_num,state,attempts,sent_ms,last_reply_ms
              FROM auto_node_queries WHERE kind='ping' ORDER BY sent_ms""")}
        except sqlite3.OperationalError:
            presence={}
        for r in rows:
            r["aliases"]=json.loads(r["aliases"] or "[]")
            num=int(r["node_num"])
            r["favorite"]=bool(app.get(num,{}).get("is_favorite"))
            check=presence.get(num)
            r["presence"]={"state":check["state"],"attempts":int(check["attempts"]),"checked_ms":int(check["sent_ms"]),
                           "reply_ms":int(check["last_reply_ms"])} if check else None
            r["favorite_source_ids"]=by_num.get(num,[])
            r["favorite_known_source_ids"]=known_num.get(num,[])
            r["favorite_pending_source_ids"]=[x["source_id"] for x in pending if x["node_num"]==num]
        return rows

    def node_source_rows(self):
        return self._rows("SELECT * FROM node_sources ORDER BY source_id,node_num")

    def topology_processed(self, key):
        with self._lock:
            return self._db.execute("SELECT 1 FROM topology_processed WHERE source_packet_key=?",(key,)).fetchone() is not None

    def record_communication(self, key, source_id, timestamp_ms, from_node, to_node, via_mqtt=False):
        """Capture *logical* unicast traffic, not a claim of a direct RF hop.

        Idempotent across live ingestion and archival reconstruction. Broadcast
        and incomplete addresses are deliberately not promoted into line segments.
        """
        with self._lock,self._db:
            inserted=self._db.execute(
                "INSERT OR IGNORE INTO communication_processed(source_packet_key) VALUES(?)",
                (str(key),)).rowcount
            if not inserted:return False
            try:
                a,b=int(from_node),int(to_node)
            except (TypeError,ValueError):
                return False
            if not (0<a<0xffffffff and 0<b<0xffffffff) or a==b:return False
            ts=int(timestamp_ms)
            transport="mqtt" if via_mqtt else "radio"
            # Destination was addressed, not necessarily heard. Do not flag it online.
            self._db.execute("""INSERT OR IGNORE INTO nodes(
                 node_num,node_id,first_seen_ms,last_seen_ms,last_source_id)
                 VALUES(?,?,?,?,?)""",(b,f"!{b:08x}",0,0,int(source_id)))
            self._db.execute("""INSERT OR IGNORE INTO node_sources(
                 source_id,node_num,first_seen_ms,last_seen_ms,observed)
                 VALUES(?,?,?,?,0)""",(int(source_id),b,0,0))
            self._db.execute("""INSERT INTO communications(
              source_id,from_node,to_node,transport,first_seen_ms,last_seen_ms,observations)
              VALUES(?,?,?,?,?,?,1)
              ON CONFLICT(source_id,from_node,to_node,transport) DO UPDATE SET
              first_seen_ms=MIN(first_seen_ms,excluded.first_seen_ms),
              last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),
              observations=observations+1""",(int(source_id),a,b,transport,ts,ts))
            # Address in packet is *not* proof that the destination was heard.
            return True

    def communication_rows(self, limit=10000):
        return self._rows("""SELECT * FROM communications
               ORDER BY last_seen_ms DESC LIMIT ?""",(min(int(limit),20000),))

    def reprocess_archived_communications(self, limit=1000):
        """Replay a small, ordered batch from raw packets, safe against live RX.

        Progress is stored in communication_processed; reruns never double-count.
        A caller may loop asynchronously until remaining becomes zero.
        """
        rows=self._rows("""SELECT p.source_packet_key,p.source_id,p.timestamp_ms,
                  p.from_node,p.to_node,p.via_mqtt
                  FROM packets AS p LEFT JOIN communication_processed AS c
                    ON c.source_packet_key=p.source_packet_key
                  WHERE c.source_packet_key IS NULL ORDER BY p.id LIMIT ?""",
                  (max(1,min(int(limit),5000)),))
        recorded=0
        for row in rows:
            if self.record_communication(row["source_packet_key"],row["source_id"],
                row["timestamp_ms"],row["from_node"],row["to_node"],row["via_mqtt"]):
                recorded+=1
        return {"processed":len(rows),"communications":recorded,"remaining":len(rows)>=limit}

    def record_topology(self, key, source_id, timestamp_ms, edges, trace=None, historical=False):
        """Atomically store once per original packet; never invent direct RF status."""
        with self._lock,self._db:
            found=self._db.execute("SELECT 1 FROM topology_processed WHERE source_packet_key=?",(str(key),)).fetchone()
            if found:return False
            if trace:
                self._db.execute("INSERT INTO traces(source_id,timestamp_ms,origin,destination,route_json) VALUES(?,?,?,?,?)",
                    (source_id,timestamp_ms,trace["from"],trace["to"],json.dumps(trace)))
            for a,b,quality in list(dict.fromkeys(edges)):
                if not 0<a<b<0xffffffff:continue
                # A traceroute/neighbor reference is a source-specific mention;
                # it is NOT a reception by this node or evidence of being online.
                for num in (a,b):
                    self._db.execute("""INSERT OR IGNORE INTO nodes(node_num,node_id,
                          first_seen_ms,last_seen_ms,last_source_id)
                          VALUES(?,?,?,?,?)""",
                          (num,f"!{num:08x}",0,0,source_id))
                    self._db.execute("""INSERT INTO node_sources(
                          source_id,node_num,first_seen_ms,last_seen_ms,observed)
                          VALUES(?,?,?,?,1)
                          ON CONFLICT(source_id,node_num) DO UPDATE SET
                          last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),
                          observed=MAX(observed,excluded.observed)""",
                          (source_id,num,timestamp_ms,timestamp_ms))
                if historical:
                    # Earlier versions already stored some decoded edges; avoid
                    # inflating their observation count when backfilling packets.
                    present=self._db.execute("SELECT 1 FROM links WHERE source_id=? AND a=? AND b=? AND quality=?",
                                        (source_id,a,b,quality)).fetchone()
                    if present:continue
                self._db.execute("""INSERT INTO links(source_id,a,b,quality,first_seen_ms,last_seen_ms,observations)
                    VALUES(?,?,?,?,?,?,1) ON CONFLICT(source_id,a,b,quality) DO UPDATE SET
                    last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),
                    first_seen_ms=MIN(first_seen_ms,excluded.first_seen_ms),
                    observations=links.observations+1""",
                    (source_id,a,b,quality,timestamp_ms,timestamp_ms))
            self._db.execute("INSERT INTO topology_processed(source_packet_key) VALUES(?)",(str(key),))
        return True

    def reprocess_archived_topology(self, parser, limit=10000):
        """One-time migration for packets recorded before topology parsing existed."""
        rows=self._rows("""SELECT source_packet_key,source_id,timestamp_ms,raw_json,from_node,to_node,port
          FROM packets WHERE port IN ('TRACEROUTE_APP','NEIGHBORINFO_APP','70','71')
          AND source_packet_key NOT IN (SELECT source_packet_key FROM topology_processed)
          ORDER BY timestamp_ms DESC LIMIT ?""",(int(limit),))
        processed=0;linked=0
        for p in rows:
            try:
                packet=json.loads(p["raw_json"] or "{}")
                if not isinstance(packet,dict):continue
                # Correct old mislabeled numeric port 67 only when packet metadata
                # explicitly says traceroute; it is TELEMETRY in the protocol.
                kind,edges=parser(packet)
                if kind is None:continue
                self.record_topology(p["source_packet_key"],p["source_id"],
                            p["timestamp_ms"],edges or [],historical=True)
                processed+=1;linked+=len(edges or [])
            except (ValueError,TypeError,sqlite3.Error):continue
        return {"processed":processed,"candidate_edges":linked}

    def topology_diagnostics(self,source_id=None):
        args=() if source_id is None else (int(source_id),)
        where="" if source_id is None else " WHERE source_id=?"
        edges=self._rows("SELECT * FROM links"+where+" ORDER BY last_seen_ms DESC LIMIT 20000",args)
        coords={n["node_num"]:n for n in self._rows("SELECT node_num,latitude,longitude,position_ms FROM nodes")}
        visible=missing=0
        for edge in edges:
            a=coords.get(edge["a"]);b=coords.get(edge["b"])
            if a and b and all(n["latitude"] is not None and n["longitude"] is not None for n in (a,b)):
                visible+=1
            else:missing+=1
        return {"stored":len(edges),"drawable":visible,"missing_positions":missing,
                "note":"Relações de rota/neighbor não são prova de RF direto."}

    def add_packet(self, item:dict):
        fields=["source_id","packet_id","source_packet_key","timestamp_ms","from_node","to_node", "port","channel","rx_snr","rx_rssi","hop_start","hop_limit","via_mqtt","encrypted","direction","text_preview","raw_json"]
        with self._lock,self._db:
            try:
                values = dict(item)
                values.setdefault("via_mqtt",0)
                values.setdefault("encrypted",0)
                values.setdefault("direction","rx")
                self._db.execute("INSERT INTO packets("+",".join(fields)+") VALUES("+",".join("?" for _ in fields)+")",
                                 [values.get(k) for k in fields])
                return True
            except sqlite3.IntegrityError as exc:
                if "UNIQUE constraint failed" in str(exc):return False
                raise

    def add_message(self, item:dict):
        fields=["source_id","packet_key","packet_id","timestamp_ms","from_node","to_node","channel","direction","text","state","radio_time_ms",
                "wire_ts","author_node","tried_ms"]
        with self._lock,self._db:
            try:
                self._db.execute("INSERT INTO messages("+",".join(fields)+") VALUES("+",".join("?" for _ in fields)+")",
                                 [item.get(k) for k in fields])
                return self._db.execute("SELECT last_insert_rowid()").fetchone()[0]
            except sqlite3.IntegrityError: return None

    def upsert_waypoint(self, source_id, waypoint_id, from_node, ts, latitude, longitude,
                        name="", description="", icon=0, expires_ms=0):
        """One latest known waypoint per observing source, with historical provenance."""
        source_id, waypoint_id = int(source_id), int(waypoint_id)
        if not (0 < waypoint_id < 2**32): raise ValueError("Waypoint ID inválido")
        lat, lon = float(latitude), float(longitude)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Coordenadas inválidas do waypoint")
        if abs(lat)<0.000001 and abs(lon)<0.000001:
            raise ValueError("Waypoint em 0,0 sem posição confiável")
        ts = int(ts)
        icon = int(icon or 0)
        if not 0 <= icon <= 0x10ffff: icon = 0
        with self._lock, self._db:
            self._db.execute("""
               INSERT INTO waypoints(source_id,waypoint_id,from_node,latitude,longitude,
                  name,description,icon,expires_ms,first_seen_ms,last_seen_ms)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source_id,waypoint_id) DO UPDATE SET
                 from_node=excluded.from_node,latitude=excluded.latitude,
                 longitude=excluded.longitude,name=excluded.name,
                 description=excluded.description,icon=excluded.icon,
                 expires_ms=excluded.expires_ms,last_seen_ms=excluded.last_seen_ms
               WHERE excluded.last_seen_ms >= waypoints.last_seen_ms
            """,(source_id,waypoint_id,from_node,lat,lon,str(name)[:30],
                 str(description)[:100],icon,int(expires_ms or 0),ts,ts))

    def waypoint_rows(self, limit=5000):
        """Only active waypoints; expired records remain until normal retention cleanup."""
        return self._rows("""SELECT * FROM waypoints
           WHERE expires_ms=0 OR expires_ms>?
           ORDER BY last_seen_ms DESC LIMIT ?""",
           (now_ms(),min(int(limit),15000)))

    def add_position(self,num,source_id,ts,lat,lon,alt=None):
        with self._lock,self._db:
            self._db.execute("INSERT INTO positions(node_num,source_id,timestamp_ms,latitude,longitude,altitude) VALUES(?,?,?,?,?,?)",(num,source_id,ts,lat,lon,alt))

    def add_trace(self,source_id,ts,origin,dest,route):
        with self._lock,self._db:
            self._db.execute("INSERT INTO traces(source_id,timestamp_ms,origin,destination,route_json) VALUES(?,?,?,?,?)",(source_id,ts,origin,dest,json.dumps(route)))

    def add_link(self,source_id,a,b,ts,quality):
        a,b=sorted((int(a),int(b)))
        if a==b:return
        with self._lock,self._db:
            self._db.execute("""INSERT INTO links(source_id,a,b,quality,first_seen_ms,last_seen_ms,observations)
              VALUES(?,?,?,?,?,?,1) ON CONFLICT(source_id,a,b,quality) DO UPDATE SET
              last_seen_ms=MAX(last_seen_ms,excluded.last_seen_ms),observations=observations+1""",(source_id,a,b,quality,ts,ts))

    def packet_rows(self,limit=300,source_id=None):
        # #189: com uma conexão escolhida no topo, os últimos pacotes dela (não os de todas).
        where,args=("WHERE source_id=? ",[int(source_id)]) if source_id else ("",[])
        rows=self._rows("SELECT id,source_id,packet_id,timestamp_ms,from_node,to_node,port,channel,rx_snr,rx_rssi,hop_start,hop_limit,via_mqtt,encrypted,direction,text_preview,raw_json FROM packets "+where+"ORDER BY timestamp_ms DESC,id DESC LIMIT ?",(*args,min(int(limit),3000)))
        # v0.6.62: resumo legível do conteúdo (coluna "Conteúdo" do Tráfego); o JSON fica no detalhe.
        from .payload import describe
        from .delivery import add_trails
        add_trails(self,rows)
        for r in rows:
            raw=r.pop("raw_json",None)
            r["summary"]="" if r.get("encrypted") else describe(r.get("port"),raw,r.get("text_preview") or "")[0]
        return rows

    def packet_detail(self,packet_id):
        from .payload import packet_detail
        rows=self._rows("SELECT id,port,encrypted,text_preview,raw_json FROM packets WHERE id=?",(int(packet_id),))
        if not rows:raise LookupError("Pacote não encontrado")
        r=rows[0]
        if r["encrypted"]:return {"summary":"","fields":[{"label":"Conteúdo","value":"[conteúdo indisponível]"}],"json":r["raw_json"] or ""}
        return packet_detail(r)

    def search_messages(self, query="", node=None, days=None, limit=200):
        """#175: busca no histórico inteiro, sem diferenciar maiúsculas e acentos."""
        import unicodedata
        def norm(text):
            return "".join(c for c in unicodedata.normalize("NFD", str(text or "").casefold())
                           if unicodedata.category(c) != "Mn")
        needle = norm(query).strip()
        where, args = [], []
        if days:
            where.append("timestamp_ms>=?"); args.append(now_ms() - int(days) * 86400000)
        if node is not None:
            num = int(node)
            where.append("(from_node=? OR (to_node=? AND direction='tx'))"); args += [num, num]
        if not needle and node is None:
            raise ValueError("Informe um texto ou um nó para pesquisar")
        sql = "SELECT * FROM messages" + (" WHERE " + " AND ".join(where) if where else "") + \
              " ORDER BY timestamp_ms DESC,id DESC LIMIT 50000"
        result = []
        for row in self._rows(sql, tuple(args)):
            if needle and needle not in norm(row["text"]):
                continue
            result.append(row)
            if len(result) >= min(int(limit), 500):
                break
        return result

    def message_context(self, message_id, around=15):
        """Mensagens antes e depois de uma mensagem, na mesma conversa (#175)."""
        row = self._rows("SELECT * FROM messages WHERE id=?", (int(message_id),))
        if not row:
            raise LookupError("Mensagem não encontrada")
        m = row[0]
        broadcast = m["to_node"] in (None, 0xffffffff)
        if broadcast:
            cond, args = "(to_node IS NULL OR to_node=4294967295) AND channel=?", [m["channel"]]
        else:
            peer = m["from_node"] if m["direction"] == "rx" else m["to_node"]
            cond = ("((direction='rx' AND from_node=? AND to_node IS NOT NULL AND to_node<>4294967295) "
                    "OR (direction='tx' AND to_node=?))")
            args = [peer, peer]
        before = self._rows("SELECT * FROM messages WHERE " + cond + " AND (timestamp_ms<? OR (timestamp_ms=? AND id<?)) "
                            "ORDER BY timestamp_ms DESC,id DESC LIMIT ?", tuple(args + [m["timestamp_ms"], m["timestamp_ms"], m["id"], around]))
        after = self._rows("SELECT * FROM messages WHERE " + cond + " AND (timestamp_ms>? OR (timestamp_ms=? AND id>?)) "
                           "ORDER BY timestamp_ms,id LIMIT ?", tuple(args + [m["timestamp_ms"], m["timestamp_ms"], m["id"], around]))
        from .reactions import attach
        return {"message": m, "messages": attach(self, list(reversed(before)) + [m] + after)}

    def message_rows(self,limit=300,source_id=None):
        where,args=("WHERE source_id=? ",[int(source_id)]) if source_id else ("",[])
        from .reactions import attach
        return attach(self,self._rows("SELECT * FROM messages "+where+"ORDER BY timestamp_ms DESC,id DESC LIMIT ?",(*args,min(int(limit),3000))))

    def link_rows(self):
        return self._rows("SELECT * FROM links ORDER BY last_seen_ms DESC LIMIT 20000")

    def event_rows(self,limit=80):
        return self._rows("SELECT * FROM events ORDER BY timestamp_ms DESC LIMIT ?",(min(int(limit),500),))

    def stats(self, source_id=None):
        """Totais do banco; com source_id (#189), só o que chegou por aquela conexão."""
        with self._lock:
            def count(table):
                if source_id is None or table=="sources":
                    return int(self._db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0])
                if table=="nodes":
                    return int(self._db.execute("SELECT COUNT(DISTINCT node_num) FROM node_sources WHERE source_id=? AND observed=1",
                                                (int(source_id),)).fetchone()[0])
                cols={r[1] for r in self._db.execute("PRAGMA table_info("+table+")")}
                if "source_id" not in cols:
                    return int(self._db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0])
                return int(self._db.execute("SELECT COUNT(*) FROM "+table+" WHERE source_id=?",(int(source_id),)).fetchone()[0])
            return {k:count(k) for k in ("nodes","packets","messages","positions","traces","links","events","sources","waypoints","communications")}