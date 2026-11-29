"""#223: núcleo da atualização de firmware (sem rede, sem serial, sem disco)."""
import json
import unittest
from pathlib import Path

from mesh_analyzer import firmware as fw

FIX = Path(__file__).resolve().parent / "fixtures" / "firmware"
V = "2.7.26.54e0d8d"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class Versions(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(fw.parse_version("v2.7.26.54e0d8d"), (2, 7, 26))
        self.assertEqual(fw.parse_version("2.5.6.abc1234"), (2, 5, 6))
        self.assertEqual(fw.parse_version("v1.18.0-81dbae5"), (1, 18, 0))
        self.assertEqual(fw.parse_version("v1.0.0c"), (1, 0, 0))
        self.assertIsNone(fw.parse_version("rep-v6"))
        self.assertIsNone(fw.parse_version(""))
        self.assertIsNone(fw.parse_version(None))
        self.assertTrue(fw.is_newer("2.7.26.54e0d8d", "2.5.6.abc"))
        self.assertFalse(fw.is_newer("2.7.26", "2.7.26.54e0d8d"))
        self.assertIsNone(fw.is_newer("2.7.26", ""))


class ApprovedUrls(unittest.TestCase):
    def test_official_hosts_accepted(self):
        for url in (fw.MESHTASTIC_LIST_URL, fw.MESHTASTIC_HARDWARE_URL,
                    fw.meshtastic_file_url(V, "firmware-heltec-v3-" + V + ".bin"),
                    fw.MESHCORE_RELEASES_URL,
                    "https://github.com/meshcore-dev/MeshCore/releases/download/companion-v1.18.0/RAK_4631_companion_radio_usb-v1.18.0-81dbae5.uf2",
                    "https://objects.githubusercontent.com/github-production-release-asset/1?sig=x",
                    "https://release-assets.githubusercontent.com/github-production-release-asset/1?sig=x"):
            self.assertEqual(fw.approved_url(url), url)

    def test_everything_else_refused(self):
        for url in ("http://release.meshtastic.org/2.7.26/x.bin",
                    "https://release.meshtastic.org.evil.com/x.bin",
                    "https://evil.com/release.meshtastic.org/x.bin",
                    "https://user@release.meshtastic.org/x.bin",
                    "https://release.meshtastic.org:8443/x.bin",
                    "https://github.com/someone/MeshCore/releases/download/x/y.bin",
                    "https://api.github.com/repos/other/repo/releases",
                    "https://raw.githubusercontent.com/evil/x/master/a.bin",
                    "file:///etc/passwd", "", None):
            with self.assertRaises(ValueError, msg=url):
                fw.approved_url(url)


class MeshtasticCatalog(unittest.TestCase):
    def setUp(self):
        self.releases = fw.parse_meshtastic_releases(load("meshtastic_firmware_list.json"))
        self.devices = fw.parse_meshtastic_devices(load("meshtastic_device_hardware.json"))

    def test_releases_split_by_channel_and_sorted(self):
        stable = [r for r in self.releases if r["channel"] == "stable"]
        alpha = [r for r in self.releases if r["channel"] == "alpha"]
        self.assertEqual([r["version"] for r in stable], ["2.7.26.54e0d8d", "2.7.15.567b8ea"])
        self.assertEqual(alpha[0]["version"], "2.8.2.d5f1619")
        self.assertTrue(stable[0]["notes"].startswith("> [!WARNING]"))
        self.assertNotIn("\r", stable[0]["notes"])
        self.assertEqual(fw.latest(self.releases)["version"], V)
        self.assertEqual(fw.latest(self.releases, "alpha")["version"], "2.8.2.d5f1619")

    def test_malformed_list_raises(self):
        for bad in (None, [], {"releases": []}, {"releases": {"stable": "x"}}):
            with self.assertRaises(ValueError):
                fw.parse_meshtastic_releases(bad)
        # Entradas inválidas são ignoradas, não inventadas.
        got = fw.parse_meshtastic_releases({"releases": {"stable": [{"id": "lixo"}, {"id": "v2.6.11.60ec05e", "title": "x"}]}})
        self.assertEqual([r["version"] for r in got], ["2.6.11.60ec05e"])

    def test_devices_drop_portduino_and_unsupported(self):
        targets = {d["platformioTarget"] for d in self.devices}
        self.assertIn("heltec-v3", targets)
        self.assertTrue(all(d["architecture"] != "portduino" for d in self.devices))
        self.assertTrue(all(d["platform"] in ("esp32", "nrf52", "rp2040") for d in self.devices))

    def test_pio_env_is_exact_match(self):
        got = fw.meshtastic_candidates(self.devices, pio_env="heltec-v3", hw_model=43)
        self.assertEqual([d["platformioTarget"] for d in got], ["heltec-v3"])

    def test_hw_model_number_or_name(self):
        self.assertEqual([d["platformioTarget"] for d in fw.meshtastic_candidates(self.devices, hw_model=43)], ["heltec-v3"])
        self.assertEqual([d["platformioTarget"] for d in fw.meshtastic_candidates(self.devices, hw_model="HELTEC_V3")], ["heltec-v3"])

    def test_ambiguous_hw_model_returns_all(self):
        got = fw.meshtastic_candidates(self.devices, hw_model="RPI_PICO")
        self.assertEqual(sorted(d["platformioTarget"] for d in got), ["pico", "picow"])

    def test_unknown_hardware_returns_nothing(self):
        self.assertEqual(fw.meshtastic_candidates(self.devices, hw_model=9999), [])
        self.assertEqual(fw.meshtastic_candidates(self.devices, pio_env="nao-existe"), [])
        self.assertEqual(fw.meshtastic_candidates(self.devices), [])

    def test_release_targets(self):
        targets = fw.parse_release_targets(load("meshtastic_release_" + V + ".json"), V)
        self.assertIn("heltec-v3", targets)
        with self.assertRaises(ValueError):
            fw.parse_release_targets({"version": "2.7.15", "targets": []}, V)


class MeshtasticPlans(unittest.TestCase):
    def setUp(self):
        devices = fw.parse_meshtastic_devices(load("meshtastic_device_hardware.json"))
        self.dev = {d["platformioTarget"]: d for d in devices}

    def test_esp32_update_writes_app0_and_ota_at_manifest_offsets(self):
        man = fw.parse_mt_manifest(load("meshtastic_heltec-v3.mt.json"), "heltec-v3", V)
        plan = fw.meshtastic_plan(self.dev["heltec-v3"], man, V, "update")
        self.assertEqual(plan["method"], "esptool")
        self.assertEqual(plan["chip"], "esp32s3")
        self.assertFalse(plan["erase_all"])
        self.assertFalse(plan["erases_config"])
        self.assertEqual([(w["name"], w["offset"]) for w in plan["writes"]],
                         [("firmware-heltec-v3-" + V + ".bin", 0x10000), ("mt-esp32s3-ota.bin", 0x340000)])
        self.assertTrue(all(w["url"].startswith("https://release.meshtastic.org/2.7.26.54e0d8d/") for w in plan["writes"]))
        self.assertTrue(all(len(w["md5"]) == 32 and w["bytes"] > 0 for w in plan["writes"]))

    def test_esp32_full_erase_writes_factory_ota_and_littlefs(self):
        man = fw.parse_mt_manifest(load("meshtastic_heltec-v4.mt.json"), "heltec-v4", "2.7.18.dae4061")
        plan = fw.meshtastic_plan(self.dev["heltec-v4"], man, "2.7.18.dae4061", "full")
        self.assertTrue(plan["erase_all"])
        self.assertTrue(plan["erases_config"])
        self.assertEqual([(w["name"], w["offset"]) for w in plan["writes"]],
                         [("firmware-heltec-v4-2.7.18.dae4061.factory.bin", 0),
                          ("mt-esp32s3-ota.bin", 0x650000),
                          ("littlefs-heltec-v4-2.7.18.dae4061.bin", 0xc90000)])

    def test_manifest_of_other_board_is_refused(self):
        with self.assertRaises(ValueError):
            fw.parse_mt_manifest(load("meshtastic_heltec-v4.mt.json"), "heltec-v3", "2.7.18.dae4061")
        with self.assertRaises(ValueError):
            fw.parse_mt_manifest(load("meshtastic_heltec-v3.mt.json"), "heltec-v3", "2.7.15.567b8ea")

    def test_manifest_with_bad_file_name_is_refused(self):
        data = load("meshtastic_heltec-v3.mt.json")
        data["files"][0]["name"] = "../../evil.bin"
        with self.assertRaises(ValueError):
            fw.parse_mt_manifest(data, "heltec-v3", V)

    def test_nrf52_uses_uf2_and_refuses_full_erase(self):
        man = fw.parse_mt_manifest(load("meshtastic_rak4631.mt.json"), "rak4631", V)
        plan = fw.meshtastic_plan(self.dev["rak4631"], man, V, "update")
        self.assertEqual(plan["method"], "uf2")
        self.assertEqual(plan["platform"], "nrf52")
        self.assertEqual([w["name"] for w in plan["writes"]], ["firmware-rak4631-" + V + ".uf2"])
        with self.assertRaises(ValueError):
            fw.meshtastic_plan(self.dev["rak4631"], man, V, "full")

    def test_plan_refuses_manifest_for_other_device(self):
        man = fw.parse_mt_manifest(load("meshtastic_heltec-v3.mt.json"), "heltec-v3", V)
        with self.assertRaises(ValueError):
            fw.meshtastic_plan(self.dev["tbeam"], man, V, "update")

    def test_esptool_arguments(self):
        man = fw.parse_mt_manifest(load("meshtastic_heltec-v3.mt.json"), "heltec-v3", V)
        plan = fw.meshtastic_plan(self.dev["heltec-v3"], man, V, "update")
        argv = fw.esptool_argv(plan, "COM7", {"firmware-heltec-v3-" + V + ".bin": "/c/a.bin", "mt-esp32s3-ota.bin": "/c/b.bin"})
        self.assertEqual(argv[:6], ["--chip", "esp32s3", "--port", "COM7", "--baud", "115200"])
        self.assertIn("write-flash", argv)
        self.assertNotIn("--erase-all", argv)
        self.assertEqual(argv[-4:], ["0x10000", "/c/a.bin", "0x340000", "/c/b.bin"])
        with self.assertRaises(ValueError):
            fw.esptool_argv(plan, "COM7", {"firmware-heltec-v3-" + V + ".bin": "/c/a.bin"})
        with self.assertRaises(ValueError):
            fw.esptool_argv(plan, "", {})


class MeshCoreCatalog(unittest.TestCase):
    def setUp(self):
        self.releases = fw.parse_meshcore_releases(load("meshcore_releases.json"))

    def test_releases_grouped_by_kind(self):
        kinds = {(r["kind"], r["version"]) for r in self.releases}
        self.assertIn(("companion", "1.18.0"), kinds)
        self.assertIn(("repeater", "1.17.1"), kinds)
        self.assertEqual(fw.latest(self.releases, kind="companion")["version"], "1.18.0")
        asset = self.releases[0]["assets"][0]
        self.assertRegex(asset["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreater(asset["size"], 0)

    def test_assets_without_digest_are_dropped(self):
        data = load("meshcore_releases.json")[:1]
        data[0]["assets"][0]["digest"] = None
        got = fw.parse_meshcore_releases(data)
        self.assertEqual(len(got[0]["assets"]), len(data[0]["assets"]) - 1)

    def test_known_model_maps_to_prefixes(self):
        self.assertEqual(fw.meshcore_prefixes("Heltec V3"), ["Heltec_v3", "Heltec_WSL3"])
        self.assertEqual(fw.meshcore_prefixes("RAK 4631"), ["RAK_4631"])
        self.assertEqual(fw.meshcore_prefixes("modelo desconhecido"), [])

    def test_heltec_v3_usb_companion_esp32(self):
        got = fw.meshcore_candidates(self.releases, "Heltec V3", "companion_usb")
        # "Heltec V3" é o nome informado tanto pelo V3 quanto pelo WSL3: o usuário escolhe.
        self.assertEqual([c["prefix"] for c in got], ["Heltec_v3", "Heltec_WSL3"])
        c = got[0]
        self.assertEqual(c["platform"], "esp32")
        self.assertEqual(c["version"], "1.18.0")
        plan = fw.meshcore_plan(c, "update")
        self.assertEqual([(w["name"], w["offset"]) for w in plan["writes"]],
                         [("Heltec_v3_companion_radio_usb-v1.18.0-81dbae5.bin", 0x10000)])
        self.assertFalse(plan["erase_all"])
        full = fw.meshcore_plan(c, "full")
        self.assertEqual([(w["name"], w["offset"]) for w in full["writes"]],
                         [("Heltec_v3_companion_radio_usb-v1.18.0-81dbae5-merged.bin", 0)])
        self.assertTrue(full["erase_all"] and full["erases_config"])
        self.assertEqual(full["chip"], "auto")

    def test_rak4631_companion_is_nrf52_uf2(self):
        got = fw.meshcore_candidates(self.releases, "RAK 4631", "companion_ble", version="1.17.1")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["platform"], "nrf52")
        plan = fw.meshcore_plan(got[0], "update")
        self.assertEqual(plan["method"], "uf2")
        self.assertTrue(plan["writes"][0]["name"].endswith(".uf2"))
        with self.assertRaises(ValueError):
            fw.meshcore_plan(got[0], "full")

    def test_role_and_platform_other_prefix(self):
        got = fw.meshcore_candidates(self.releases, "Pico W", "repeater")
        self.assertEqual(got[0]["platform"], "rp2040")
        got = fw.meshcore_candidates(self.releases, "Heltec T114", "repeater")
        self.assertEqual(sorted(c["prefix"] for c in got), ["Heltec_t114", "Heltec_t114_without_display"])
        self.assertEqual(fw.meshcore_candidates(self.releases, "Heltec V3", "papel_invalido"), [])
        self.assertEqual(fw.meshcore_candidates(self.releases, "Desconhecido", "repeater"), [])

    def test_companion_role_never_matches_repeater_asset(self):
        for c in fw.meshcore_candidates(self.releases, "Heltec V3", "repeater"):
            for f in c["files"].values():
                self.assertIn("_repeater-", f["name"])

    def test_meshcore_role_from_transport(self):
        self.assertEqual(fw.meshcore_role_for("serial"), "companion_usb")
        self.assertEqual(fw.meshcore_role_for("ble"), "companion_ble")
        self.assertIsNone(fw.meshcore_role_for("tcp"))


class Confirmation(unittest.TestCase):
    def plan(self, **kw):
        base = {"protocol": "meshtastic", "target": "heltec-v3", "display": "Heltec V3", "version": V,
                "method": "esptool", "erase_all": False, "erases_config": False, "writes": [],
                "channel": "stable", "manual_model": False}
        base.update(kw)
        return base

    def test_token_changes_with_plan(self):
        a = fw.plan_token(self.plan())
        self.assertEqual(a, fw.plan_token(self.plan()))
        self.assertNotEqual(a, fw.plan_token(self.plan(version="2.7.15.567b8ea")))
        self.assertNotEqual(a, fw.plan_token(self.plan(erase_all=True)))

    def test_requires_explicit_confirmation(self):
        p = self.plan()
        tok = fw.plan_token(p)
        with self.assertRaises(PermissionError):
            fw.check_confirmation(p, {"token": tok})
        with self.assertRaises(PermissionError):
            fw.check_confirmation(p, {"token": "x" * 64, "confirmed": True})
        self.assertTrue(fw.check_confirmation(p, {"token": tok, "confirmed": True}))

    def test_erase_alpha_and_manual_model_need_their_own_acknowledgement(self):
        for extra, flag in (({"erase_all": True, "erases_config": True}, "accept_erase"),
                            ({"channel": "alpha"}, "accept_prerelease"),
                            ({"manual_model": True}, "accept_manual_model")):
            p = self.plan(**extra)
            ok = {"token": fw.plan_token(p), "confirmed": True}
            with self.assertRaises(PermissionError, msg=flag):
                fw.check_confirmation(p, ok)
            self.assertTrue(fw.check_confirmation(p, dict(ok, **{flag: True})))

    def test_summary_shows_model_versions_and_erase(self):
        text = fw.confirmation_text(self.plan(erase_all=True, erases_config=True), "2.5.6.abc")
        self.assertIn("Heltec V3", text)
        self.assertIn("2.5.6.abc → " + V, text)
        self.assertIn("APAGA", text)
        self.assertIn("mantém", fw.confirmation_text(self.plan(), "2.5.6.abc"))


class Uf2Info(unittest.TestCase):
    def test_parse_and_family(self):
        info = fw.parse_uf2_info("UF2 Bootloader 0.6.1 lib/nrfx (v2.0.0)\nModel: WisBlock RAK4631 Board\nBoard-ID: WisBlock-RAK4631-Board\nDate: Dec 1 2021\n")
        self.assertEqual(info["board-id"], "WisBlock-RAK4631-Board")
        self.assertTrue(fw.uf2_family_ok(info, "nrf52"))
        self.assertFalse(fw.uf2_family_ok(info, "rp2040"))
        pico = fw.parse_uf2_info("UF2 Bootloader v3.0\nModel: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n")
        self.assertTrue(fw.uf2_family_ok(pico, "rp2040"))
        self.assertFalse(fw.uf2_family_ok(pico, "nrf52"))
        self.assertFalse(fw.uf2_family_ok({}, "nrf52"))


if __name__ == "__main__":
    unittest.main()
