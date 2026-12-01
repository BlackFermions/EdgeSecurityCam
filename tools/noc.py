#!/usr/bin/env python3
"""Observador y simulador NOC. No transmite tramas SIA al receptor externo."""

import argparse
from datetime import timedelta
import json
from pathlib import Path
import queue
import signal
import sqlite3
import sys
import threading
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.noc.preview import Config, PreviewStore, dated, normalize, sqlite_messages, utc_now


def json_messages(path):
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                yield item["topic"], item["payload"]
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"JSONL inválido en la línea {number}") from error


def mqtt_messages(config, stop):
    """Cliente de suscripción con identidad propia; nunca publica al broker."""
    try:
        import paho.mqtt.client as mqtt
        from paho.mqtt.enums import CallbackAPIVersion
    except ImportError as error:
        raise ValueError("Entrada MQTT opcional: instalar tools/requirements-noc-mqtt.txt") from error
    options = config.mqtt
    paths = {}
    for key in ("ca", "certificado", "clave"):
        value = options.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"Falta mqtt.{key}; SQLite y demo no necesitan certificados")
        path = Path(value).expanduser()
        paths[key] = path if path.is_absolute() else ROOT / path
        if not paths[key].is_file():
            raise ValueError(f"No existe el archivo mqtt.{key}")
    incoming = queue.Queue(maxsize=1000)
    ready = threading.Event()
    failure = []
    topic = f"noc/v1/{config.node}/evento/veredicto"
    client = mqtt.Client(CallbackAPIVersion.VERSION2,
                         client_id=f"noc-observador-{uuid.uuid4().hex[:16]}", protocol=mqtt.MQTTv5)
    client.tls_set(ca_certs=str(paths["ca"]), certfile=str(paths["certificado"]),
                   keyfile=str(paths["clave"]))

    def on_connect(client, userdata, flags, reason, properties):
        if reason.is_failure:
            failure.append(f"El broker rechazó la conexión: {reason}")
            ready.set()
        else:
            client.subscribe(topic, qos=1)

    def on_subscribe(client, userdata, mid, reasons, properties):
        if not reasons or any(reason.is_failure for reason in reasons):
            failure.append("El broker no concedió la suscripción; revisar permisos de lectura")
        ready.set()

    def on_message(client, userdata, message):
        if message.retain:
            return
        try:
            incoming.put_nowait((message.topic, message.payload))
        except queue.Full:
            failure.append("El observador no puede seguir el ritmo; se detiene la observación")

    def on_disconnect(client, userdata, flags, reason, properties):
        if not stop.is_set():
            failure.append(f"Se perdió la conexión MQTT: {reason}; volver a iniciar la observación")
            ready.set()

    client.on_connect, client.on_subscribe = on_connect, on_subscribe
    client.on_message, client.on_disconnect = on_message, on_disconnect
    client.connect_async(options.get("broker", "datosseguridad.stpingenieria.com.pe"),
                         int(options.get("puerto", 8883)), keepalive=20)
    client.loop_start()
    try:
        if not ready.wait(15):
            raise ValueError("No se confirmó la suscripción MQTT en 15 segundos")
        if failure:
            raise ValueError(failure[0])
        print(f"Suscripción de lectura activa: {topic}", flush=True)
        while not stop.is_set():
            if failure:
                raise ValueError(failure[0])
            try:
                current_topic, raw = incoming.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeError, ValueError):
                print("Mensaje MQTT rechazado: JSON inválido", file=sys.stderr)
                continue
            yield current_topic, data
    finally:
        client.on_disconnect = None
        client.disconnect()
        client.loop_stop()


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("demo", "Ejemplos sintéticos; simulación completamente local"),
        ("observar", "Observar SQLite de CamDetector en modo de solo lectura"),
        ("jsonl", "Simular mensajes MQTT guardados como topic/payload JSONL"),
        ("mqtt", "Suscribirse a veredictos MQTT, con permisos de lectura"),
        ("exportar", "Regenerar el registro diario desde la base propia del simulador"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--config", type=Path)
        command.add_argument("--estado", type=Path,
                             default=ROOT / "data" / ("noc_demo.sqlite" if name == "demo" else "noc_simulacion.sqlite"))
        command.add_argument("--carpeta", type=Path,
                             default=ROOT / "logs" / "noc" / ("demo" if name == "demo" else "observacion"))
        if name == "observar":
            command.add_argument("--db", type=Path, default=ROOT / "data/camdetector.db")
            command.add_argument("--una-vez", action="store_true", help="Revisa las últimas filas y termina")
            command.add_argument("--ultimas", type=int, default=10, help="Filas revisadas con --una-vez (defecto 10)")
            command.add_argument("--desde", type=dated, help="Fecha ISO con zona para una revisión explícita")
        if name == "jsonl":
            command.add_argument("archivo", type=Path)
        if name == "exportar":
            command.add_argument("--fecha", required=True, help="AAAA-MM-DD del día de observación en Perú")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    stop = threading.Event()
    store = None
    try:
        if args.command == "observar":
            if args.estado.resolve() == args.db.resolve():
                raise ValueError("La base del simulador debe ser distinta de la base de CamDetector")
            if not 1 <= args.ultimas <= 10000:
                raise ValueError("--ultimas debe estar entre 1 y 10000")
            # Comprobar la fuente antes de crear el registro propio.
            sqlite_messages(args.db, "comprobacion", limit=1)
        config_path = args.config or ROOT / "config/noc.toml"
        if not args.config and not config_path.exists():
            config_path = ROOT / "config/noc.example.toml"
        config = Config.load(config_path)
        if args.command == "demo":
            config = Config(account="9999", zones={"192.168.100.109": "001"})
        store = PreviewStore(args.estado, args.carpeta)
        if args.command == "exportar":
            print(f"Registro regenerado: {store.export(args.fecha)}")
            return 0
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stop.set())
        print("MODO SIMULACIÓN: se generan registros locales; ninguna trama se envía al NOC.", flush=True)
        counters = {"nuevas": 0, "duplicadas": 0, "ignoradas": 0, "rechazadas": 0}

        def consume(messages):
            for topic, payload in messages:
                if stop.is_set():
                    break
                try:
                    event = normalize(topic, payload, config.node)
                except (ValueError, TypeError) as error:
                    counters["rechazadas"] += 1
                    print(f"Mensaje rechazado: {error}", file=sys.stderr, flush=True)
                    continue
                if event is None:
                    counters["ignoradas"] += 1
                    continue
                record = store.accept(event, config)
                if record is None:
                    counters["duplicadas"] += 1
                    continue
                counters["nuevas"] += 1
                print(json.dumps(record, ensure_ascii=False), flush=True)

        if args.command in ("demo", "jsonl"):
            path = ROOT / "tests/fixtures/noc_eventos.jsonl" if args.command == "demo" else args.archivo
            consume(json_messages(path))
        elif args.command == "mqtt":
            consume(mqtt_messages(config, stop))
        elif args.una_vez:
            consume(sqlite_messages(args.db, config.node, args.desde, args.ultimas))
        else:
            since = args.desde or utc_now()
            floor = since
            print(f"Observando cambios desde {since.isoformat()}; Ctrl+C para terminar.", flush=True)
            while not stop.is_set():
                messages = sqlite_messages(args.db, config.node, since)
                consume(messages)
                if messages:
                    last = max(dated(payload["ocurrido_en"]) for _, payload in messages)
                    since = max(floor, last - timedelta(seconds=2))
                stop.wait(2)
        print("Resumen de observación: " + json.dumps(counters, ensure_ascii=False))
        print(f"Registros locales: {args.carpeta.resolve()}")
        return 1 if counters["rechazadas"] else 0
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"Error NOC: {error}", file=sys.stderr)
        return 1
    finally:
        stop.set()
        if store:
            store.close()


if __name__ == "__main__":
    raise SystemExit(main())
