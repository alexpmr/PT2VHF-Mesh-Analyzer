"""Previsão × malha, melhor ponto pela cobertura, ruas nos PDFs e idioma do primeiro uso."""
import math
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_release_v0661 import CENTER, flat_tiles  # noqa: E402

from mesh_analyzer import basemap, survey, survey_pdf  # noqa: E402
from mesh_analyzer import coverage as C  # noqa: E402
from mesh_analyzer.database import Database, now_ms  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RIDGE = lambda la, lo: 250 if -16.075 < la < -16.065 else 0


def node(num, dlat, dlon=0.0):
    return {"node_num": num, "lat": CENTER[0] + dlat, "lon": CENTER[1] + dlon, "name": "Nó %d" % num}


def seen(heard, relayed=(), own=True):
    return {"days": 30, "own": own, "heard": {k: {"count": 1, "dbm": v} for k, v in heard.items()}, "relayed": set(relayed)}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "a.sqlite3")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def packet(self, source, num, rssi, snr, start, limit, mqtt=0, age=0):
        with self.db._db:
            self.db._db.execute(
                "INSERT INTO packets(source_id,packet_id,source_packet_key,timestamp_ms,from_node,rx_snr,rx_rssi,"
                "hop_start,hop_limit,via_mqtt) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (source, "1", "k%f" % self.db._db.total_changes, now_ms() - age, num, snr, rssi, start, limit, mqtt))


class Observed(Base):
    def test_direct_relayed_mqtt_and_old_packets(self):
        self.packet(1, 10, -100, 5, 3, 3)
        self.packet(1, 10, -110, -12, 3, 3)
        self.packet(1, 10, -90, 5, 3, 3)
        self.packet(1, 11, -90, 5, 3, 2)          # veio por outro nó
        self.packet(1, 12, -90, 5, 3, 3, mqtt=1)
        self.packet(1, 13, -90, 5, 3, 3, age=40 * 86400000)
        self.packet(2, 14, -90, 5, 3, 3)          # outro rádio
        found = C.observed_nodes(self.db, 99, [1])
        self.assertEqual(found["heard"], {10: {"count": 3, "dbm": -100.0}})
        self.assertEqual(found["relayed"], {11})

    def test_other_transmitter_uses_links_without_signal(self):
        self.db.add_link(1, 50, 51, now_ms(), "observed_route_unverified_rf")
        self.db.add_link(1, 50, 52, now_ms(), "mqtt")
        found = C.observed_nodes(self.db, 50)
        self.assertFalse(found["own"])
        self.assertEqual(found["heard"], {51: {"count": 1, "dbm": None}})
        self.assertEqual(found["relayed"], set())


class Check(unittest.TestCase):
    NODES = [node(1, -0.03), node(2, -0.05), node(3, 0.06), node(4, 0.05), node(5, -0.02), node(6, 0.055)]

    def test_right_and_wrong_groups_and_calibration(self):
        tiles, patch = flat_tiles(ridge=RIDGE)
        params = {"max_km": 10, "clutter_m": 0, "tx_height_m": 2, "tx_power_dbm": 10}
        with patch:
            result = C.coverage(tiles, CENTER, params)
            covered, uncovered, _ = C.classify_nodes(result, self.NODES)
            self.assertEqual({x["node_num"] for x in covered}, {1, 2, 5})
            self.assertEqual({x["node_num"] for x in uncovered}, {3, 4, 6})
            check = C.compare(result, self.NODES, seen({1: -90, 3: -120}, {2, 4}))
            self.assertEqual([[x["node_num"] for x in check[k]] for k in ("right_heard", "wrong_heard", "wrong_silent", "right_silent")],
                             [[1], [3], [2], [4]])
            self.assertEqual((check["right"], check["compared"]), (2, 4))      # 5 e 6 nunca apareceram: ficam fora
            self.assertIsNone(C.calibrate(tiles, result, check))               # poucos ouvidos
            # Nenhum nó atrás do plano é ouvido direto, só o vizinho: obstáculos mais altos explicam melhor.
            near = [node(1, -0.004), node(2, -0.006), node(5, -0.008), node(7, -0.08), node(8, -0.085)]
            check = C.compare(result, near, seen({1: None, 2: None, 5: None}, {7, 8}))
            self.assertEqual(len(check["wrong_silent"]), 2)
            found = C.calibrate(tiles, result, check)
        self.assertEqual(found["now"]["right"], 3)
        self.assertGreater(found["best"]["right"], 3)
        self.assertGreater(found["best"]["clutter_m"], 0)

    def test_single_path_agrees_with_the_grid(self):
        tiles, patch = flat_tiles(ridge=RIDGE)
        with patch:
            result = C.coverage(tiles, CENTER, {"max_km": 10})
            raster = C._Raster(tiles, CENTER, 10000, 11)
            points = [(x["lat"], x["lon"]) for x in self.NODES]
            values = C._signal_to(raster, CENTER, result["params"], points, result["params"]["clutter_m"], 60)
        for point, value in zip(points, values):
            self.assertAlmostEqual(value, C.value_at(result, *point), delta=5)

    def test_recent_result_is_reused_and_name_is_not_part_of_the_key(self):
        tiles, patch = flat_tiles()
        recent = C.Recent(2)
        with patch, mock.patch.object(C, "coverage", wraps=C.coverage) as calc:
            first = recent.get(tiles, CENTER, {"max_km": 3, "name": "A"})
            again = recent.get(tiles, list(CENTER), {**first["params"], "name": "B"})
            self.assertEqual(calc.call_count, 1)
            self.assertEqual((first["params"]["name"], again["params"]["name"]), ("A", "B"))
            recent.get(tiles, CENTER, {"max_km": 4})
            self.assertEqual(calc.call_count, 2)


class BestPoint(unittest.TestCase):
    def points(self):
        # O mais alto fica preso atrás da serra; o segundo enxerga a planície e os nós.
        return {"points": [{"rank": 1, "lat": CENTER[0] + 0.045, "lon": CENTER[1], "elevation_m": 1010},
                           {"rank": 2, "lat": CENTER[0], "lon": CENTER[1], "elevation_m": 1000}]}

    def test_ranked_by_area_and_known_nodes(self):
        ring = lambda la, lo: 400 if 0.012 < math.hypot(la - CENTER[0] - 0.045, lo - CENTER[1]) < 0.02 else 0
        tiles, patch = flat_tiles(ridge=ring)
        nodes = [node(1, -0.03), node(2, -0.05, 0.02)]
        with patch:
            result = C.rank_by_reach(tiles, self.points(), nodes, {"max_km": 8, "tx_power_dbm": 14})
            same = C.rank_by_reach(tiles, self.points(), nodes, {"max_km": 8, "tx_power_dbm": 14}, "altitude")
        self.assertEqual([p["elevation_m"] for p in result["points"]], [1000, 1010])
        self.assertEqual([p["rank"] for p in result["points"]], [1, 2])
        self.assertEqual(result["points"][0]["nodes_reached"], 2)
        self.assertGreater(result["points"][0]["covered_km2"], result["points"][1]["covered_km2"])
        self.assertEqual([p["elevation_m"] for p in same["points"]], [1010, 1000])
        self.assertIn("covered_km2", same["points"][0])

    def test_area_of_open_terrain_is_the_whole_circle(self):
        tiles, patch = flat_tiles()
        with patch:
            result = C.rank_by_reach(tiles, self.points(), [], {"max_km": 5, "tx_height_m": 100, "tx_power_dbm": 30})
        self.assertAlmostEqual(result["points"][0]["covered_km2"], math.pi * 25, delta=5)

    def test_without_terrain_keeps_altitude_order(self):
        with mock.patch.object(C._Raster, "_load", side_effect=RuntimeError("sem internet")):
            result = C.rank_by_reach(survey.TerrainTiles(None), self.points(), [])
        self.assertEqual(result["order"], "altitude")
        self.assertIn("sem internet", result["reach_note"])
        self.assertNotIn("covered_km2", result["points"][0])


def street_tile(url):
    from PIL import Image
    out = BytesIO()
    Image.new("RGB", (256, 256), (240, 230, 220)).save(out, "PNG")
    return out.getvalue()


class Streets(unittest.TestCase):
    def test_few_tiles_kept_on_disk_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            asked = []
            get = lambda url: asked.append(url) or street_tile(url)
            image = basemap.Streets(tmp, get)(-16.2, -48.0, -16.0, -47.8)
            self.assertLessEqual(len(asked), basemap.MAX_TILES)
            self.assertAlmostEqual(image.width / image.height, math.cos(math.radians(16.1)) ** -1 * 0.2 / 0.2 * math.cos(math.radians(16.1)), delta=0.1)
            before = len(asked)
            self.assertIsNotNone(basemap.Streets(tmp, get)(-16.2, -48.0, -16.0, -47.8))
            self.assertEqual(len(asked), before)

    def test_offline_gives_up_at_the_first_tile(self):
        asked = []

        def fail(url):
            asked.append(url)
            raise OSError("sem rede")
        self.assertIsNone(basemap.Streets(None, fail)(-16.2, -48.0, -16.0, -47.8))
        self.assertEqual(len(asked), 1)

    def test_pdfs_with_and_without_streets(self):
        tiles, patch = flat_tiles()
        with patch:
            result = C.coverage(tiles, CENTER, {"max_km": 5})
        nodes = [node(1, -0.01)]
        check = {**C.compare(result, nodes, seen({1: -90})), "calibration": None}
        for streets in (None, lambda *box: None, basemap.Streets(None, street_tile)):
            body = survey_pdf.coverage_pdf(result, None, "x", *C.classify_nodes(result, nodes), check=check, streets=streets)
            self.assertTrue(body.startswith(b"%PDF"))
        with_streets = survey_pdf.coverage_map(result, survey_pdf.coverage_display(None), streets=basemap.Streets(None, street_tile))
        texts = [getattr(x, "text", "") for x in with_streets.contents]
        self.assertIn(basemap.ATTRIBUTION, texts)
        self.assertNotIn(basemap.ATTRIBUTION, [getattr(x, "text", "") for x in survey_pdf.coverage_map(
            result, survey_pdf.coverage_display(None)).contents])


class FirstLanguage(Base):
    def test_first_use_follows_the_system(self):
        for system, wanted in (("de_DE", "de"), ("pt-BR", "pt"), ("ja_JP", "en"), ("", "pt")):
            with self.subTest(system):
                self.db._db.execute("DELETE FROM settings")
                self.db.start_language(system)
                self.assertEqual(self.db.system_settings()["language"], wanted)

    def test_existing_choice_and_existing_users_are_kept(self):
        self.db.set_system_settings({"language": "it"})
        self.db.start_language("de_DE")
        self.assertEqual(self.db.system_settings()["language"], "it")
        self.db._db.execute("DELETE FROM settings")
        self.db.add_link(1, 1, 2, now_ms(), "x")
        with self.db._db:
            self.db._db.execute("INSERT INTO nodes(node_num,node_id,first_seen_ms,last_seen_ms) VALUES(1,'!1',1,1)")
        self.db.start_language("de_DE")
        self.assertEqual(self.db.system_settings()["language"], "pt")


class Automation(unittest.TestCase):
    def test_write_permission_only_where_it_publishes(self):
        text = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
        head, jobs = text.split("\njobs:\n", 1)
        self.assertIn("contents: read", head)
        self.assertNotIn("write", head)
        import re
        for name, body in re.findall(r"(?ms)^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)", jobs):
            self.assertEqual("write" in " ".join(re.findall(r"(?m)^      (?:contents|packages): \w+", body)),
                             name in ("publish-release", "publish_site", "publish-container"), name)


if __name__ == "__main__":
    unittest.main()
