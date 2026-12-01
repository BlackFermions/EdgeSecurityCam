"""Tramas SIA-DCS sin cifrar para laboratorio. No abre conexiones de red.

Implementación propia de CRC-16/ARC (polinomio reflejado 0xA001, inicio 0).
LF + CRC ASCII + longitud ASCII + cuerpo ASCII + CR, según DC-09.
La interoperabilidad con el receptor del NOC requiere una prueba posterior.
"""

from datetime import datetime, timezone
import re


def crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def pack(body: str) -> bytes:
    raw = body.encode("ascii")
    if not raw or len(raw) > 0xFFF or any(c < 32 or c > 126 for c in raw):
        raise ValueError("Cuerpo SIA vacío, demasiado largo o con caracteres de control")
    return b"\n" + f"{crc16(raw):04X}{len(raw):04X}".encode() + raw + b"\r"


def unpack(frame: bytes) -> str:
    if len(frame) < 11 or frame[:1] != b"\n" or frame[-1:] != b"\r":
        raise ValueError("Delimitadores SIA incorrectos")
    if not re.fullmatch(rb"[0-9a-fA-F]{4}0[0-9a-fA-F]{3}", frame[1:9]):
        raise ValueError("Cabecera CRC/longitud incorrecta")
    body = frame[9:-1]
    if len(body) != int(frame[5:9], 16):
        raise ValueError("Longitud SIA incorrecta")
    if crc16(body) != int(frame[1:5], 16):
        raise ValueError("CRC SIA incorrecto")
    if any(c < 32 or c > 126 for c in body):
        raise ValueError("Cuerpo SIA no imprimible")
    return body.decode("ascii")


def event_frame(account: str, sequence: int, zone: str, when: datetime,
                code: str = "BA", partition: str = "0001", prefix: str = "0",
                text: str = "", receiver: str = "") -> bytes:
    if not re.fullmatch(r"[0-9A-Fa-f]{3,16}", account):
        raise ValueError("La cuenta SIA requiere 3 a 16 caracteres hexadecimales")
    if type(sequence) is not int or not 1 <= sequence <= 9999:
        raise ValueError("La secuencia de evento debe estar entre 1 y 9999")
    if not re.fullmatch(r"[0-9]{1,3}", zone):
        raise ValueError("La zona requiere 1 a 3 dígitos")
    if not re.fullmatch(r"[0-9]{1,4}", partition):
        raise ValueError("La partición requiere 1 a 4 dígitos")
    if not re.fullmatch(r"[0-9A-Fa-f]{1,6}", prefix):
        raise ValueError("Prefijo SIA incorrecto")
    if receiver and not re.fullmatch(r"[0-9A-Fa-f]{1,6}", receiver):
        raise ValueError("Número de receptor SIA incorrecto")
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise ValueError("Código SIA incorrecto")
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("La fecha debe tener zona horaria")
    if len(text) > 80 or any(ord(c) < 32 or ord(c) > 126 or c in "[]" for c in text):
        raise ValueError("El texto SIA admite hasta 80 caracteres ASCII imprimibles sin corchetes")
    stamp = when.astimezone(timezone.utc).strftime("_%H:%M:%S,%m-%d-%Y")
    account = account.upper()
    destination = "R" + receiver.upper() if receiver else ""
    body = (f'"SIA-DCS"{sequence:04d}{destination}L{prefix.upper()}#{account}'
            f'[#{account}|Nri{partition}/{code}{zone.zfill(3)}]'
            f'{"[S" + text + "]" if text else ""}{stamp}')
    return pack(body)


def null_frame(account: str, when: datetime, prefix: str = "0", receiver: str = "") -> bytes:
    event_frame(account, 1, "001", when, prefix=prefix, receiver=receiver)
    stamp = when.astimezone(timezone.utc).strftime("_%H:%M:%S,%m-%d-%Y")
    destination = "R" + receiver.upper() if receiver else ""
    return pack(f'"NULL"0000{destination}L{prefix.upper()}#{account.upper()}[]{stamp}')
