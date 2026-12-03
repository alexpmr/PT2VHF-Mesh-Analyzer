"""#252: o OTA automático age assim que a versão nova é detectada, sem esperar o próximo ciclo."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mesh_analyzer import app
from mesh_analyzer.updater import AutoUpdater
from tests.test_auto_update_230 import FakeManager, FakeMonitor

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class FakeWake:
    """Evento falso: registra cada espera e roda um passo do roteiro, sem thread nem relógio."""
    def __init__(self, steps):
        self.steps = list(steps)
        self.timeouts = []
        self.was_set = False

    def wait(self, timeout):
        self.timeouts.append(timeout)
        self.steps.pop(0)()

    def set(self):
        self.was_set = True

    def clear(self):
        pass


class WakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.manager = FakeManager(tmp.name)
        self.auto = AutoUpdater(self.manager, FakeMonitor(), enabled=lambda: True, busy_reason=lambda: None,
                                direct=lambda: True)

    def test_loop_follows_the_download_closely_and_installs(self):
        def verified():
            self.manager.phase = "verified"
        self.auto._wake = FakeWake([lambda: None, verified, self.auto._stop.set])
        self.auto._loop()
        self.assertEqual(self.manager.started, ["9.9.9"])
        self.assertEqual(self.manager.launched, 1)
        self.assertEqual(self.auto._wake.timeouts,
                         [AutoUpdater.TICK_S, AutoUpdater.DOWNLOAD_POLL_S, AutoUpdater.TICK_S])
        self.assertLessEqual(AutoUpdater.DOWNLOAD_POLL_S, 2)

    def test_wake_and_stop_interrupt_the_wait(self):
        self.auto.wake()
        self.assertTrue(self.auto._wake.is_set())
        self.auto._wake.clear()
        self.auto.stop()
        self.assertTrue(self.auto._wake.is_set() and self.auto._stop.is_set())


class FakeDb:
    def system_settings(self):
        return {"update_minutes": 15, "auto_update": True, "check_updates": True}


class FakeAuto:
    def __init__(self):
        self.wakes = 0

    def wake(self):
        self.wakes += 1

    def status(self):
        return {"state": "idle", "detail": ""}


class MonitorTests(unittest.TestCase):
    def monitor(self):
        monitor = app.ReleaseMonitor(FakeDb())
        monitor.auto = FakeAuto()
        return monitor

    def test_check_wakes_the_auto_updater(self):
        monitor = self.monitor()
        with mock.patch.object(app, "latest_release", return_value={"latest": "9.9.9", "available": True}):
            info = monitor.check(force=True)
        self.assertTrue(info["available"])
        self.assertEqual(monitor.auto.wakes, 1)

    def test_check_without_auto_updater_still_works(self):
        monitor = app.ReleaseMonitor(FakeDb())
        with mock.patch.object(app, "latest_release", return_value={"latest": "9.9.9", "available": True}):
            self.assertTrue(monitor.check(force=True)["available"])


class UiTests(unittest.TestCase):
    def test_button_does_not_invite_a_click_while_auto_update_is_about_to_start(self):
        # "idle" com versão disponível = o atualizador automático já vai agir.
        self.assertIn("['idle','downloading','installing'].includes(info.auto.state)){btn.classList.add('waiting')",
                      HTML)


if __name__ == "__main__":
    unittest.main()
