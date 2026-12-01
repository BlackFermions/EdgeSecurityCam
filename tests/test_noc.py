import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from src.noc.preview import Config, PreviewStore, normalize, sqlite_messages
from src.noc.sia import crc16, event_frame, pack, unpack
from tools.noc import mqtt_messages


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
TOPIC = "noc/v1/piloto-02/evento/veredicto"
MESSAGE = {"v": 1, "nodo": "piloto-02", "instancia": "instancia-prueba",
           "id": "mensaje-1", "tipo": "veredicto", "ocurrido_en": NOW.isoformat(),
           "datos": {"alarma_id": "alarma-1", "camara": "192.168.100.109", "veredicto": "confirmada"}}


class SiaFrameTests(unittest.TestCase):
    def test_crc_independent_check_value(self):
        # Valor de comprobación publicado de CRC-16/ARC; no deriva del encoder.
        self.assertEqual(crc16(b"123456789"), 0xBB3D)

    def test_independent_ack_vector(self):
        # Vector público de Swissdotnet SerializationStandardTest (2015 timestamp).
        frame = b'\n2729002e"ACK"0001L0#080027E62A64[]_16:07:07,04-14-2015\r'
        self.assertEqual(unpack(frame), '"ACK"0001L0#080027E62A64[]_16:07:07,04-14-2015')
        self.assertEqual(pack(unpack(frame)), frame[:5] + b"002E" + frame[9:])

    def test_frame_timestamp_uses_utc_and_zone_is_not_partition(self):
        lima = timezone(timedelta(hours=-5))
        when = NOW.astimezone(lima)
        frame = event_frame("0001", 91, "3", when, partition="0001")
        body = unpack(frame)
        self.assertIn('"SIA-DCS"0091L0#0001[#0001|Nri0001/BA003]', body)
        self.assertTrue(body.endswith("_18:00:00,12-01-2026"))
        self.assertEqual(len(frame[9:-1]), int(frame[5:9], 16))

    def test_corrupt_crc_length_and_delimiters_rejected(self):
        frame = event_frame("9999", 1, "001", NOW)
        cases = [frame[:-1], b"X" + frame[1:], frame[:1] + b"0000" + frame[5:],
                 frame[:5] + b"0001" + frame[9:], frame[:5] + b"00G1" + frame[9:]]
        for invalid in cases:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                unpack(invalid)

    def test_injection_and_unassigned_sequence_rejected(self):
        for account, seq, zone in [("0001\r", 1, "001"), ("0001", 0, "001"),
                                   ("0001", 10000, "001"), ("0001", 1, "1][BA002"),
                                   ("0001", True, "001")]:
            with self.subTest(account=account, seq=seq, zone=zone), self.assertRaises(ValueError):
                event_frame(account, seq, zone, NOW)
        with self.assertRaises(ValueError):
            event_frame("0001", 1, "001", NOW.replace(tzinfo=None))


class NocPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "state.sqlite"
        self.folder = self.root / "logs"
        self.config = Config(account="9999", zones={"192.168.100.109": "003"})

    def event(self, message=None):
        return normalize(TOPIC, message or MESSAGE, "piloto-02")

    def test_only_confirmed_verdicts_become_candidates(self):
        for verdict in (None, "descartada", "sin_video", "pendiente"):
            message = copy.deepcopy(MESSAGE)
            message["datos"]["veredicto"] = verdict
            self.assertIsNone(self.event(message))
        self.assertIsNone(normalize("noc/v1/piloto-02/evento/rostro", MESSAGE, "piloto-02"))
        self.assertIsNone(normalize("noc/v1/otro/evento/veredicto", MESSAGE, "piloto-02"))

    def test_contract_node_and_identity_validation(self):
        for key, value in (("v", 2), ("v", True), ("nodo", "otro"),
                           ("instancia", ""), ("ocurrido_en", "2026-12-01T13:00:00")):
            message = copy.deepcopy(MESSAGE)
            message[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.event(message)

    def test_deduplication_survives_restart_and_different_mqtt_message_ids(self):
        store = PreviewStore(self.path, self.folder)
        first = store.accept(self.event(), self.config, NOW)
        self.assertEqual(first["estado"], "simulada")
        self.assertFalse(first["enviado_al_noc"])
        self.assertEqual(unpack(bytes.fromhex(first["trama_hex"])), first["trama_ascii"][9:-1])
        store.close()
        message = copy.deepcopy(MESSAGE)
        message["id"] = "publicacion-repetida"
        message["ocurrido_en"] = (NOW + timedelta(seconds=1)).isoformat()
        store = PreviewStore(self.path, self.folder)
        try:
            self.assertIsNone(store.accept(self.event(message), self.config, NOW))
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM propuestas").fetchone()[0], 1)
        finally:
            store.close()

    def test_new_database_instance_is_a_distinct_origin(self):
        message = copy.deepcopy(MESSAGE)
        message["instancia"] = "otra-instancia"
        self.assertNotEqual(self.event()["clave"], self.event(message)["clave"])

    def test_missing_mapping_is_explicit_and_can_be_completed_later(self):
        store = PreviewStore(self.path, self.folder)
        try:
            blocked = store.accept(self.event(), Config(), NOW)
            self.assertEqual(blocked["estado"], "pendiente_config")
            self.assertIsNone(blocked["trama_hex"])
            self.assertEqual(len(blocked["motivos"]), 2)
            self.assertIsNone(store.accept(self.event(), Config(), NOW))
            completed = store.accept(self.event(), self.config, NOW)
            self.assertEqual(completed["estado"], "simulada")
            self.assertEqual(completed["secuencia"], 1)
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM propuestas").fetchone()[0], 1)
        finally:
            store.close()

    def test_different_cameras_do_not_inherit_a_zone(self):
        message = copy.deepcopy(MESSAGE)
        message["datos"]["camara"] = "otra-camara"
        store = PreviewStore(self.path, self.folder)
        try:
            record = store.accept(self.event(message), self.config, NOW)
            self.assertEqual(record["estado"], "pendiente_config")
            self.assertIsNone(record["zona"])
            self.assertIsNone(record["trama_hex"])
        finally:
            store.close()

    def test_completing_mapping_keeps_original_observation_day(self):
        store = PreviewStore(self.path, self.folder)
        try:
            first = store.accept(self.event(), Config(), NOW)
            second = store.accept(self.event(), self.config, NOW + timedelta(days=1))
            self.assertEqual(second["registrado_en"], first["registrado_en"])
            self.assertNotEqual(second["actualizado_en"], first["actualizado_en"])
            self.assertFalse((self.folder / "2026-12-02.jsonl").exists())
            record = json.loads((self.folder / "2026-12-01.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(record["estado"], "simulada")
        finally:
            store.close()

    def test_sequence_wrap_and_daily_export_use_peru_date(self):
        store = PreviewStore(self.path, self.folder)
        try:
            store.db.execute("UPDATE control SET valor=9999")
            store.db.commit()
            near_midnight = datetime(2026, 12, 2, 4, 59, tzinfo=timezone.utc)
            record = store.accept(self.event(), self.config, near_midnight)
            self.assertEqual(record["secuencia"], 1)
            path = self.folder / "2026-12-01.jsonl"
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)
            path.unlink()
            self.assertEqual(store.export("2026-12-01"), path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["clave"], record["clave"])
            self.assertFalse((self.folder / "2026-12-02.jsonl").exists())
        finally:
            store.close()

    def test_bad_frame_config_rolls_back_record_and_sequence(self):
        store = PreviewStore(self.path, self.folder)
        try:
            invalid = Config(account="9999", zones={"192.168.100.109": "[bad]"})
            with self.assertRaises(ValueError):
                store.accept(self.event(), invalid, NOW)
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM propuestas").fetchone()[0], 0)
            self.assertEqual(store.db.execute("SELECT valor FROM control").fetchone()[0], 0)
        finally:
            store.close()

    def test_config_pending_account_with_test_zone_and_typos_rejected(self):
        config = Config.load(ROOT / "config/noc.example.toml")
        self.assertEqual(config.account, "")
        self.assertEqual(config.zones["192.168.100.109"], "010")
        self.assertEqual(config.partition, "0010")
        path = self.root / "config.toml"
        for text in ('[sia]\ncuneta="0001"', '[sia]\ncuenta=1',
                     '[camaras."a"]\nzona=3', '[sia]\ncuenta="0001\\r"',
                     '[mqtt]\npuerto=true', '[mqtt]\npuerto=70000', '[mqtt]\nca=42'):
            path.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(ValueError):
                Config.load(path)

    def make_source(self):
        path = self.root / "camera.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE alarma (id TEXT PRIMARY KEY, camara TEXT, actualizado TEXT,
                                     veredicto TEXT, enviado TEXT);
                CREATE TABLE sync_identidad (clave TEXT PRIMARY KEY, valor TEXT);
                INSERT INTO sync_identidad VALUES ('instancia', 'instancia-prueba');
            """)
            db.execute("INSERT INTO alarma VALUES (?,?,?,?,?)",
                       ("alarma-1", "192.168.100.109", NOW.isoformat(timespec="milliseconds"),
                        "confirmada", "marca-del-emisor"))
            db.execute("INSERT INTO alarma VALUES (?,?,?,?,?)",
                       ("alarma-2", "192.168.100.109", (NOW + timedelta(seconds=1)).isoformat(timespec="milliseconds"),
                        "descartada", None))
        return path

    def test_sqlite_source_does_not_change_schema_rows_or_emitter_ack(self):
        path = self.make_source()
        before = path.read_bytes()
        messages = sqlite_messages(path, "piloto-02", NOW - timedelta(seconds=1))
        self.assertEqual(len(messages), 2)
        self.assertEqual(self.event()["clave"], normalize(*messages[0], "piloto-02")["clave"])
        self.assertIsNone(normalize(*messages[1], "piloto-02"))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(sqlite_messages(path, "piloto-02", NOW + timedelta(seconds=2))), 0)
        self.assertEqual(len(sqlite_messages(path, "piloto-02", limit=1)), 1)

    def test_missing_source_is_not_created(self):
        missing = self.root / "missing.db"
        with self.assertRaises(sqlite3.OperationalError):
            sqlite_messages(missing, "piloto-02")
        self.assertFalse(missing.exists())

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "tools/noc.py"), *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=20)

    def test_cli_demo_filters_and_deduplicates_real_contract_examples(self):
        result = self.run_cli("demo", "--estado", str(self.path), "--carpeta", str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"nuevas": 1, "duplicadas": 1, "ignoradas": 3', result.stdout)
        with closing(sqlite3.connect(self.path)) as db:
            record = json.loads(db.execute("SELECT contenido FROM propuestas").fetchone()[0])
        self.assertEqual(record["cuenta"], "9999")
        self.assertFalse(record["enviado_al_noc"])

    def test_cli_prevents_source_as_own_state_database(self):
        source = self.make_source()
        before = source.read_bytes()
        result = self.run_cli("observar", "--una-vez", "--db", str(source), "--estado", str(source))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(source.read_bytes(), before)

    def test_cli_observe_once_uses_pending_config_and_preserves_source(self):
        source = self.make_source()
        before = source.read_bytes()
        result = self.run_cli("observar", "--una-vez", "--db", str(source),
                              "--estado", str(self.path), "--carpeta", str(self.folder),
                              "--config", str(ROOT / "config/noc.example.toml"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"estado": "pendiente_config"', result.stdout)
        self.assertEqual(source.read_bytes(), before)


class MqttObserverTests(unittest.TestCase):
    def run_subscriber(self, denied=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        config = Config(mqtt={"broker": "broker-laboratorio.invalid", "puerto": 8883})
        for key in ("ca", "certificado", "clave"):
            path = root / key
            path.write_text("archivo simulado; no es un certificado", encoding="utf-8")
            config.mqtt[key] = str(path)
        success = SimpleNamespace(is_failure=False)
        rejection = SimpleNamespace(is_failure=True)
        observed = {}

        class Client:
            def __init__(self, *args, **kwargs):
                observed["kwargs"] = kwargs
                observed["client"] = self

            def tls_set(self, **kwargs):
                observed["tls"] = kwargs

            def connect_async(self, *args, **kwargs):
                observed["destination"] = args

            def loop_start(self):
                self.on_connect(self, None, None, success, None)

            def subscribe(self, topic, qos):
                observed["topic"] = topic
                self.on_subscribe(self, None, 1, [rejection if denied else success], None)
                if not denied:
                    self.on_message(self, None, SimpleNamespace(topic=topic, retain=False,
                                    payload=json.dumps(MESSAGE).encode()))

            def disconnect(self):
                observed["disconnected"] = True

            def loop_stop(self):
                observed["stopped"] = True

        paho = ModuleType("paho")
        mqtt = ModuleType("paho.mqtt")
        client = ModuleType("paho.mqtt.client")
        enums = ModuleType("paho.mqtt.enums")
        client.Client, client.MQTTv5 = Client, 5
        enums.CallbackAPIVersion = SimpleNamespace(VERSION2=2)
        paho.mqtt, mqtt.client, mqtt.enums = mqtt, client, enums
        modules = {"paho": paho, "paho.mqtt": mqtt, "paho.mqtt.client": client,
                   "paho.mqtt.enums": enums}
        return config, observed, modules

    def test_observer_subscribes_without_reusing_node_client_id_or_publishing(self):
        config, observed, modules = self.run_subscriber()
        with patch.dict(sys.modules, modules):
            stream = mqtt_messages(config, threading.Event())
            topic, payload = next(stream)
            stream.close()
        self.assertEqual(topic, TOPIC)
        self.assertEqual(payload, MESSAGE)
        self.assertNotEqual(observed["kwargs"]["client_id"], config.node)
        self.assertTrue(observed["kwargs"]["client_id"].startswith("noc-observador-"))
        self.assertIn("ca_certs", observed["tls"])
        self.assertEqual(observed["kwargs"]["protocol"], 5)
        self.assertTrue(observed["disconnected"] and observed["stopped"])
        # El cliente simulado no ofrece publish: cualquier publicación haría fallar la prueba.

    def test_read_acl_rejection_is_an_explicit_error(self):
        config, observed, modules = self.run_subscriber(denied=True)
        with patch.dict(sys.modules, modules), self.assertRaisesRegex(ValueError, "permisos de lectura"):
            next(mqtt_messages(config, threading.Event()))
        self.assertTrue(observed["disconnected"] and observed["stopped"])


if __name__ == "__main__":
    unittest.main()
