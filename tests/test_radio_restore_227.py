"""#227: restaurar a configuração do rádio a partir do backup JSON da Atualização de firmware.

Tudo com rádio simulado (protobufs reais do Meshtastic e o driver MeshCore real
sobre um cliente falso). O teste com hardware fica no roteiro manual do PR.
"""
import asyncio
import base64
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from google.protobuf.json_format import MessageToDict
from meshcore import EventType
from meshtastic.protobuf import channel_pb2, localonly_pb2, mesh_pb2

from mesh_analyzer import radio_backup as rb
from mesh_analyzer.firmware_service import FirmwareService
from mesh_analyzer.meshcore_driver import MeshCoreInterface

WIFI_PSK = "senha-wifi-secreta-123"
TEAM_PSK = bytes(range(1, 33))
TEAM_PSK_B64 = base64.b64encode(TEAM_PSK).decode()
PRIVATE_KEY = bytes(range(100, 132))
MC_KEY = "a1b2c3d4" + "00" * 28
MC_SECRET = bytes.fromhex("00112233445566778899aabbccddeeff")


# --- Meshtastic simulado -----------------------------------------------------------
class FakeMtNode:
    def __init__(self, num, transactions=True):
        self.nodeNum = num
        self.localConfig = localonly_pb2.LocalConfig()
        self.moduleConfig = localonly_pb2.LocalModuleConfig()
        self.channels = [channel_pb2.Channel(index=i) for i in range(8)]
        self.calls = []
        self.iface = None
        if not transactions:
            self.beginSettingsTransaction = None
            self.commitSettingsTransaction = None

    def beginSettingsTransaction(self):  # noqa: F811 (removido acima quando a versão não tem)
        self.calls.append(("begin",))

    def commitSettingsTransaction(self):  # noqa: F811
        self.calls.append(("commit",))

    def writeConfig(self, name):
        self.calls.append(("config", name))

    def writeChannel(self, index, adminIndex=0):
        self.calls.append(("channel", index))

    def setOwner(self, long_name=None, short_name=None, is_licensed=False, is_unmessagable=None):
        self.calls.append(("owner", long_name, short_name))
        user = self.iface.nodesByNum[self.nodeNum]["user"]
        user["longName"], user["shortName"] = long_name, short_name


def mt_iface(num=0x0A1B2C3D, hw=43, ver="2.7.26.54e0d8d", transactions=True):
    node = FakeMtNode(num, transactions)
    iface = SimpleNamespace(metadata=mesh_pb2.DeviceMetadata(firmware_version=ver, hw_model=hw),
                            myInfo=SimpleNamespace(pio_env="heltec-v3", my_node_num=num), localNode=node,
                            nodesByNum={num: {"user": {"id": "!%08x" % num, "longName": "Meshtastic 2c3d",
                                                       "shortName": "2c3d", "hwModel": "HELTEC_V3"}}})
    node.iface = iface
    return iface


def configure(iface):
    """Configuração de campo, como estava antes de gravar o firmware."""
    node = iface.localNode
    cfg = node.localConfig
    cfg.lora.region = cfg.lora.RegionCode.Value("BR_902") if "BR_902" in cfg.lora.RegionCode.keys() else 1
    cfg.lora.modem_preset = cfg.lora.ModemPreset.Value("MEDIUM_FAST")
    cfg.lora.hop_limit = 5
    cfg.lora.tx_enabled = False          # valor padrão do proto: só entra no JSON novo (explícito)
    cfg.lora.tx_power = 20
    cfg.device.role = cfg.device.Role.Value("ROUTER_LATE")
    cfg.network.wifi_enabled = True
    cfg.network.wifi_ssid = "Casa"
    cfg.network.wifi_psk = WIFI_PSK
    cfg.security.private_key = PRIVATE_KEY
    node.moduleConfig.mqtt.enabled = True
    node.moduleConfig.mqtt.address = "mqtt.exemplo.org"
    node.moduleConfig.telemetry.device_update_interval = 900
    ch0, ch1 = node.channels[0], node.channels[1]
    ch0.role = channel_pb2.Channel.Role.PRIMARY
    ch0.settings.psk = b"\x01"
    ch1.role = channel_pb2.Channel.Role.SECONDARY
    ch1.settings.name = "Equipe"
    ch1.settings.psk = TEAM_PSK
    user = iface.nodesByNum[node.nodeNum]["user"]
    user["longName"], user["shortName"] = "PT2VHF Base", "PT2V"


def factory_defaults(iface):
    """O que sobra depois de "Apagar tudo e instalar": tudo no padrão, mesmo nó."""
    node = iface.localNode
    node.localConfig = localonly_pb2.LocalConfig()
    node.localConfig.lora.tx_enabled = True
    node.moduleConfig = localonly_pb2.LocalModuleConfig()
    node.channels = [channel_pb2.Channel(index=i) for i in range(8)]
    node.channels[0].role = channel_pb2.Channel.Role.PRIMARY
    node.calls.clear()
    user = iface.nodesByNum[node.nodeNum]["user"]
    user["longName"], user["shortName"] = "Meshtastic 2c3d", "2c3d"


# --- MeshCore simulado (cliente falso por baixo do driver real) -------------------------
def event(kind, payload):
    return SimpleNamespace(type=kind, payload=payload, attributes={})


class FakeMeshCoreRadio:
    def __init__(self, key=MC_KEY, model="Heltec V3", max_channels=8):
        self.key, self.model, self.max_channels = key, model, max_channels
        self.sent = []
        self.factory_reset()
        radio = self

        class Commands:
            async def send_device_query(self):
                return event(EventType.DEVICE_INFO, {"model": radio.model, "ver": "v1.17.1-d929643",
                                                     "max_channels": radio.max_channels})

            async def get_contacts(self):
                return event(EventType.CONTACTS, {})

            async def get_channel(self, idx):
                if idx >= radio.max_channels:
                    return event(EventType.ERROR, {})
                name, secret = radio.chans.get(idx, ("", bytes(16)))
                return event(EventType.CHANNEL_INFO, {"channel_idx": idx, "channel_name": name,
                                                      "channel_secret": secret, "channel_hash": "00"})

            async def set_channel(self, idx, name, secret=None):
                import hashlib
                if name.startswith("#") or secret is None:
                    secret = hashlib.sha256(name.encode()).digest()[:16]
                radio.sent.append(("set_channel", idx, name))
                radio.chans[idx] = (name, bytes(secret))
                return event(EventType.OK, {})

            async def set_name(self, name):
                radio.sent.append(("set_name", name))
                radio.info["name"] = name
                return event(EventType.OK, {})

            async def set_coords(self, lat, lon):
                radio.sent.append(("set_coords",))
                radio.info.update(adv_lat=lat, adv_lon=lon)
                return event(EventType.OK, {})

            async def set_radio(self, freq, bw, sf, cr):
                radio.sent.append(("set_radio", freq, bw, sf, cr))
                radio.info.update(radio_freq=freq, radio_bw=bw, radio_sf=sf, radio_cr=cr)
                return event(EventType.OK, {})

            async def set_tx_power(self, val):
                radio.sent.append(("set_tx_power", val))
                radio.info["tx_power"] = val
                return event(EventType.OK, {})

            async def set_other_params_from_infos(self, infos):
                radio.sent.append(("set_other_params",))
                radio.info.update(infos)
                return event(EventType.OK, {})

        self.commands = Commands()

    def factory_reset(self):
        self.info = {"public_key": self.key, "name": "MeshCore 1234", "adv_type": 1, "tx_power": 22, "max_tx_power": 22,
                     "adv_lat": 0.0, "adv_lon": 0.0, "multi_acks": 0, "adv_loc_policy": 0, "telemetry_mode_env": 0,
                     "telemetry_mode_loc": 0, "telemetry_mode_base": 0, "manual_add_contacts": False,
                     "radio_freq": 869.525, "radio_bw": 250.0, "radio_sf": 11, "radio_cr": 5}
        self.chans = {0: ("Public", bytes.fromhex("8b3387e9c5cdea6ac9e5edbaa115cd72"))}

    @property
    def self_info(self):
        return dict(self.info)

    def subscribe(self, kind, callback):
        pass

    async def start_auto_message_fetching(self):
        return None

    async def disconnect(self):
        return None


def mc_iface(radio):
    async def factory(kind, conf):
        return radio
    return MeshCoreInterface("serial", {"port": "COM9"}, on_packet=None, factory=factory)


def mc_configure(radio, iface):
    radio.info.update(name="PT2VHF Torre", radio_freq=915.8, radio_bw=125.0, radio_sf=10, radio_cr=7, tx_power=20,
                      adv_lat=-15.79, adv_lon=-47.88, manual_add_contacts=True, multi_acks=1, adv_loc_policy=1)
    radio.chans[1] = ("Equipe", MC_SECRET)
    radio.chans[2] = ("#brasilia", __import__("hashlib").sha256(b"#brasilia").digest()[:16])
    iface._apply_self_info(radio.self_info)


def mc_factory_reset(radio, iface):
    radio.factory_reset()
    radio.sent.clear()
    iface._apply_self_info(radio.self_info)


# --- serviço com fontes simuladas -------------------------------------------------------
class FakeDB:
    def __init__(self, kind="serial", protocol="meshtastic"):
        self.logs = []
        self._src = {"id": 1, "kind": kind, "name": "Rádio casa", "enabled": True,
                     "config": {"port": "COM7", "protocol": protocol}}

    def source(self, sid):
        return self._src if int(sid) == 1 else None

    def log(self, text, level="info", source_id=None):
        self.logs.append((level, text))


class FakeSources:
    def __init__(self, iface):
        self._lock = threading.RLock()
        self._config_lock = threading.RLock()
        self._interfaces = {1: iface}
        self._threads = {}

    def snapshot(self):
        return {"1": {"status": "connected"}}


class Base(unittest.TestCase):
    def service(self, iface, protocol="meshtastic"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.db = FakeDB(protocol=protocol)
        self.sources = FakeSources(iface)
        self.svc = FirmwareService(self.db, self.sources, tmp.name, fetch_json=lambda u: {}, download=None,
                                   export_backup=lambda db, data: {"file": "b.zip"}, sleeper=lambda s: None)
        return self.svc

    def backup_now(self):
        self.svc._backup({"backup_app": False, "backup_radio": True, "ident": {"source_id": 1}})
        self.svc._set("done", 100, "Firmware gravado")   # como no fim do fluxo real
        files = self.svc.backups()["data"]["backups"]
        self.assertEqual(len(files), 1)
        return files[0]["file"]

    def restore(self, name, **extra):
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        body = {"file": name, "source_id": 1, "token": preview["token"], "confirmed": True}
        body.update(extra)
        return preview, self.svc.restore(body)["data"]

    def assert_no_secrets(self, *blobs):
        text = json.dumps(blobs, ensure_ascii=False, default=str) + json.dumps(self.db.logs, ensure_ascii=False)
        text += "\n".join(self.svc.status()["data"]["log"])
        for secret in (WIFI_PSK, TEAM_PSK_B64, base64.b64encode(PRIVATE_KEY).decode(), MC_SECRET.hex(),
                       base64.b64encode(MC_SECRET).decode()):
            self.assertNotIn(secret, text)


class MeshtasticRoundTrip(Base):
    def setUp(self):
        self.iface = mt_iface()
        configure(self.iface)
        self.service(self.iface)
        self.original = (self.iface.localNode.localConfig.SerializeToString(deterministic=True),
                         self.iface.localNode.moduleConfig.SerializeToString(deterministic=True),
                         [c.SerializeToString(deterministic=True) for c in self.iface.localNode.channels])

    def test_backup_records_identity_and_explicit_fields(self):
        name = self.backup_now()
        data = json.loads((self.profile / "firmware" / "backups" / name).read_text("utf-8"))
        self.assertEqual(data["format"], 2)
        self.assertEqual(data["identity"]["node_num"], 0x0A1B2C3D)
        self.assertEqual(data["identity"]["model"], "HELTEC_V3")
        self.assertIs(data["localConfig"]["lora"]["txEnabled"], False)   # padrão do proto, mas explícito

    def test_backup_erase_restore_gives_back_channels_region_role_and_modules(self):
        name = self.backup_now()
        factory_defaults(self.iface)
        preview, result = self.restore(name)
        node = self.iface.localNode
        self.assertTrue(preview["same_radio"])
        self.assertEqual(node.localConfig.SerializeToString(deterministic=True), self.original[0])
        self.assertEqual(node.moduleConfig.SerializeToString(deterministic=True), self.original[1])
        self.assertEqual([c.SerializeToString(deterministic=True) for c in node.channels], self.original[2])
        self.assertEqual(self.iface.nodesByNum[node.nodeNum]["user"]["longName"], "PT2VHF Base")
        self.assertEqual(node.calls[0], ("begin",))
        self.assertEqual(node.calls[-1], ("commit",))
        self.assertIn(("config", "lora"), node.calls)
        self.assertIn(("config", "mqtt"), node.calls)
        self.assertIn(("channel", 1), node.calls)
        self.assertNotIn(("config", "bluetooth"), node.calls)    # igual ao atual: não regrava
        self.assertTrue(result["transaction"])
        self.assertEqual(result["state"], "write_requested")

    def test_preview_summary_shows_radio_date_and_what_will_be_applied(self):
        name = self.backup_now()
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        s = preview["summary"]
        self.assertEqual(s["protocol"], "meshtastic")
        self.assertEqual(s["node"], "!0a1b2c3d")
        self.assertEqual(s["model"], "HELTEC_V3")
        self.assertTrue(s["created"])
        self.assertEqual(s["owner"], "PT2VHF Base (PT2V)")
        self.assertEqual(s["role"], "ROUTER_LATE")
        self.assertEqual(s["modem_preset"], "MEDIUM_FAST")
        self.assertIn("mqtt", s["modules"])
        chans = {c["index"]: c for c in s["channels"]}
        self.assertEqual(chans[1]["name"], "Equipe")
        self.assertEqual(chans[1]["key"], "canal com chave")
        self.assertEqual(chans[0]["key"], "chave padrão")
        self.assert_no_secrets(preview)

    def test_no_secret_in_log_status_or_answers(self):
        name = self.backup_now()
        listing = self.svc.backups()
        factory_defaults(self.iface)
        preview, result = self.restore(name)
        self.assert_no_secrets(listing, preview, result)

    def test_old_v0664_backup_without_explicit_defaults_still_restores(self):
        node = self.iface.localNode
        old = {"app": "PT2VHF Mesh Analyzer", "created": "2026-11-29T10:00:00", "protocol": "meshtastic",
               "localConfig": MessageToDict(node.localConfig), "moduleConfig": MessageToDict(node.moduleConfig),
               "channels": [MessageToDict(c) for c in node.channels],
               "metadata": MessageToDict(self.iface.metadata), "owner": dict(self.iface.nodesByNum[node.nodeNum]["user"])}
        self.assertNotIn("txEnabled", old["localConfig"]["lora"])
        rb.write_backup(self.profile, 1, old, stamp="20261129-100000")
        factory_defaults(self.iface)
        preview, result = self.restore("radio-1-20261129-100000.json")
        self.assertTrue(preview["same_radio"])         # nó lido do owner.id
        self.assertFalse(node.localConfig.lora.tx_enabled)
        self.assertEqual(node.localConfig.SerializeToString(deterministic=True), self.original[0])

    def test_incompatible_fields_are_skipped_and_reported(self):
        name = self.backup_now()
        path = self.profile / "firmware" / "backups" / name
        data = json.loads(path.read_text("utf-8"))
        data["localConfig"]["lora"]["campoDoFuturo"] = 3
        data["localConfig"]["device"]["role"] = "PAPEL_INEXISTENTE"
        data["localConfig"]["grupoNovo"] = {"x": 1}
        data["moduleConfig"]["moduloNovo"] = {"enabled": True}
        path.write_text(json.dumps(data), "utf-8")
        factory_defaults(self.iface)
        preview, result = self.restore(name)
        skipped = {s["item"] for s in preview["skipped"]}
        self.assertTrue({"localConfig.lora.campoDoFuturo", "localConfig.device.role", "localConfig.grupoNovo",
                         "moduleConfig.moduloNovo"} <= skipped)
        self.assertEqual({s["item"] for s in result["skipped"]}, skipped)
        cfg = self.iface.localNode.localConfig
        self.assertEqual(cfg.device.role, 0)                       # pulado: ficou o do rádio
        self.assertEqual(cfg.lora.hop_limit, 5)                    # o resto do grupo foi aplicado

    def test_other_radio_needs_explicit_acceptance_and_never_gets_keys(self):
        name = self.backup_now()
        other = mt_iface(num=0x0BADCAFE, hw=9)
        factory_defaults(other)
        self.sources._interfaces[1] = other
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        self.assertFalse(preview["same_radio"])
        self.assertTrue(any("nó" in r for r in preview["mismatch"]))
        self.assertTrue(any("modelo" in r for r in preview["mismatch"]))
        with self.assertRaises(PermissionError):
            self.svc.restore({"file": name, "source_id": 1, "token": preview["token"], "confirmed": True})
        self.assertEqual(other.localNode.calls, [])
        result = self.svc.restore({"file": name, "source_id": 1, "token": preview["token"], "confirmed": True,
                                   "accept_other_radio": True})["data"]
        self.assertEqual(other.localNode.localConfig.lora.hop_limit, 5)
        self.assertEqual(other.localNode.localConfig.security.private_key, b"")
        self.assertNotIn(("config", "security"), other.localNode.calls)
        self.assertIn("localConfig.security", {s["item"] for s in result["skipped"]})

    def test_needs_confirmation_and_fresh_token(self):
        name = self.backup_now()
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        with self.assertRaises(PermissionError):
            self.svc.restore({"file": name, "source_id": 1, "token": preview["token"]})
        with self.assertRaises(PermissionError):
            self.svc.restore({"file": name, "source_id": 1, "token": "x" * 64, "confirmed": True})
        self.assertEqual(self.iface.localNode.calls, [])

    def test_backup_changed_after_preview_is_refused(self):
        name = self.backup_now()
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        path = self.profile / "firmware" / "backups" / name
        path.write_text(path.read_text("utf-8").replace("Equipe", "Outro"), "utf-8")
        with self.assertRaises(PermissionError):
            self.svc.restore({"file": name, "source_id": 1, "token": preview["token"], "confirmed": True})

    def test_library_without_transaction_writes_in_sequence(self):
        iface = mt_iface(transactions=False)
        configure(iface)
        self.sources._interfaces[1] = iface
        name = self.backup_now()
        factory_defaults(iface)
        _preview, result = self.restore(name)
        self.assertFalse(result["transaction"])
        self.assertNotIn(("begin",), iface.localNode.calls)
        self.assertEqual(iface.localNode.localConfig.lora.hop_limit, 5)

    def test_refused_while_flashing(self):
        name = self.backup_now()
        self.svc._state["phase"] = "flashing"
        with self.assertRaises(RuntimeError):
            self.svc.restore_preview({"file": name, "source_id": 1})

    def test_protocol_mismatch_is_never_applied(self):
        name = self.backup_now()
        self.sources._interfaces[1] = SimpleNamespace(is_meshcore=True, self_info={"public_key": MC_KEY},
                                                     device_info={"model": "X"})
        with self.assertRaises(ValueError):
            self.svc.restore_preview({"file": name, "source_id": 1})


class MeshCoreRoundTrip(Base):
    def setUp(self):
        self.radio = FakeMeshCoreRadio()
        self.iface = mc_iface(self.radio)
        self.addCleanup(self.iface.close)
        mc_configure(self.radio, self.iface)
        self.service(self.iface, protocol="meshcore")
        self.original = (dict(self.radio.info), dict(self.radio.chans))

    def test_backup_keeps_channel_secret_for_restore(self):
        name = self.backup_now()
        data = json.loads((self.profile / "firmware" / "backups" / name).read_text("utf-8"))
        self.assertEqual(data["identity"]["node_num"], 0xA1B2C3D4)
        chans = {c["index"]: c for c in data["channels"]}
        self.assertEqual(chans[1]["secret"], MC_SECRET.hex())

    def test_backup_restore_gives_back_name_radio_channels_and_params(self):
        name = self.backup_now()
        mc_factory_reset(self.radio, self.iface)
        preview, result = self.restore(name)
        self.assertTrue(preview["same_radio"])
        self.assertEqual(self.radio.info, self.original[0])
        self.assertEqual(self.radio.chans, self.original[1])
        self.assertIn(("set_radio", 915.8, 125.0, 10, 7), self.radio.sent)
        self.assertNotIn(("set_channel", 0, "Public"), self.radio.sent)   # já igual
        self.assertEqual(result["state"], "write_requested")
        self.assertEqual(self.iface.self_info["name"], "PT2VHF Torre")
        s = preview["summary"]
        self.assertEqual(s["owner"], "PT2VHF Torre")
        self.assertEqual(s["lora"], "915.8 MHz · BW 125.0 kHz · SF10 · CR7")
        self.assertEqual({c["name"]: c["key"] for c in s["channels"]}["Equipe"], "canal com chave")
        self.assert_no_secrets(preview, result, self.svc.backups())

    def test_old_backup_without_secret_skips_private_channel_only(self):
        old = {"app": "PT2VHF Mesh Analyzer", "created": "2026-11-29T10:00:00", "protocol": "meshcore",
               "self_info": dict(self.radio.info), "device_info": {"model": "Heltec V3", "ver": "v1.17.1"},
               "channels": [{"index": 0, "name": "Public", "empty": False}, {"index": 1, "name": "Equipe", "empty": False},
                            {"index": 2, "name": "#brasilia", "empty": False}]}
        rb.write_backup(self.profile, 1, old, stamp="20261129-100000")
        mc_factory_reset(self.radio, self.iface)
        preview, result = self.restore("radio-1-20261129-100000.json")
        skipped = {s["item"]: s["reason"] for s in result["skipped"]}
        self.assertIn("canal 1 (Equipe)", skipped)
        self.assertIn("chave", skipped["canal 1 (Equipe)"])
        self.assertEqual(self.radio.chans[2][0], "#brasilia")
        self.assertNotIn(1, self.radio.chans)
        self.assertEqual(self.radio.info["name"], "PT2VHF Torre")

    def test_incompatible_values_are_skipped(self):
        name = self.backup_now()
        path = self.profile / "firmware" / "backups" / name
        data = json.loads(path.read_text("utf-8"))
        data["self_info"]["tx_power"] = 30                     # acima do máximo deste rádio (22)
        data["channels"].append({"index": 12, "name": "#longe", "secret": MC_SECRET.hex()})
        path.write_text(json.dumps(data), "utf-8")
        mc_factory_reset(self.radio, self.iface)
        _preview, result = self.restore(name)
        skipped = {s["item"] for s in result["skipped"]}
        self.assertIn("potência", skipped)
        self.assertIn("canal 12 (#longe)", skipped)
        self.assertEqual(self.radio.info["tx_power"], 22)
        self.assertEqual(self.radio.info["name"], "PT2VHF Torre")

    def test_other_meshcore_radio_needs_acceptance(self):
        name = self.backup_now()
        other_radio = FakeMeshCoreRadio(key="0badcafe" + "11" * 28)
        other = mc_iface(other_radio)
        self.addCleanup(other.close)
        self.sources._interfaces[1] = other
        preview = self.svc.restore_preview({"file": name, "source_id": 1})["data"]
        self.assertFalse(preview["same_radio"])
        with self.assertRaises(PermissionError):
            self.svc.restore({"file": name, "source_id": 1, "token": preview["token"], "confirmed": True})
        self.assertEqual(other_radio.sent, [])


class BackupFiles(Base):
    def setUp(self):
        self.iface = mt_iface()
        configure(self.iface)
        self.service(self.iface)

    def test_list_download_and_delete(self):
        name = self.backup_now()
        item = self.svc.backups()["data"]["backups"][0]
        self.assertEqual(item["radio"], "PT2VHF Base")
        self.assertEqual(item["protocol"], "meshtastic")
        self.assertEqual(item["node"], "!0a1b2c3d")
        path = self.svc.backup_path(name)
        self.assertTrue(path.is_file())
        with self.assertRaises(PermissionError):
            self.svc.delete_backup({"file": name})
        self.svc.delete_backup({"file": name, "confirmed": True})
        self.assertFalse(path.exists())
        self.assertEqual(self.svc.backups()["data"]["backups"], [])

    def test_names_outside_the_folder_are_refused(self):
        for bad in ("../x.json", "radio-1-20261129-100000.json/../../a", "/etc/passwd", "radio-a.json", ""):
            with self.assertRaises(ValueError):
                self.svc.backup_path(bad)

    def test_status_after_flash_points_to_backup_for_restore(self):
        name = self.backup_now()
        self.assertEqual(Path(self.svc.status()["data"]["radio_backup"]).name, name)
        self.assertEqual(self.svc.status()["data"]["radio_backup_file"], name)

    def test_backups_folder_and_files_are_private(self):
        name = self.backup_now()
        if os.name == "posix":
            self.assertEqual(os.stat(self.svc.backup_path(name)).st_mode & 0o077, 0)


class Routes(unittest.TestCase):
    def setUp(self):
        import urllib.request
        from http.server import ThreadingHTTPServer
        from unittest import mock
        from mesh_analyzer.app import build_handler
        from mesh_analyzer.database import Database
        from mesh_analyzer.transports import SourceManager
        self.urllib = urllib.request
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"PT2VHF_MESH_DATA": self.tmp.name})
        self.env.start()
        self.db = Database(Path(self.tmp.name) / "mesh.sqlite3")
        self.sources = SourceManager(self.db)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), build_handler(self.db, self.sources, "tok", "<html></html>"))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        data = {"app": "PT2VHF Mesh Analyzer", "format": 2, "created": "2026-11-29T10:00:00", "protocol": "meshtastic",
                "identity": {"node_num": 1, "model": "HELTEC_V3", "firmware": "2.7.26", "name": "Base"},
                "channels": [{"settings": {"psk": TEAM_PSK_B64, "name": "Equipe"}, "role": "PRIMARY"}]}
        from mesh_analyzer.app import profile_dir
        rb.write_backup(profile_dir(), 1, data, stamp="20261129-100000")
        self.name = "radio-1-20261129-100000.json"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.sources.close()
        self.db.close()
        self.env.stop()
        self.tmp.cleanup()

    def get(self, path):
        with self.urllib.urlopen(self.base + path, timeout=5) as r:
            return r.status, dict(r.headers), r.read()

    def post(self, path, body, csrf="tok"):
        req = self.urllib.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                  headers={"Content-Type": "application/json", "X-PT2VHF-CSRF": csrf})
        try:
            with self.urllib.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except Exception as e:  # HTTPError
            return e.code, json.load(e)

    def test_list_has_no_secret(self):
        status, _h, body = self.get("/api/firmware/backups")
        self.assertEqual(status, 200)
        data = json.loads(body)["data"]["backups"]
        self.assertEqual([b["file"] for b in data], [self.name])
        self.assertNotIn(TEAM_PSK_B64, body.decode())

    def test_download_is_an_attachment(self):
        status, headers, body = self.get("/api/firmware/backups/download?file=" + self.name)
        self.assertEqual(status, 200)
        self.assertIn("attachment; filename=" + self.name, headers["Content-Disposition"])
        self.assertEqual(json.loads(body)["identity"]["model"], "HELTEC_V3")

    def test_download_refuses_other_paths(self):
        import urllib.error
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/firmware/backups/download?file=../mesh.sqlite3")
        self.assertEqual(ctx.exception.code, 400)

    def test_delete_needs_csrf_and_confirmation(self):
        self.assertEqual(self.post("/api/firmware/backups/delete", {"file": self.name, "confirmed": True}, csrf="x")[0], 403)
        code, body = self.post("/api/firmware/backups/delete", {"file": self.name})
        self.assertEqual(code, 409)
        self.assertTrue(body["needs_confirmation"])
        code, body = self.post("/api/firmware/backups/delete", {"file": self.name, "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(body["data"]["backups"], [])

    def test_refused_request_still_gets_its_answer(self):
        # O corpo é lido antes da recusa: sem isso o Windows derruba a conexão e o motivo se perde.
        for _ in range(20):
            code, body = self.post("/api/firmware/backups/delete", {"file": "x" * 15000}, csrf="x")
            self.assertEqual((code, body["success"]), (403, False))

    def test_preview_needs_connected_radio(self):
        code, body = self.post("/api/firmware/restore/preview", {"file": self.name, "source_id": 99})
        self.assertEqual(code, 400)
        code, body = self.post("/api/firmware/restore", {"file": self.name, "source_id": 1, "token": "x", "confirmed": True})
        self.assertEqual(code, 409)
        self.assertIn("expirada", body["error"])


class Interface(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_dialog_has_restore_offer_backups_section_and_safety_checks(self):
        html = (self.ROOT / "mesh_analyzer" / "ui.html").read_text("utf-8")
        start = html.index('<dialog id="firmwareDialog"')
        dialog = html[start:html.index("</dialog>", start)]
        for token in ('id="fwRestoreAfter"', ">Restaurar configuração<", 'id="fwBackupsBox"', "<summary>Backups</summary>",
                      'id="fwRestoreConfirmed"', 'id="fwRestoreOther"', 'id="fwRestoreGo" class="danger" disabled'):
            self.assertIn(token, dialog)
        js = html[html.index("function fwRestoreUpdate()"):html.index("async function fwRestoreOpen(")]
        self.assertIn("$('fwRestoreConfirmed').checked", js)
        self.assertIn("fwRestore.same_radio||$('fwRestoreOther').checked", js)

    def test_ui_script_runs_in_windows_workflow(self):
        self.assertTrue((self.ROOT / "scripts" / "test_ui_firmware_restore.cjs").is_file())
        workflow = (self.ROOT / ".github" / "workflows" / "windows.yml").read_text("utf-8")
        self.assertIn("'test_ui_firmware_restore'", workflow)


if __name__ == "__main__":
    unittest.main()
