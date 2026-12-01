"""Convierte veredictos confirmados a propuestas SIA, con deduplicación durable.

El registro propio es independiente de CamDetector y EmisorNodo. Los estados
son de simulación; nunca significan enviado al NOC ni recibido por el NOC.
"""

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import tomllib
from zoneinfo import ZoneInfo

from .sia import event_frame


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def dated(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Fecha ausente o inválida")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Fecha sin zona horaria")
    return result.astimezone(timezone.utc)


@dataclass
class Config:
    node: str = "piloto-02"
    account: str = ""
    partition: str = "0001"
    prefix: str = "0"
    code: str = "BA"
    zones: dict[str, str] = field(default_factory=dict)
    mqtt: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Config":
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        allowed = {"nodo": {"id"}, "sia": {"cuenta", "particion", "prefijo", "codigo"},
                   "camaras": None, "mqtt": {"broker", "puerto", "ca", "certificado", "clave"}}
        for section, values in data.items():
            if section not in allowed or not isinstance(values, dict):
                raise ValueError(f"Sección NOC desconocida o inválida: {section}")
            if allowed[section] is not None and set(values) - allowed[section]:
                raise ValueError(f"Claves NOC desconocidas en [{section}]")
        node = data.get("nodo", {}).get("id", "piloto-02")
        if not isinstance(node, str) or not node or any(c in node for c in "/+#"):
            raise ValueError("ID del nodo incorrecto")
        sia = data.get("sia", {})
        values = [sia.get(k, default) for k, default in
                  (("cuenta", ""), ("particion", "0001"), ("prefijo", "0"), ("codigo", "BA"))]
        if not all(isinstance(v, str) for v in values):
            raise ValueError("Cuenta, partición, prefijo y código deben ser cadenas TOML")
        zones = {}
        for camera, options in data.get("camaras", {}).items():
            if not isinstance(options, dict) or set(options) != {"zona"}:
                raise ValueError(f"Se esperaba solo zona para la cámara {camera}")
            if not isinstance(options["zona"], str):
                raise ValueError("La zona debe ser una cadena TOML")
            zones[camera] = options["zona"]
        config = cls(node, *values, zones, data.get("mqtt", {}))
        for key in ("broker", "ca", "certificado", "clave"):
            if key in config.mqtt and not isinstance(config.mqtt[key], str):
                raise ValueError(f"mqtt.{key} debe ser una cadena TOML")
        port = config.mqtt.get("puerto", 8883)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Puerto MQTT incorrecto")
        # Validar los campos incluso si falta aún la asignación de cuenta/zona.
        event_frame(config.account or "9999", 1, "001", utc_now(), config.code,
                    config.partition, config.prefix)
        for zone in zones.values():
            if zone:
                event_frame(config.account or "9999", 1, zone, utc_now(), config.code,
                            config.partition, config.prefix)
        return config


def normalize(topic: str, payload: dict, node: str) -> dict | None:
    """Acepta solo el contrato real v1 de EmisorNodo y veredictos confirmados."""
    expected = f"noc/v1/{node}/evento/veredicto"
    if topic != expected:
        return None
    if not isinstance(payload, dict) or type(payload.get("v")) is not int or payload["v"] != 1:
        raise ValueError("Contrato MQTT desconocido")
    if payload.get("nodo") != node or payload.get("tipo") != "veredicto":
        raise ValueError("El contenido no corresponde al canal de veredicto del nodo")
    data = payload.get("datos")
    if not isinstance(data, dict):
        raise ValueError("Faltan datos del veredicto")
    if data.get("veredicto") != "confirmada":
        return None
    instance, alarm, camera = payload.get("instancia"), data.get("alarma_id"), data.get("camara")
    if not all(isinstance(v, str) and v.strip() for v in (instance, alarm, camera)):
        raise ValueError("Falta instancia, ID de alarma o cámara")
    occurred = dated(payload.get("ocurrido_en")).isoformat(timespec="milliseconds")
    # El ID de publicación puede cambiar; la alarma de origen es la identidad estable.
    key = hashlib.sha256(json.dumps([node, instance, alarm]).encode()).hexdigest()
    return {"clave": key, "nodo": node, "instancia": instance,
            "alarma_id": alarm, "camara": camera, "ocurrido_en": occurred,
            "veredicto": "confirmada"}


class PreviewStore:
    def __init__(self, path: Path, folder: Path):
        path = path.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.db = sqlite3.connect(path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS propuestas (
                clave TEXT PRIMARY KEY, dia TEXT NOT NULL, contenido TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS control (clave TEXT PRIMARY KEY, valor INTEGER NOT NULL);
            INSERT OR IGNORE INTO control VALUES ('secuencia', 0);
        """)

    def close(self):
        self.db.close()

    def accept(self, event: dict, config: Config, now: datetime | None = None) -> dict | None:
        now = now or utc_now()
        missing = []
        zone = config.zones.get(event["camara"], "")
        if not config.account:
            missing.append("cuenta SIA pendiente de asignación")
        if not zone:
            missing.append("zona de la cámara pendiente de asignación")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            previous = self.db.execute("SELECT contenido,dia FROM propuestas WHERE clave=?",
                                       (event["clave"],)).fetchone()
            if previous:
                old = json.loads(previous[0])
                if old["estado"] == "simulada" or missing:
                    self.db.rollback()
                    return None
            registered = old["registrado_en"] if previous else now.isoformat(timespec="milliseconds")
            record = {**event, "registrado_en": registered,
                      "actualizado_en": now.isoformat(timespec="milliseconds"),
                      "modo": "simulacion", "enviado_al_noc": False,
                      "estado": "pendiente_config" if missing else "simulada",
                      "motivos": missing, "cuenta": config.account or None,
                      "zona": zone or None, "codigo_propuesto": config.code,
                      "secuencia": None, "trama_ascii": None, "trama_hex": None}
            if not missing:
                seq = self.db.execute("SELECT valor FROM control WHERE clave='secuencia'").fetchone()[0]
                seq = seq % 9999 + 1
                frame = event_frame(config.account, seq, zone, now, config.code,
                                    config.partition, config.prefix)
                record.update(secuencia=seq, trama_ascii=frame.decode("ascii"), trama_hex=frame.hex())
                self.db.execute("UPDATE control SET valor=? WHERE clave='secuencia'", (seq,))
            day = previous[1] if previous else now.astimezone(ZoneInfo("America/Lima")).date().isoformat()
            self.db.execute("INSERT OR REPLACE INTO propuestas VALUES (?,?,?)",
                            (event["clave"], day, json.dumps(record, ensure_ascii=False)))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self.export(day)
        return record

    def export(self, day: str) -> Path:
        """Vista JSONL regenerable desde el registro durable, por día de observación."""
        from datetime import date
        date.fromisoformat(day)
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / f"{day}.jsonl"
        descriptor, name = tempfile.mkstemp(prefix=".noc-", dir=self.folder, text=True)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                for row in self.db.execute("SELECT contenido FROM propuestas WHERE dia=? ORDER BY clave", (day,)):
                    stream.write(row[0] + "\n")
            os.replace(name, target)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return target


def sqlite_messages(path: Path, node: str, since: datetime | None = None,
                    limit: int | None = None) -> list[tuple[str, dict]]:
    """Lectura independiente; no importa modelos ni modifica la base de CamDetector."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_identidad'").fetchone()
        instance = None
        if exists:
            row = db.execute("SELECT valor FROM sync_identidad WHERE clave='instancia'").fetchone()
            instance = row[0] if row else None
        # UUIDs de alarma conservan identidad aun sin EmisorNodo instalado.
        instance = instance or "sin-emisor"
        query = "SELECT id,camara,actualizado,veredicto FROM alarma"
        args = []
        if since is not None:
            query += " WHERE actualizado >= ?"
            args.append(since.astimezone(timezone.utc).isoformat(timespec="milliseconds"))
        query += " ORDER BY actualizado DESC, id DESC"
        if limit is not None:
            query += " LIMIT ?"
            args.append(limit)
        rows = db.execute(query, args).fetchall()
        return [(f"noc/v1/{node}/evento/veredicto",
                 {"v": 1, "nodo": node, "instancia": instance, "tipo": "veredicto",
                  "ocurrido_en": row["actualizado"],
                  "datos": {"alarma_id": row["id"], "camara": row["camara"],
                            "veredicto": row["veredicto"]}}) for row in reversed(rows)]
