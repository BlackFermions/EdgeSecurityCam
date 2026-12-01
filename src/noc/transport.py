"""Entrega SIA de prueba por TCP/UDP y validación estricta de sus acuses."""

import math
import re
import socket

from .sia import unpack


class Rejected(ValueError):
    """El receptor respondió NAK/DUH o el acuse no corresponde al mensaje."""


def validate_ack(frame: bytes, account: str, sequence: int) -> str:
    body = unpack(frame)
    match = re.fullmatch(
        r'"(ACK|NAK|DUH)"([0-9]{4})(?:R[0-9A-Fa-f]{1,6})?L[0-9A-Fa-f]{1,6}'
        r'(?:#([0-9A-Fa-f]{3,16})|A0)\[\](?:_[0-9:,\-]+)?', body)
    if not match:
        raise Rejected(f"Respuesta SIA no reconocida: {body!r}")
    kind, returned_sequence, returned_account = match.groups()
    if kind != "ACK":
        raise Rejected(f"El receptor respondió {kind}: {body}")
    if int(returned_sequence) != sequence or (returned_account or "").upper() != account.upper():
        raise Rejected("El ACK no coincide con la cuenta y secuencia enviadas")
    return body


def exchange(frame: bytes, host: str, port: int, protocol: str, account: str,
             sequence: int, timeout: float = 3, attempts: int = 1) -> dict:
    """Reintenta solo errores de red, conservando trama y secuencia. No inventa ACK."""
    body = unpack(frame)
    header = re.match(r'^"(?:SIA-DCS|NULL)"([0-9]{4})(?:R[0-9A-Fa-f]{1,6})?'
                      r'L[0-9A-Fa-f]{1,6}#([0-9A-Fa-f]{3,16})\[', body)
    if not header or int(header[1]) != sequence or header[2].upper() != account.upper():
        raise ValueError("La cuenta/secuencia no coincide con la trama de salida")
    if protocol not in ("tcp", "udp") or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Transporte o puerto incorrecto")
    if not math.isfinite(timeout) or not 0 < timeout <= 30 or not 1 <= attempts <= 3:
        raise ValueError("Timeout (0–30 s) o intentos (1–3) incorrectos")
    last = None
    for attempt in range(1, attempts + 1):
        try:
            if protocol == "tcp":
                with socket.create_connection((host, port), timeout=timeout) as connection:
                    connection.settimeout(timeout)
                    connection.sendall(frame)
                    response = bytearray()
                    while b"\r" not in response:
                        chunk = connection.recv(4096)
                        if not chunk:
                            raise ConnectionError("El receptor cerró TCP sin un ACK completo")
                        response.extend(chunk)
                        if len(response) > 4105:
                            raise Rejected("Respuesta SIA demasiado larga")
                    reply = bytes(response).split(b"\r", 1)[0] + b"\r"
            else:
                # connect() UDP filtra las respuestas por dirección/puerto de destino.
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
                    connection.settimeout(timeout)
                    connection.connect((host, port))
                    connection.send(frame)
                    reply = connection.recv(4106)
            ack = validate_ack(reply, account, sequence)
            return {"confirmado_sia": True, "intentos": attempt,
                    "ack_ascii": reply.decode("ascii"), "ack_cuerpo": ack}
        except OSError as error:
            last = error
    raise ConnectionError(f"Sin ACK SIA tras {attempts} intento(s): {last}") from last
