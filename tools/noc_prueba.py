#!/usr/bin/env python3
"""Envía UNA señal SIA de prueba y comprueba ACK y presencia en la API del NOC."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.noc.sia import event_frame, null_frame
from src.noc.transport import exchange


def find_event(url, marker, sequence, seconds=5):
    deadline = time.monotonic() + seconds
    while True:
        with urllib.request.urlopen(url.rstrip("/") + "/api/events", timeout=3) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Respuesta API demasiado grande")
        events = json.loads(raw)
        if not isinstance(events, list):
            raise ValueError("La API de eventos no devolvió una lista")
        for event in events:
            if not isinstance(event, dict):
                continue
            text = event.get("raw_event", "")
            if isinstance(text, str) and marker in text and f'"SIA-DCS"{sequence:04d}' in text:
                return event
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="57.165.34.9")
    parser.add_argument("--puerto", type=int, default=5000)
    parser.add_argument("--transporte", choices=("tcp", "udp"), default="tcp")
    parser.add_argument("--cuenta", default="0001", help="Cuenta provisional del receptor de laboratorio")
    parser.add_argument("--zona", default="999", help="Zona provisional de pruebas")
    parser.add_argument("--particion", default="0999", help="Partición de prueba que la API muestra como zona 999")
    parser.add_argument("--receptor", default="0", help="R0 explícito evita el ACK defectuoso None de este receptor")
    parser.add_argument("--tipo", choices=("test", "null"), default="test")
    parser.add_argument("--texto", default="PRUEBA PILOTO-02")
    parser.add_argument("--api", default="http://57.165.34.9:8000", help="URL base; '-' omite consulta")
    parser.add_argument("--timeout", type=float, default=3)
    parser.add_argument("--intentos", type=int, default=1)
    parser.add_argument("--carpeta", type=Path, default=ROOT / "logs/noc/pruebas")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    sequence = 0 if args.tipo == "null" else secrets.randbelow(1000) + 9000
    # El marcador único permite distinguir nuestra señal entre las del equipo Hikvision.
    marker = f"{args.texto} {secrets.token_hex(4).upper()}"
    record = {"modo": "prueba_real", "nodo": "piloto-02", "enviado_en": now.isoformat(),
              "host": args.host, "puerto": args.puerto, "transporte": args.transporte,
              "cuenta": args.cuenta, "zona_solicitada": args.zona, "particion": args.particion,
              "receptor": args.receptor,
              "codigo": "NULL" if args.tipo == "null" else "RP", "secuencia": sequence,
              "marcador": marker, "confirmado_sia": False, "visible_en_api": False}
    result = 1
    try:
        frame = (null_frame(args.cuenta, now, receiver=args.receptor) if args.tipo == "null" else
                 event_frame(args.cuenta, sequence, args.zona, now, code="RP",
                             partition=args.particion, text=marker, receiver=args.receptor))
        record.update(trama_ascii=frame.decode(), trama_hex=frame.hex())
        print(f"PRUEBA REAL {args.transporte.upper()} -> {args.host}:{args.puerto}; "
              f"cuenta {args.cuenta}, zona {args.zona}, código {record['codigo']}", flush=True)
        record.update(exchange(frame, args.host, args.puerto, args.transporte, args.cuenta,
                               sequence, args.timeout, args.intentos))
        result = 0
        if args.tipo == "test" and args.api != "-":
            try:
                event = find_event(args.api, marker, sequence)
                record["visible_en_api"] = event is not None
                record["evento_api"] = event
                if event is None:
                    record["aviso"] = "ACK válido, pero no se encontró el evento en la API en 5 s"
                    result = 2
            except (OSError, ValueError) as error:
                record["aviso"] = f"ACK válido; no se pudo verificar la API: {error}"
                result = 2
    except (OSError, ValueError) as error:
        record["error"] = str(error)
    finally:
        args.carpeta.mkdir(parents=True, exist_ok=True)
        day = now.astimezone(ZoneInfo("America/Lima")).date().isoformat()
        with (args.carpeta / f"{day}.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps(record, ensure_ascii=False, indent=2), flush=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
