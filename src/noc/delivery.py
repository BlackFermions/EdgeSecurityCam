"""Cola durable de alarmas y cambios faciales, entregados como RP/TEST.

CamDetector se lee en una instantánea mode=ro. Toda escritura ocurre en una
base independiente. La primera ejecución omite alarmas ya confirmadas; luego
recupera los cambios desde los cursores persistidos aun después de reiniciar.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import tomllib
import unicodedata
from zoneinfo import ZoneInfo

from .preview import dated, utc_now
from .sia import event_frame
from .transport import Rejected, exchange


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ascii_text(value) -> str:
    value = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    return " ".join("".join(c if 32 <= ord(c) <= 126 and c not in "[]" else " " for c in value).split())


@dataclass
class DeliveryConfig:
    node: str
    source: Path
    state: Path
    folder: Path
    camera: str = "192.168.100.109"
    host: str = "57.165.34.9"
    port: int = 5000
    protocol: str = "tcp"
    account: str = "0001"
    zone: str = "010"
    partition: str = "0010"
    prefix: str = "0"
    receiver: str = "0"
    interval: float = 2
    timeout: float = 3
    retry: float = 5
    retry_max: float = 300
    batch: int = 3

    @classmethod
    def load(cls, path: Path, root: Path):
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        specs = {
            "nodo": {"id": "node", "base": "source", "camara": "camera"},
            "receptor": {"host": "host", "puerto": "port", "transporte": "protocol",
                         "cuenta": "account", "zona": "zone", "particion": "partition",
                         "prefijo": "prefix", "numero": "receiver"},
            "envio": {"intervalo_s": "interval", "timeout_s": "timeout",
                      "reintento_s": "retry", "reintento_max_s": "retry_max", "max_por_ciclo": "batch"},
            "registro": {"estado": "state", "carpeta": "folder"},
        }
        values = {"node": "piloto-02", "source": "data/camdetector.db",
                  "state": "data/noc_envio.sqlite", "folder": "logs/noc/envio"}
        for section, items in data.items():
            if section not in specs or not isinstance(items, dict) or set(items) - specs[section].keys():
                raise ValueError(f"Sección o claves desconocidas en noc_envio: {section}")
            values.update({specs[section][key]: value for key, value in items.items()})
        for key in ("source", "state", "folder"):
            if not isinstance(values[key], str) or not values[key]:
                raise ValueError(f"Ruta incorrecta: {key}")
            item = Path(values[key]).expanduser()
            values[key] = (root / item).resolve() if not item.is_absolute() else item.resolve()
        result = cls(**values)
        result.validate()
        return result

    def validate(self):
        if self.source.resolve() == self.state.resolve():
            raise ValueError("La cola NOC debe ser distinta de la base de CamDetector")
        if not isinstance(self.node, str) or not self.node or len(self.node) > 16 or ascii_text(self.node) != self.node:
            raise ValueError("ID de nodo: usar hasta 16 caracteres ASCII imprimibles")
        if not isinstance(self.host, str) or not self.host or self.protocol not in ("tcp", "udp"):
            raise ValueError("Host o transporte incorrecto")
        if not isinstance(self.camera, str) or not self.camera:
            raise ValueError("Falta la cámara de este perfil de zona")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Puerto NOC incorrecto")
        if type(self.batch) is not int or not 1 <= self.batch <= 20:
            raise ValueError("max_por_ciclo debe estar entre 1 y 20")
        for name, low, high in (("interval", 1, 60), ("timeout", 0.1, 10),
                                ("retry", 1, 3600), ("retry_max", 1, 86400)):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"Valor de envío incorrecto: {name}")
        if self.retry_max < self.retry:
            raise ValueError("El máximo de reintento no puede ser menor que el inicial")
        if not all(isinstance(v, str) for v in (self.account, self.zone, self.partition, self.prefix, self.receiver)):
            raise ValueError("Cuenta, zona, partición, prefijo y receptor deben ser cadenas TOML")
        if not self.receiver:
            raise ValueError("Este receptor necesita un número explícito, por ejemplo R0")
        event_frame(self.account, 1, self.zone, utc_now(), code="RP", partition=self.partition,
                    prefix=self.prefix, receiver=self.receiver)


def source_snapshot(path: Path, alarm_since: str | None = None, face_since: str | None = None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        # El contrato leído incluye el estado facial definitivo, nunca los candidatos.
        db.execute("SELECT id,camara,inicio,actualizado,veredicto,max_personas FROM alarma LIMIT 0")
        db.execute("SELECT id,codigo,alarma_id,camara,actualizado,estado_rostro,identidad,similitud_rostro "
                   "FROM persona_track LIMIT 0")
        has_sync = db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_identidad'").fetchone()
        identity = db.execute("SELECT valor FROM sync_identidad WHERE clave='instancia'").fetchone() if has_sync else None
        instance = identity[0] if identity else "sin-emisor"
        alarm_query = "SELECT id,camara,inicio,actualizado,veredicto,max_personas FROM alarma"
        face_base = ("SELECT id,codigo,alarma_id,camara,actualizado,estado_rostro,identidad,similitud_rostro "
                     "FROM persona_track")
        face_query = face_base
        alarm_args, face_args = [], []
        if alarm_since is not None:
            alarm_query += " WHERE actualizado >= ?"
            alarm_args.append(alarm_since)
        if face_since is not None:
            face_query += " WHERE actualizado >= ?"
            face_args.append(face_since)
        alarms = [dict(r) for r in db.execute(alarm_query + " ORDER BY actualizado,id", alarm_args)]
        faces = [dict(r) for r in db.execute(face_query + " ORDER BY actualizado,id", face_args)]
        # Una persona puede haberse reconocido antes de actualizar el veredicto de su alarma.
        # Recuperar todas las trayectorias ligadas a las alarmas de este lote, aunque sean antiguas.
        extra = {row["id"]: row for row in faces}
        for alarm in alarms:
            if alarm["veredicto"] == "confirmada":
                for row in db.execute(face_base + " WHERE alarma_id=?", (alarm["id"],)):
                    extra[row["id"]] = dict(row)
        return instance, alarms, list(extra.values())


class DeliveryQueue:
    def __init__(self, config: DeliveryConfig):
        config.validate()
        self.config = config
        config.state.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(config.state, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alarmas (
                clave TEXT PRIMARY KEY, origen TEXT NOT NULL, camara TEXT NOT NULL,
                tag TEXT NOT NULL UNIQUE, elegible INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS caras (
                clave TEXT PRIMARY KEY, firma TEXT NOT NULL, revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS entregas (
                id INTEGER PRIMARY KEY, clave TEXT NOT NULL UNIQUE, padre TEXT,
                tipo TEXT NOT NULL, datos TEXT NOT NULL, texto TEXT NOT NULL,
                secuencia INTEGER NOT NULL, estado TEXT NOT NULL DEFAULT 'pendiente',
                intentos INTEGER NOT NULL DEFAULT 0, proximo REAL NOT NULL DEFAULT 0,
                creado TEXT NOT NULL, confirmado TEXT, error TEXT, trama TEXT, ack TEXT);
            CREATE INDEX IF NOT EXISTS ix_noc_pendientes ON entregas(estado,proximo,id);
            INSERT OR IGNORE INTO meta VALUES ('secuencia','5000');
        """)
        self.binding = fingerprint([config.node, str(config.source.resolve()), config.host, config.port,
                                    config.protocol, config.account, config.zone, config.partition, config.camera,
                                    config.prefix, config.receiver])
        previous = self.get("destino")
        if previous is not None and previous != self.binding:
            self.db.close()
            raise ValueError("Cambió el origen o destino de la cola NOC; usar otra ruta de estado para ese perfil")

    def close(self):
        self.db.close()

    def get(self, key):
        row = self.db.execute("SELECT valor FROM meta WHERE clave=?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))

    def alarm_key(self, instance, alarm_id):
        return fingerprint([self.config.node, instance, alarm_id])

    def add_alarm(self, instance, alarm, eligible):
        key = self.alarm_key(instance, alarm["id"])
        found = self.db.execute("SELECT * FROM alarmas WHERE clave=?", (key,)).fetchone()
        if found:
            return dict(found), False
        # Los tags se comprueban para evitar colisiones, aunque solo son referencias en el texto.
        length = 12
        while self.db.execute("SELECT 1 FROM alarmas WHERE tag=?", (key[:length],)).fetchone():
            length += 4
        self.db.execute("INSERT INTO alarmas VALUES (?,?,?,?,?)",
                        (key, alarm["id"], alarm["camara"], key[:length], int(eligible)))
        return {"clave": key, "origen": alarm["id"], "camara": alarm["camara"],
                "tag": key[:length], "elegible": int(eligible)}, True

    def enqueue(self, key, parent, kind, payload, text, now):
        seq = int(self.get("secuencia")) % 9999 + 1
        self.put("secuencia", seq)
        self.db.execute("INSERT INTO entregas(clave,padre,tipo,datos,texto,secuencia,creado) "
                        "VALUES (?,?,?,?,?,?,?)", (key, parent, kind, json.dumps(payload, ensure_ascii=False),
                                                  text, seq, now.isoformat(timespec="milliseconds")))

    def initialize(self, now=None):
        if self.get("inicio") is not None:
            return False
        now = now or utc_now()
        instance, alarms, _ = source_snapshot(self.config.source)
        with self.db:
            self.put("destino", self.binding)
            self.put("instancia", instance)
            self.put("inicio", now.isoformat(timespec="milliseconds"))
            self.put("cursor_alarma", now.isoformat(timespec="milliseconds"))
            self.put("cursor_rostro", now.isoformat(timespec="milliseconds"))
            # No enviar las cientos de alarmas históricas ni sus identidades al activar.
            for alarm in alarms:
                if alarm["veredicto"] == "confirmada":
                    self.add_alarm(instance, alarm, False)
        return True

    def ingest(self, now=None):
        now = now or utc_now()
        self.initialize(now)
        start = dated(self.get("inicio"))
        alarm_since = max(start, dated(self.get("cursor_alarma")) - timedelta(seconds=2))
        face_since = max(start, dated(self.get("cursor_rostro")) - timedelta(seconds=2))
        instance, alarms, faces = source_snapshot(self.config.source,
            alarm_since.isoformat(timespec="milliseconds"), face_since.isoformat(timespec="milliseconds"))
        if instance != self.get("instancia"):
            raise ValueError("Cambió la instancia de CamDetector; requiere una cola NOC nueva")
        before = self.db.execute("SELECT COUNT(*) FROM entregas").fetchone()[0]
        with self.db:
            for alarm in alarms:
                if alarm["veredicto"] != "confirmada" or alarm["camara"] != self.config.camera:
                    continue
                item, fresh = self.add_alarm(instance, alarm, True)
                if not fresh:
                    continue
                linked = [row for row in faces if row["alarma_id"] == alarm["id"]]
                statuses = {row["estado_rostro"] or "sin_dato" for row in linked}
                status = next(iter(statuses)) if len(statuses) == 1 else "multiples" if statuses else "pendiente"
                payload = {"nodo": self.config.node, "instancia": instance, "alarma_id": alarm["id"],
                           "camara": alarm["camara"], "ocurrido_en": alarm["actualizado"],
                           "veredicto": "confirmada", "max_personas": alarm["max_personas"],
                           "estado_rostro": status, "referencia": item["tag"]}
                text = f"{self.config.node} A={item['tag']} PERSONA R={status}"
                self.enqueue(item["clave"], None, "persona_confirmada", payload, ascii_text(text)[:80], now)
            for face in faces:
                if not face["alarma_id"] or face["camara"] != self.config.camera:
                    continue
                key = self.alarm_key(instance, face["alarma_id"])
                alarm = self.db.execute("SELECT * FROM alarmas WHERE clave=? AND elegible=1", (key,)).fetchone()
                if alarm is None or face["camara"] != alarm["camara"]:
                    continue
                state = face["estado_rostro"] or "sin_dato"
                name = face["identidad"] if state == "identificada" else None
                # Un candidato o estado pendiente nunca se transforma en nombre confirmado.
                if state not in ("identificada", "desconocida") or (state == "identificada" and not name):
                    continue
                face_key = fingerprint([instance, face["id"], key])
                signature = fingerprint([state, name])
                previous = self.db.execute("SELECT firma,revision FROM caras WHERE clave=?", (face_key,)).fetchone()
                if previous and previous[0] == signature:
                    continue
                revision = previous[1] + 1 if previous else 1
                self.db.execute("INSERT OR REPLACE INTO caras VALUES (?,?,?)", (face_key, signature, revision))
                score = face["similitud_rostro"]
                score = score if isinstance(score, (int, float)) and math.isfinite(score) else None
                payload = {"nodo": self.config.node, "instancia": instance, "alarma_id": face["alarma_id"],
                           "camara": face["camara"], "persona_id": face["id"], "codigo": face["codigo"],
                           "ocurrido_en": face["actualizado"], "estado_rostro": state,
                           "identidad": name, "similitud": score, "referencia": alarm["tag"]}
                text = f"{self.config.node} A={alarm['tag']} P={face_key[:8]} R={'I' if name else 'D'}"
                suffix = f" S={score:.2f}" if score is not None else ""
                if name:
                    budget = max(0, 80 - len(text) - len(suffix) - 3)
                    text += " N=" + ascii_text(name)[:budget]
                text = ascii_text(text + suffix)[:80]
                self.enqueue(fingerprint([face_key, revision]), key, "identificacion_facial", payload, text, now)
            if alarms:
                cursor = max(r["actualizado"] for r in alarms)
                if cursor > self.get("cursor_alarma"):
                    self.put("cursor_alarma", cursor)
            if faces:
                cursor = max(r["actualizado"] for r in faces)
                if cursor > self.get("cursor_rostro"):
                    self.put("cursor_rostro", cursor)
        return self.db.execute("SELECT COUNT(*) FROM entregas").fetchone()[0] - before

    def status(self):
        return {row[0]: row[1] for row in self.db.execute("SELECT estado,COUNT(*) FROM entregas GROUP BY estado")}

    def retry_rejected(self):
        with self.db:
            result = self.db.execute("UPDATE entregas SET estado='pendiente',proximo=0 WHERE estado='rechazada'")
        return result.rowcount

    def deliver_one(self, now=None, sender=exchange):
        now = now or utc_now()
        job = self.db.execute("""
            SELECT e.* FROM entregas e WHERE e.estado='pendiente' AND e.proximo<=?
            AND (e.padre IS NULL OR EXISTS (
                SELECT 1 FROM entregas p WHERE p.clave=e.padre AND p.estado='confirmada_sia'))
            ORDER BY e.id LIMIT 1
        """, (now.timestamp(),)).fetchone()
        if job is None:
            return None
        payload = json.loads(job["datos"])
        frame = event_frame(self.config.account, job["secuencia"], self.config.zone, now,
                            code="RP", partition=self.config.partition, prefix=self.config.prefix,
                            receiver=self.config.receiver, text=job["texto"])
        attempts = job["intentos"] + 1
        record = {"momento": now.isoformat(timespec="milliseconds"), "tipo": job["tipo"],
                  "clave": job["clave"], "datos": payload, "texto": job["texto"],
                  "cuenta": self.config.account, "zona": self.config.zone, "codigo_sia": "RP",
                  "secuencia": job["secuencia"], "intento": attempts,
                  "trama_ascii": frame.decode("ascii"), "confirmado_sia": False}
        ack, error, status, next_time = None, None, "confirmada_sia", 0
        try:
            result = sender(frame, self.config.host, self.config.port, self.config.protocol,
                            self.config.account, job["secuencia"], self.config.timeout, 1)
            if result.get("confirmado_sia") is not True:
                raise Rejected("El transporte no confirmó un ACK SIA válido")
            ack = result["ack_ascii"]
            record.update(confirmado_sia=True, ack_ascii=ack)
        except (Rejected, ValueError) as failure:
            error, status = str(failure), "rechazada"
        except OSError as failure:
            error, status = str(failure), "pendiente"
            delay = min(self.config.retry_max, self.config.retry * 2 ** min(attempts - 1, 16))
            next_time = now.timestamp() + delay
            record["reintento_en_s"] = delay
        record.update(estado=status, error=error)
        with self.db:
            self.db.execute("UPDATE entregas SET estado=?,intentos=?,proximo=?,confirmado=?,error=?,trama=?,ack=? "
                            "WHERE id=?", (status, attempts, next_time,
                            now.isoformat(timespec="milliseconds") if status == "confirmada_sia" else None,
                            error, frame.decode("ascii"), ack, job["id"]))
        self.config.folder.mkdir(parents=True, exist_ok=True)
        day = now.astimezone(ZoneInfo("America/Lima")).date().isoformat()
        with (self.config.folder / f"{day}.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record
