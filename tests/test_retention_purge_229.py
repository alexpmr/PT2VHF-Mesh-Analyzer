"""#229: botão "Limpar" por categoria em Configurações → Retenções.

O purge apaga todos os registros da categoria, sem olhar o prazo, e nunca mexe em
configurações, conexões, retenções ou favoritos.
"""
import json
import tempfile
import unittest
from pathlib import Path

from mesh_analyzer.database import RETAIN_KEYS, Database, now_ms


class RetentionPurgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "archive.sqlite3")
        self.src = self.db.upsert_source({"name": "Bancada", "kind": "serial",
                                          "config": {"port": "COM4"}, "enabled": False})["id"]
        ts = now_ms()
        self.db.upsert_node(0x12345678, self.src, timestamp_ms=ts, observed=True, long_name="Estacao A")
        self.db.upsert_node(0x0badcafe, self.src, timestamp_ms=ts, observed=True, long_name="Estacao B")
        for i in range(3):
            self.db.add_packet({"source_id": self.src, "packet_id": str(i),
                                "source_packet_key": f"{self.src}:{i}", "timestamp_ms": ts,
                                "from_node": 0x12345678, "to_node": 0xffffffff,
                                "port": "TEXT_MESSAGE_APP", "channel": 0, "raw_json": "{}"})
        for i in range(2):
            self.db.add_message({"source_id": self.src, "packet_key": f"m{i}", "packet_id": str(i),
                                 "timestamp_ms": ts, "from_node": 0x12345678, "to_node": 0xffffffff,
                                 "channel": 0, "direction": "rx", "text": "oi", "state": "received"})
        self.db.set_retention({"messages": 30})
        with self.db._lock, self.db._db:
            self.db._db.execute("INSERT INTO rf_samples(source_id,node_num,timestamp_ms) VALUES(?,?,?)",
                                (self.src, 0x12345678, ts))
            self.db._db.execute("INSERT INTO app_favorites(node_num,is_favorite,changed_ms,origin) VALUES(?,?,?,?)",
                                (0x12345678, 1, ts, "app"))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def count(self, table):
        with self.db._lock:
            return int(self.db._db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0])

    def test_counts_cover_every_category(self):
        counts = self.db.retention_counts()
        self.assertEqual(set(counts), set(RETAIN_KEYS))
        self.assertEqual(counts["messages"], 2)
        self.assertEqual(counts["packets"], 4)  # 3 pacotes + 1 amostra RF
        self.assertEqual(counts["nodes"], 2)

    def test_purge_messages_only_touches_messages(self):
        removed = self.db.purge("messages")
        self.assertEqual(removed, {"messages": 2})
        self.assertEqual(self.count("messages"), 0)
        self.assertEqual(self.count("packets"), 3)
        self.assertEqual(self.count("nodes"), 2)
        # Configuração, conexões, retenções e favoritos ficam.
        self.assertEqual(self.db.retention()["messages"], 30)
        self.assertEqual(len(self.db.sources()), 1)
        self.assertEqual(self.count("app_favorites"), 1)

    def test_purge_packets_includes_rf_samples(self):
        removed = self.db.purge("packets")
        self.assertEqual(removed, {"packets": 3, "rf_samples": 1})
        self.assertEqual(self.count("packets") + self.count("rf_samples"), 0)
        self.assertEqual(self.count("messages"), 2)

    def test_purge_nodes_keeps_favorites(self):
        removed = self.db.purge("nodes")
        self.assertEqual(removed["nodes"], 2)
        self.assertEqual(self.count("nodes"), 0)
        self.assertEqual(self.count("node_sources"), 0)
        self.assertEqual(self.count("app_favorites"), 1)
        self.assertEqual(self.db.stats(self.src)["nodes"], 0)

    def test_every_category_can_be_purged(self):
        for key in RETAIN_KEYS:
            self.db.purge(key)
        self.assertEqual(sum(self.db.retention_counts().values()), 0)
        with self.db._lock:
            settings = {r[0] for r in self.db._db.execute("SELECT key FROM settings")}
        self.assertIn("retention", settings)

    def test_unknown_category_is_rejected_before_sql(self):
        for bad in ("settings", "sources", "messages; DROP TABLE nodes", "", None, 3):
            with self.assertRaises(ValueError):
                self.db.purge(bad)
        self.assertEqual(self.count("nodes"), 2)


class RetentionPurgeRouteTests(unittest.TestCase):
    """As rotas novas existem e validam pela lista fixa (sem tabela vinda do cliente)."""

    def test_routes_are_declared(self):
        source = (Path(__file__).resolve().parents[1] / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")
        self.assertIn('"/api/retention/purge"', source)
        self.assertIn('"/api/retention/counts"', source)
        self.assertIn("db.purge(", source)


if __name__ == "__main__":
    unittest.main()
