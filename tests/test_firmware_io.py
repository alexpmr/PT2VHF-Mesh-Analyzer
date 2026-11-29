"""#223: E/S da atualização de firmware, sem rede nem hardware (tudo simulado)."""
import hashlib
import io
import ssl
import tempfile
import threading
import unittest
from pathlib import Path

from mesh_analyzer import firmware_io as fio

URL = "https://release.meshtastic.org/2.7.26.54e0d8d/firmware-heltec-v3-2.7.26.54e0d8d.bin"


class FakeResponse(io.BytesIO):
    def __init__(self, data, url=URL, length=True):
        super().__init__(data)
        self._url = url
        self.headers = {"Content-Length": str(len(data))} if length else {}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeOpener:
    def __init__(self, data, url=URL):
        self.data, self.url, self.calls = data, url, 0

    def open(self, req, timeout=None):
        self.calls += 1
        return FakeResponse(self.data, self.url)


class Ssl(unittest.TestCase):
    def test_context_always_verifies(self):
        ctx = fio.ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_redirect_to_unapproved_host_is_refused(self):
        handler = fio._NoUnapprovedRedirect()
        with self.assertRaises(ValueError):
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/x.bin")


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "fw.bin"
        self.data = b"\xe9" + b"firmware" * 1000
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.md5 = hashlib.md5(self.data).hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def test_ok_with_size_sha_md5_and_cache(self):
        op = FakeOpener(self.data)
        seen = []
        got = fio.download(URL, self.dest, size=len(self.data), sha256=self.sha, md5=self.md5,
                           opener=op, report=lambda n, t: seen.append(n))
        self.assertFalse(got["cached"])
        self.assertEqual(got["sha256"], self.sha)
        self.assertEqual(self.dest.read_bytes(), self.data)
        self.assertEqual(seen[-1], len(self.data))
        again = fio.download(URL, self.dest, size=len(self.data), md5=self.md5, opener=op)
        self.assertTrue(again["cached"])
        self.assertEqual(op.calls, 1)

    def test_sha_mismatch_discards_file(self):
        with self.assertRaisesRegex(ValueError, "SHA-256 divergente"):
            fio.download(URL, self.dest, sha256="0" * 64, opener=FakeOpener(self.data))
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_md5_and_size_mismatch(self):
        with self.assertRaisesRegex(ValueError, "md5 divergente"):
            fio.download(URL, self.dest, md5="0" * 32, opener=FakeOpener(self.data))
        with self.assertRaisesRegex(ValueError, "Tamanho"):
            fio.download(URL, self.dest, size=3, opener=FakeOpener(self.data))
        self.assertFalse(self.dest.exists())

    def test_corrupt_cache_is_downloaded_again(self):
        self.dest.write_bytes(b"lixo")
        op = FakeOpener(self.data)
        got = fio.download(URL, self.dest, sha256=self.sha, opener=op)
        self.assertFalse(got["cached"])
        self.assertEqual(op.calls, 1)

    def test_unapproved_url_and_final_url(self):
        with self.assertRaises(ValueError):
            fio.download("https://evil.example/fw.bin", self.dest, opener=FakeOpener(self.data))
        with self.assertRaises(ValueError):
            fio.download(URL, self.dest, opener=FakeOpener(self.data, url="https://evil.example/x"))
        self.assertFalse(self.dest.exists())

    def test_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaisesRegex(RuntimeError, "cancelado"):
            fio.download(URL, self.dest, opener=FakeOpener(self.data), cancelled=ev)

    def test_too_big(self):
        with self.assertRaises(ValueError):
            fio.download(URL, self.dest, opener=FakeOpener(self.data), max_size=10)


class Uf2Drives(unittest.TestCase):
    def test_find_and_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "RAK4631").mkdir()
            (root / "RAK4631" / "INFO_UF2.TXT").write_text("UF2 Bootloader 0.6.1 lib/nrfx\nBoard-ID: WisBlock-RAK4631-Board\n")
            (root / "PENDRIVE").mkdir()
            drives = fio.find_uf2_drives([root])
            self.assertEqual(len(drives), 1)
            self.assertEqual(drives[0]["info"]["board-id"], "WisBlock-RAK4631-Board")
            src = root / "fw.uf2"
            src.write_bytes(b"U" * 200000)
            seen = []
            self.assertEqual(fio.copy_uf2(src, drives[0]["path"], report=lambda n, t: seen.append((n, t))), 200000)
            self.assertEqual((root / "RAK4631" / "fw.uf2").read_bytes(), src.read_bytes())
            self.assertEqual(seen[-1], (200000, 200000))

    def test_wait_gives_up(self):
        clock = iter([0, 0, 5, 10, 50])
        self.assertEqual(fio.wait_uf2_drive(timeout=8, roots=[], sleeper=lambda s: None,
                                            clock=lambda: next(clock)), [])

    def test_mount_roots_per_os(self):
        self.assertIn(Path("E:\\"), fio.candidate_mount_roots("win32"))
        self.assertEqual(fio.candidate_mount_roots("darwin"), [Path("/Volumes")])
        self.assertIn(Path("/media/alex"), fio.candidate_mount_roots("linux", {"USER": "alex"}))


class Touch(unittest.TestCase):
    def test_opens_at_1200_and_closes(self):
        events = []

        class Serial:
            def open(self):
                events.append(("open", self.port, self.baudrate))

            def close(self):
                events.append("close")
        fio.touch_1200bps("COM9", serial_module=type("M", (), {"Serial": Serial}))
        self.assertEqual(events, [("open", "COM9", 1200), "close"])


class Esptool(unittest.TestCase):
    """O esptool real é chamado no mesmo processo; só a porta é inexistente."""

    def test_version_runs_in_process(self):
        lines = fio.run_esptool(["version"])
        self.assertTrue(any(fio.esptool_version() in line for line in lines))

    def test_bad_port_is_an_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "a.bin"
            img.write_bytes(b"\xe9" + b"\0" * 1000)
            lines = []
            with self.assertRaises(Exception):
                fio.run_esptool(["--chip", "esp32s3", "--port", str(Path(tmp) / "nao-existe"), "--baud", "115200",
                                 "write-flash", "-z", "--flash-mode", "keep", "0x10000", str(img)], lines=lines)
            self.assertTrue(lines)  # mensagens capturadas, não impressas
            # Depois de um erro o esptool continua utilizável.
            self.assertTrue(fio.run_esptool(["version"]))


if __name__ == "__main__":
    unittest.main()
