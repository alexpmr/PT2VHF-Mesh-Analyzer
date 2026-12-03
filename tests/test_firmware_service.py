"""#223: fluxo de atualização de firmware com rádio, rede, esptool e UF2 simulados."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from mesh_analyzer import firmware as fw
from mesh_analyzer.firmware_service import FirmwareService, public_check

FIX = Path(__file__).resolve().parent / "fixtures" / "firmware"
V = "2.7.26.54e0d8d"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


CATALOG = {
    fw.MESHTASTIC_LIST_URL: load("meshtastic_firmware_list.json"),
    fw.MESHTASTIC_HARDWARE_URL: load("meshtastic_device_hardware.json"),
    fw.meshtastic_manifest_url(V, "heltec-v3"): load("meshtastic_heltec-v3.mt.json"),
    fw.meshtastic_manifest_url(V, "rak4631"): load("meshtastic_rak4631.mt.json"),
    fw.MESHCORE_RELEASES_URL: load("meshcore_releases.json"),
}


class FakeDB:
    def __init__(self, sources):
        self._sources = sources
        self.logs = []

    def source(self, sid):
        return self._sources.get(int(sid))

    def log(self, text, level="info", source_id=None):
        self.logs.append((level, text))


class FakeSources:
    def __init__(self, ifaces, events):
        self._lock = threading.RLock()
        self._interfaces = dict(ifaces)
        self._threads = {}
        self.events = events

    def snapshot(self):
        return {str(k): {"status": "connected"} for k in self._interfaces}

    def disconnect(self, sid):
        self.events.append(("disconnect", sid))
        self._interfaces.pop(sid, None)

    def connect(self, sid):
        self.events.append(("connect", sid))


class Sync:
    """Thread que roda na hora: o teste vê o resultado final sem esperar."""

    def __init__(self, target, args=(), daemon=None, name=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def meshtastic_iface(hw=43, pio="heltec-v3", ver="2.5.6.abc1234", events=None):
    node = SimpleNamespace(nodeNum=1, localConfig=None, moduleConfig=None, channels=[],
                           enterDFUMode=lambda: events.append(("dfu",)))
    return SimpleNamespace(metadata=SimpleNamespace(firmware_version=ver, hw_model=hw),
                           myInfo=SimpleNamespace(pio_env=pio), localNode=node, nodesByNum={})


def meshcore_iface(model="RAK 4631", ver="v1.17.1-d929643"):
    return SimpleNamespace(is_meshcore=True, device_info={"model": model, "ver": ver},
                           self_info={"name": "MC"}, channels=lambda: [{"index": 0, "name": "Public"}])


class Base(unittest.TestCase):
    kind = "serial"
    protocol = "meshtastic"

    def make(self, iface, fail_download=None, esptool_error=None, drives=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.events = []
        conf = {"port": "COM7", "protocol": self.protocol} if self.kind == "serial" else {"address": "AA", "protocol": self.protocol}
        self.db = FakeDB({1: {"id": 1, "kind": self.kind, "name": "Rádio", "enabled": True, "config": conf}})
        self.sources = FakeSources({1: iface} if iface else {}, self.events)
        ev = self.events

        def download(url, dest, size=None, sha256=None, md5=None, report=None, cancelled=None):
            fw.approved_url(url)
            ev.append(("download", Path(dest).name, bool(sha256), bool(md5)))
            if fail_download:
                raise ValueError(fail_download)
            if report:
                report(size, size)
            return {"path": str(dest), "cached": False, "sha256": "f" * 64}

        def esptool(argv, report=None, lines=None):
            ev.append(("esptool", list(argv)))
            if esptool_error:
                raise RuntimeError(esptool_error)
            if report:
                report(10, 10)

        def wait(timeout=0, cancelled=None):
            ev.append(("wait", timeout))
            return drives.pop(0) if drives else []

        self.svc = FirmwareService(
            self.db, self.sources, self.tmp.name, fetch_json=lambda url: CATALOG[url], download=download,
            run_esptool=esptool, touch=lambda port: ev.append(("touch", port)), wait_drive=wait,
            copy_uf2=lambda src, drive, report=None: ev.append(("copy", Path(src).name, drive)),
            export_backup=lambda db, data: ev.append(("app-backup",)) or {"file": "b.zip"},
            sleeper=lambda s: None, thread_factory=Sync)
        return self.svc

    def confirm(self, result, **extra):
        payload = {"token": result["data"]["token"], "confirmed": True}
        payload.update(extra)
        return payload

    def names(self):
        return [e[0] for e in self.events]


class MeshtasticEsp32(Base):
    def test_check_shows_versions_notes_and_plan(self):
        svc = self.make(meshtastic_iface())
        r = svc.check(1)
        d = r["data"]
        self.assertEqual(d["identity"]["firmware"], "2.5.6.abc1234")
        self.assertEqual(d["release"]["version"], V)
        self.assertTrue(d["release"]["notes"])
        self.assertTrue(d["newer"])
        self.assertFalse(d["manual_model"])
        self.assertEqual(d["plan"]["chip"], "esp32s3")
        self.assertIn("2.5.6.abc1234 → " + V, d["confirmation"])
        pub = public_check(r)["data"]["plan"]
        self.assertEqual(pub["writes"][1]["offset"], "0x340000")

    def test_no_flash_without_explicit_confirmation(self):
        svc = self.make(meshtastic_iface())
        r = svc.check(1)
        with self.assertRaises(PermissionError):
            svc.start({"token": r["data"]["token"]})
        with self.assertRaises(PermissionError):
            svc.start({"token": "0" * 64, "confirmed": True})
        self.assertEqual(self.events, [])

    def test_full_flow_backup_download_close_flash_reopen(self):
        svc = self.make(meshtastic_iface())
        svc.start(self.confirm(svc.check(1)))
        st = svc.status()["data"]
        self.assertEqual(st["phase"], "done", st)
        self.assertEqual(st["progress"], 100)
        self.assertEqual(self.names(), ["app-backup", "download", "download", "disconnect", "esptool", "connect"])
        self.assertTrue(all(e[3] for e in self.events if e[0] == "download"))  # md5 conferido
        argv = next(e[1] for e in self.events if e[0] == "esptool")
        self.assertEqual(argv[:4], ["--chip", "esp32s3", "--port", "COM7"])
        self.assertNotIn("--erase-all", argv)
        backups = list((Path(self.tmp.name) / "firmware" / "backups").glob("radio-1-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text())["protocol"], "meshtastic")

    def test_full_erase_needs_its_own_acceptance(self):
        svc = self.make(meshtastic_iface())
        r = svc.check(1, mode="full")
        self.assertIn("APAGA", r["data"]["confirmation"])
        with self.assertRaises(PermissionError):
            svc.start(self.confirm(r))
        svc.start(self.confirm(r, accept_erase=True))
        argv = next(e[1] for e in self.events if e[0] == "esptool")
        self.assertIn("--erase-all", argv)
        self.assertIn("0x0", argv)

    def test_alpha_needs_its_own_acceptance(self):
        svc = self.make(meshtastic_iface())
        CATALOG[fw.meshtastic_manifest_url("2.8.2.d5f1619", "heltec-v3")] = dict(
            load("meshtastic_heltec-v3.mt.json"), version="2.8.2.d5f1619",
            files=[dict(f, name=f["name"].replace(V, "2.8.2.d5f1619")) for f in load("meshtastic_heltec-v3.mt.json")["files"]])
        r = svc.check(1, channel="alpha")
        self.assertEqual(r["data"]["release"]["version"], "2.8.2.d5f1619")
        with self.assertRaises(PermissionError):
            svc.start(self.confirm(r))
        svc.start(self.confirm(r, accept_prerelease=True))
        self.assertEqual(svc.status()["data"]["phase"], "done")

    def test_esptool_failure_reports_recovery_and_reopens(self):
        svc = self.make(meshtastic_iface(), esptool_error="Failed to connect to ESP32-S3")
        svc.start(self.confirm(svc.check(1)))
        st = svc.status()["data"]
        self.assertEqual(st["phase"], "error")
        self.assertIn("BOOT", st["error"])
        self.assertIn("BOOT", st["recovery"])
        self.assertEqual(self.names()[-1], "connect")

    def test_bad_hash_never_touches_the_radio(self):
        svc = self.make(meshtastic_iface(), fail_download="md5 divergente: o arquivo foi descartado")
        svc.start(self.confirm(svc.check(1)))
        st = svc.status()["data"]
        self.assertEqual(st["phase"], "error")
        self.assertIn("md5", st["error"])
        self.assertNotIn("disconnect", self.names())
        self.assertNotIn("esptool", self.names())

    def test_radio_changed_after_check_is_refused(self):
        svc = self.make(meshtastic_iface())
        r = svc.check(1)
        self.sources._interfaces[1] = meshtastic_iface(hw=4, pio="tbeam")
        with self.assertRaises(PermissionError):
            svc.start(self.confirm(r))
        self.assertEqual(self.events, [])

    def test_second_start_while_busy_is_refused(self):
        svc = self.make(meshtastic_iface())
        svc._state["phase"] = "flashing"
        with self.assertRaises(RuntimeError):
            svc.start({"token": "x"})
        with self.assertRaises(RuntimeError):
            svc.cancel()

    def test_cancel_before_flash(self):
        svc = self.make(meshtastic_iface())
        r = svc.check(1)
        svc._cancel.set()
        orig = svc._cancel.clear
        svc._cancel.clear = lambda: None  # cancelado logo depois do início
        svc.start(self.confirm(r))
        svc._cancel.clear = orig
        self.assertEqual(svc.status()["data"]["phase"], "cancelled")
        self.assertNotIn("esptool", self.names())


class UnknownHardware(Base):
    def test_unknown_hw_requires_manual_choice_and_warning(self):
        svc = self.make(meshtastic_iface(hw=9999, pio=None))
        d = svc.check(1)["data"]
        self.assertNotIn("plan", d)
        self.assertTrue(d["manual_model"])
        self.assertTrue(d["options"])
        self.assertIn("deixar o rádio sem funcionar", d["warnings"][0])
        r = svc.check(1, model="heltec-v3")
        self.assertTrue(r["data"]["manual_model"])
        with self.assertRaises(PermissionError):
            svc.start(self.confirm(r))
        svc.start(self.confirm(r, accept_manual_model=True))
        self.assertEqual(svc.status()["data"]["phase"], "done")

    def test_model_outside_official_list_is_refused(self):
        svc = self.make(meshtastic_iface(hw=9999, pio=None))
        with self.assertRaises(ValueError):
            svc.check(1, model="placa-inventada")

    def test_ambiguous_variants_offer_only_those(self):
        svc = self.make(meshtastic_iface(hw=47, pio=None))
        d = svc.check(1)["data"]
        self.assertEqual(sorted(o["id"] for o in d["options"]), ["pico", "picow"])


class MeshtasticNrf52(Base):
    def test_enter_dfu_then_copy_uf2_to_matching_drive(self):
        drives = [[{"path": "/media/RAK", "info": fw.parse_uf2_info("UF2 Bootloader lib/nrfx\nBoard-ID: WisBlock-RAK4631-Board")}]]
        events = []
        svc = self.make(None, drives=drives)
        self.sources._interfaces[1] = meshtastic_iface(hw=9, pio="rak4631", events=self.events)
        r = svc.check(1)
        self.assertEqual(r["data"]["plan"]["method"], "uf2")
        svc.start(self.confirm(r))
        self.assertEqual(svc.status()["data"]["phase"], "done", svc.status())
        self.assertEqual(self.names(), ["app-backup", "download", "dfu", "disconnect", "wait", "copy", "connect"])
        self.assertNotIn("touch", self.names())

    def test_drive_of_other_family_is_refused(self):
        drives = [[{"path": "/media/RPI", "info": fw.parse_uf2_info("UF2 Bootloader v3.0\nBoard-ID: RPI-RP2")}]]
        svc = self.make(None, drives=drives)
        self.sources._interfaces[1] = meshtastic_iface(hw=9, pio="rak4631", events=self.events)
        svc.start(self.confirm(svc.check(1)))
        st = svc.status()["data"]
        self.assertEqual(st["phase"], "error")
        self.assertIn("nRF52", st["error"])
        self.assertNotIn("copy", self.names())

    def test_full_erase_refused_for_uf2(self):
        svc = self.make(None)
        self.sources._interfaces[1] = meshtastic_iface(hw=9, pio="rak4631", events=self.events)
        with self.assertRaises(ValueError):
            svc.check(1, mode="full")


class MeshCoreSerial(Base):
    protocol = "meshcore"

    def test_rak4631_companion_usb_with_1200bps_touch(self):
        drives = [[], [{"path": "/media/RAK", "info": fw.parse_uf2_info("UF2 Bootloader lib/nrfx\nBoard-ID: WisBlock-RAK4631-Board")}]]
        svc = self.make(meshcore_iface(), drives=drives)
        r = svc.check(1)
        d = r["data"]
        self.assertEqual(d["identity"]["role"], "companion_usb")
        self.assertEqual(d["release"]["version"], "1.18.0")
        self.assertEqual(d["plan"]["writes"][0]["name"], "RAK_4631_companion_radio_usb-v1.18.0-81dbae5.uf2")
        svc.start(self.confirm(r))
        st = svc.status()["data"]
        self.assertEqual(st["phase"], "done", st)
        self.assertEqual(self.names(), ["app-backup", "download", "disconnect", "touch", "wait", "wait", "copy", "connect"])
        self.assertTrue(next(e for e in self.events if e[0] == "download")[2])  # SHA-256 conferido
        self.assertTrue(any("RESET" in line for line in st["log"]))

    def test_heltec_v3_is_ambiguous(self):
        svc = self.make(meshcore_iface(model="Heltec V3", ver="v1.17.1-d929643"))
        d = svc.check(1)["data"]
        self.assertEqual([o["id"] for o in d["options"]], ["Heltec_v3", "Heltec_WSL3"])
        r = svc.check(1, model="Heltec_v3")
        self.assertTrue(r["data"]["manual_model"])
        self.assertEqual(r["data"]["plan"]["writes"][0]["offset"], 0x10000)
        svc.start(self.confirm(r, accept_manual_model=True))
        argv = next(e[1] for e in self.events if e[0] == "esptool")
        self.assertEqual(argv[:2], ["--chip", "auto"])

    def test_role_change_warns(self):
        svc = self.make(meshcore_iface())
        d = svc.check(1, role="repeater")["data"]
        self.assertTrue(any("Repetidor" in w for w in d["warnings"]))
        self.assertIn("_repeater-", d["plan"]["writes"][0]["name"])


class MeshCoreBle(Base):
    protocol = "meshcore"
    kind = "ble"

    def test_esp32_over_ble_needs_usb_port(self):
        svc = self.make(meshcore_iface(model="Heltec V3"))
        r = svc.check(1, model="Heltec_v3")
        self.assertTrue(r["data"]["needs_port"])
        self.assertEqual(r["data"]["identity"]["role"], "companion_ble")
        with self.assertRaises(ValueError):
            svc.start(self.confirm(r, accept_manual_model=True))
        svc.start(self.confirm(r, accept_manual_model=True, port="/dev/ttyUSB0"))
        argv = next(e[1] for e in self.events if e[0] == "esptool")
        self.assertIn("/dev/ttyUSB0", argv)


if __name__ == "__main__":
    unittest.main()
