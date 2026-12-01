from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from src.noc.delivery import DeliveryConfig, DeliveryQueue, source_snapshot
from src.noc.sia import pack
from src.noc.transport import Rejected
from src.storage import NodeStore
from tools.noc_enviar import exclusive


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)


def stamp(seconds=0):
    return (NOW + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def good_sender(frame, host, port, protocol, account, sequence, timeout, attempts):
    return {"confirmado_sia": True,
            "ack_ascii": pack(f'"ACK"{sequence:04d}R0L0#{account}[]').decode()}


class NocDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "camera.db"
        self.camera = NodeStore(self.source)
        self.addCleanup(self.camera.close)
        self.config = DeliveryConfig("piloto-02", self.source, self.root / "delivery.sqlite", self.root / "logs")
        self.queue = DeliveryQueue(self.config)
        self.addCleanup(lambda: self.queue.close())

    def sql(self, statement, values=()):
        with closing(sqlite3.connect(self.source)) as db, db:
            return db.execute(statement, values).fetchall()

    def alarm(self, key="alarma-1", seconds=1, verdict="confirmada", camera="192.168.100.109"):
        self.sql("INSERT INTO alarma(id,camara,tipo,inicio,actualizado,veredicto,max_personas,enviado) "
                 "VALUES (?,?,?,?,?,?,?,?)", (key, camera, "motion", stamp(seconds), stamp(seconds), verdict, 1, "ack-mqtt"))

    def face(self, key="persona-1", alarm="alarma-1", seconds=2, status="pendiente", name=None, score=None):
        self.sql("INSERT INTO persona_track(id,codigo,camara,alarma_id,entrada,ultima_vista,actualizado,"
                 "estado_rostro,identidad,similitud_rostro,enviado) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (key, f"cam109-{key}", "192.168.100.109", alarm, stamp(seconds), stamp(seconds), stamp(seconds),
                  status, name, score, "ack-mqtt-persona"))

    def jobs(self):
        return self.queue.db.execute("SELECT * FROM entregas ORDER BY id").fetchall()

    def test_first_start_omits_confirmed_history_and_its_names(self):
        self.alarm(seconds=-100)
        self.face(seconds=-90, status="identificada", name="Persona histórica", score=0.9)
        self.assertTrue(self.queue.initialize(NOW))
        self.sql("UPDATE alarma SET actualizado=?", (stamp(5),))
        self.sql("UPDATE persona_track SET actualizado=?", (stamp(6),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=7)), 0)
        self.assertEqual(self.jobs(), [])

    def test_old_pending_alarm_confirmed_after_activation_is_sent(self):
        self.alarm(seconds=-10, verdict=None)
        self.queue.initialize(NOW)
        self.sql("UPDATE alarma SET actualizado=?,veredicto='confirmada'", (stamp(5),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=6)), 1)

    def test_new_confirmation_is_queued_once_and_other_camera_is_ignored(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.alarm("descartada", 2, "descartada")
        self.alarm("otra-camara", 3, camera="192.168.100.200")
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=4)), 1)
        self.sql("UPDATE alarma SET actualizado=? WHERE id='alarma-1'", (stamp(6),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=7)), 0)
        self.assertEqual(len(self.jobs()), 1)

    def test_late_identity_is_related_to_alarm_and_candidate_is_never_named(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face(name="Candidato sin confirmar", score=0.49)
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=3)), 1)
        parent = self.queue.deliver_one(NOW + timedelta(seconds=4), good_sender)
        self.assertNotIn("Candidato", parent["texto"])
        self.sql("UPDATE persona_track SET estado_rostro='identificada',identidad='Brayan',"
                 "similitud_rostro=0.63,actualizado=?", (stamp(10),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=11)), 1)
        update = self.queue.deliver_one(NOW + timedelta(seconds=12), good_sender)
        self.assertEqual(update["datos"]["identidad"], "Brayan")
        self.assertEqual(update["datos"]["alarma_id"], parent["datos"]["alarma_id"])
        self.assertEqual(update["datos"]["referencia"], parent["datos"]["referencia"])
        self.assertIn("R=I N=Brayan S=0.63", update["texto"])
        self.assertIn("/RP010", update["trama_ascii"])
        self.assertTrue(update["confirmado_sia"])

    def test_identity_available_before_alarm_update_is_not_lost(self):
        self.queue.initialize(NOW)
        self.face(seconds=1, status="identificada", name="Fanola", score=0.7)
        self.queue.ingest(NOW + timedelta(seconds=2))
        self.alarm(seconds=6)
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=7)), 2)
        self.assertEqual(json.loads(self.jobs()[1]["datos"])["identidad"], "Fanola")

    def test_pending_face_and_missing_alarm_link_do_not_generate_identity(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face()
        self.face("sin-enlace", alarm=None, status="identificada", name="Brayan", score=0.9)
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=3)), 1)

    def test_score_changes_do_not_spam_and_name_transitions_are_preserved(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face(status="identificada", name="Brayan", score=0.6)
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=3)), 2)
        self.sql("UPDATE persona_track SET similitud_rostro=0.65,actualizado=?", (stamp(4),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=5)), 0)
        self.sql("UPDATE persona_track SET identidad='Otro',actualizado=?", (stamp(6),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=7)), 1)
        self.sql("UPDATE persona_track SET identidad='Brayan',actualizado=?", (stamp(8),))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=9)), 1)
        self.assertEqual(len({row["clave"] for row in self.jobs()}), 4)

    def test_unknown_does_not_leak_candidate_name(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face(status="desconocida", name="Candidato", score=0.3)
        self.queue.ingest(NOW + timedelta(seconds=3))
        payload = json.loads(self.jobs()[1]["datos"])
        self.assertIsNone(payload["identidad"])
        self.assertIn("R=D", self.jobs()[1]["texto"])
        self.assertNotIn("Candidato", self.jobs()[1]["texto"])

    def test_parent_ack_required_and_network_retry_is_durable(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face(status="identificada", name="Brayan", score=0.7)
        self.queue.ingest(NOW + timedelta(seconds=3))
        def offline(*args):
            raise ConnectionError("sin conexión")
        first = self.queue.deliver_one(NOW + timedelta(seconds=4), offline)
        self.assertEqual(first["estado"], "pendiente")
        self.assertEqual(first["reintento_en_s"], 5)
        self.assertIsNone(self.queue.deliver_one(NOW + timedelta(seconds=5), good_sender))
        self.queue.close()
        self.queue = DeliveryQueue(self.config)
        second = self.queue.deliver_one(NOW + timedelta(seconds=10), good_sender)
        self.assertEqual(second["clave"], first["clave"])
        self.assertEqual(second["secuencia"], first["secuencia"])
        self.assertEqual(second["intento"], 2)
        self.assertNotEqual(second["trama_ascii"], first["trama_ascii"])  # timestamp UTC de entrega actualizado
        facial = self.queue.deliver_one(NOW + timedelta(seconds=11), good_sender)
        self.assertEqual(facial["tipo"], "identificacion_facial")
        self.assertEqual(self.queue.status(), {"confirmada_sia": 2})

    def test_restart_recovers_events_created_while_bridge_was_stopped(self):
        self.queue.initialize(NOW)
        self.queue.close()
        self.alarm(seconds=10)
        self.queue = DeliveryQueue(self.config)
        self.assertFalse(self.queue.initialize(NOW + timedelta(seconds=20)))
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=20)), 1)

    def test_rejection_stops_automatic_retries_until_explicit_reset(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.queue.ingest(NOW + timedelta(seconds=2))
        def rejected(*args):
            raise Rejected("DUH")
        record = self.queue.deliver_one(NOW + timedelta(seconds=3), rejected)
        self.assertEqual(record["estado"], "rechazada")
        self.assertIsNone(self.queue.deliver_one(NOW + timedelta(days=1), good_sender))
        self.assertEqual(self.queue.retry_rejected(), 1)
        self.assertTrue(self.queue.deliver_one(NOW + timedelta(days=1), good_sender)["confirmado_sia"])

    def test_reading_and_delivering_preserves_source_schema_and_mqtt_marks(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.face(status="identificada", name="Ingeniero Fanola", score=0.63)
        before = self.sql("SELECT name,sql FROM sqlite_master ORDER BY name")
        self.queue.ingest(NOW + timedelta(seconds=3))
        self.queue.deliver_one(NOW + timedelta(seconds=4), good_sender)
        self.queue.deliver_one(NOW + timedelta(seconds=5), good_sender)
        self.assertEqual(before, self.sql("SELECT name,sql FROM sqlite_master ORDER BY name"))
        self.assertEqual(self.sql("SELECT enviado FROM alarma"), [("ack-mqtt",)])
        self.assertEqual(self.sql("SELECT enviado FROM persona_track"), [("ack-mqtt-persona",)])

    def test_mismatched_destination_and_source_instance_are_detected(self):
        self.queue.initialize(NOW)
        with self.assertRaisesRegex(ValueError, "destino"):
            DeliveryQueue(replace(self.config, zone="011"))
        self.sql("CREATE TABLE sync_identidad(clave TEXT PRIMARY KEY,valor TEXT)")
        self.sql("INSERT INTO sync_identidad VALUES ('instancia','otra')")
        with self.assertRaisesRegex(ValueError, "instancia"):
            self.queue.ingest(NOW + timedelta(seconds=1))

    def test_quiet_poll_does_not_rewrite_cursors_or_duplicate_signals(self):
        self.queue.initialize(NOW)
        self.alarm()
        self.queue.ingest(NOW + timedelta(seconds=2))
        before = self.queue.db.total_changes
        self.assertEqual(self.queue.ingest(NOW + timedelta(seconds=3)), 0)
        self.assertEqual(self.queue.db.total_changes, before)

    def test_single_writer_lock(self):
        path = self.root / "test.lock"
        with exclusive(path):
            with self.assertRaisesRegex(ValueError, "otro emisor"):
                with exclusive(path):
                    self.fail("Se permitió otro emisor simultáneo")

    def test_names_are_ascii_bounded_on_wire_and_full_in_local_payload(self):
        self.queue.initialize(NOW)
        self.alarm()
        name = "Álvaro [Prueba]\n" * 8
        self.face(status="identificada", name=name, score=0.8)
        self.queue.ingest(NOW + timedelta(seconds=3))
        job = self.jobs()[1]
        self.assertEqual(json.loads(job["datos"])["identidad"], name)
        self.assertLessEqual(len(job["texto"]), 80)
        self.assertNotIn("[", job["texto"])
        self.assertNotIn("\n", job["texto"])
        job["texto"].encode("ascii")

    def test_config_rejects_source_as_state_and_unknown_fields(self):
        with self.assertRaises(ValueError):
            replace(self.config, state=self.source).validate()
        config = DeliveryConfig.load(ROOT / "config/noc_envio.example.toml", ROOT)
        self.assertEqual((config.zone, config.partition), ("010", "0010"))
        path = self.root / "bad.toml"
        path.write_text('[receptor]\ncodigo="BA"', encoding="utf-8")
        with self.assertRaises(ValueError):
            DeliveryConfig.load(path, ROOT)

    def test_readonly_source_missing_is_not_created(self):
        missing = self.root / "missing.db"
        with self.assertRaises(sqlite3.Error):
            source_snapshot(missing)
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
