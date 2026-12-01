#!/usr/bin/env python3
"""Envía alarmas nuevas y sus identidades por SIA, como RP/TEST en zona 010."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.noc.delivery import DeliveryConfig, DeliveryQueue, source_snapshot


@contextmanager
def exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise ValueError("Ya hay otro emisor NOC usando esta cola") from error
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ValueError("Ya hay otro emisor NOC usando esta cola") from error
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--comprobar", action="store_true", help="Valida configuración y fuente, sin enviar ni crear cola")
    mode.add_argument("--estado", action="store_true", help="Muestra el estado de la cola, sin enviar")
    mode.add_argument("--reintentar-rechazadas", action="store_true", help="Devuelve rechazos a pendientes, sin enviar aquí")
    mode.add_argument("--una-vez", action="store_true", help="Procesa un ciclo real y termina")
    args = parser.parse_args(argv)
    stop = threading.Event()
    try:
        config_path = args.config or ROOT / "config/noc_envio.toml"
        if not args.config and not config_path.exists():
            config_path = ROOT / "config/noc_envio.example.toml"
        config = DeliveryConfig.load(config_path, ROOT)
        if args.comprobar:
            instance, _, _ = source_snapshot(config.source)
            print(f"OK: {config.node} cámara {config.camera} instancia {instance}")
            print(f"Destino {config.host}:{config.port} {config.protocol}; cuenta {config.account}; "
                  f"zona {config.zone}; partición {config.partition}; RP/TEST")
            print("Comprobación terminada sin enviar señales ni crear una cola.")
            return 0
        if args.estado or args.reintentar_rechazadas:
            if not config.state.exists():
                print("La cola todavía no está creada")
                return 0
            store = DeliveryQueue(config)
            try:
                if args.reintentar_rechazadas:
                    print(f"Rechazos devueltos a pendientes: {store.retry_rejected()}")
                print(json.dumps(store.status(), ensure_ascii=False))
            finally:
                store.close()
            return 0
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stop.set())
        with exclusive(config.state.with_suffix(".lock")):
            store = DeliveryQueue(config)
            try:
                print(f"ENVÍO REAL RP/TEST: {config.node}, cámara {config.camera}, "
                      f"zona {config.zone} -> {config.host}:{config.port} {config.protocol}", flush=True)
                if store.initialize():
                    print("Inicio sin reenviar alarmas ya confirmadas del historial.", flush=True)
                while not stop.is_set():
                    count = store.ingest()
                    if count:
                        print(f"Encoladas {count} señal(es) de alarma/rostro", flush=True)
                    for _ in range(config.batch):
                        if stop.is_set():
                            break
                        record = store.deliver_one()
                        if record is None:
                            break
                        print(json.dumps(record, ensure_ascii=False), flush=True)
                    if args.una_vez:
                        break
                    stop.wait(config.interval)
                print("Cola NOC: " + json.dumps(store.status(), ensure_ascii=False), flush=True)
            finally:
                store.close()
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Error de envío NOC: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
