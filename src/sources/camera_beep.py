"""Audio breve por ONVIF RTSP audio backchannel (G.711 PCMU).

Conexión independiente del vídeo, autenticación Digest y RTP sobre TCP.
Solo se anuncia éxito de envío; la audibilidad se verifica físicamente.
"""
from __future__ import annotations

import array
import hashlib
import math
import re
import secrets
import socket
import struct
import sys
import threading
import time
import wave
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import parse_http_list, parse_keqv_list

BACKCHANNEL = 'www.onvif.org/ver20/backchannel'


class CameraBeepError(RuntimeError):
    pass


def mulaw(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    value = min(abs(sample), 32635) + 132
    exponent = max(0, min(7, value.bit_length() - 8))
    mantissa = (value >> (exponent + 3)) & 15
    return (~(sign | (exponent << 4) | mantissa)) & 255


def beep_audio(duration: float = 0.2, amplitude: float = 0.35) -> bytes:
    if not math.isfinite(duration) or not 0.05 <= duration <= 0.6:
        raise ValueError('Duración de pitido fuera de rango (0.05–0.6 s)')
    if not math.isfinite(amplitude) or not 0.05 <= amplitude <= 0.8:
        raise ValueError('Amplitud de pitido fuera de rango (0.05–0.8)')
    count = round(duration * 8000)
    # 100 ms de silencio antes/después; rampa corta para evitar chasquidos.
    tone = bytes(mulaw(round(amplitude * 32767 * min(1, i / 80, (count - 1 - i) / 80)
                            * math.sin(2 * math.pi * 880 * i / 8000))) for i in range(count))
    return b'\xff' * 800 + tone + b'\xff' * 800


def wave_audio(path: Path, amplitude: float = 0.7) -> bytes:
    """WAV fijo PCM16 mono 8 kHz, máximo 4 s; sin decodificadores ni TTS."""
    if not math.isfinite(amplitude) or not 0.05 <= amplitude <= 0.8:
        raise ValueError('Amplitud de voz fuera de rango (0.05–0.8)')
    if path.stat().st_size > 256 * 1024:
        raise ValueError('Archivo de voz demasiado grande')
    with wave.open(str(path), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype()) != (1, 2, 8000, 'NONE'):
            raise ValueError('La voz requiere WAV PCM16 mono a 8000 Hz')
        count = source.getnframes()
        if not 1 <= count <= 32000:
            raise ValueError('La voz debe durar entre una muestra y 4 segundos')
        data = source.readframes(count)
    if len(data) != count * 2:
        raise ValueError('Archivo de voz incompleto')
    samples = array.array('h', data)
    if sys.byteorder != 'little': samples.byteswap()
    peak = max(abs(v) for v in samples)
    if not peak: raise ValueError('El archivo de voz solo contiene silencio')
    scale = amplitude * 32767 / peak
    return b'\xff' * 800 + bytes(mulaw(round(v * scale)) for v in samples) + b'\xff' * 800


class _Rtsp:
    def __init__(self, sock, username, password, timeout):
        self.sock, self.username, self.password = sock, username, password
        self.timeout = timeout
        self.buffer = bytearray()
        self.cseq = self.nc = 0
        self.challenge = None
        self.session = None
        self.deadline = time.monotonic() + 8.0

    def _fill(self, size, deadline):
        while len(self.buffer) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0: raise CameraBeepError('Timeout de respuesta RTSP')
            self.sock.settimeout(min(self.timeout, remaining))
            part = self.sock.recv(4096)
            if not part: raise CameraBeepError('La cámara cerró el canal de audio')
            self.buffer.extend(part)

    def _response(self):
        deadline = min(time.monotonic() + self.timeout, self.deadline)
        while True:
            self._fill(1, deadline)
            if self.buffer[0] != 36: break
            self._fill(4, deadline)
            size = struct.unpack('!H', self.buffer[2:4])[0] + 4
            self._fill(size, deadline)
            del self.buffer[:size]  # descartar RTCP recibido, sin guardar audio
        while b'\r\n\r\n' not in self.buffer:
            if len(self.buffer) > 16384: raise CameraBeepError('Cabecera RTSP demasiado grande')
            self._fill(len(self.buffer) + 1, deadline)
        offset = self.buffer.index(b'\r\n\r\n')
        lines = bytes(self.buffer[:offset]).decode('utf-8', 'replace').split('\r\n')
        del self.buffer[:offset + 4]
        if not re.match(r'^RTSP/1\.0 \d{3}(?: |$)', lines[0]):
            raise CameraBeepError('Respuesta RTSP inválida')
        status = int(lines[0].split()[1])
        headers = {k.lower(): v.strip() for k, v in
                   (line.split(':', 1) for line in lines[1:] if ':' in line)}
        size = int(headers.get('content-length', '0'))
        if not 0 <= size <= 65536: raise CameraBeepError('Cuerpo RTSP demasiado grande')
        self._fill(size, deadline)
        body = bytes(self.buffer[:size]); del self.buffer[:size]
        return status, headers, body

    def _auth(self, method, uri):
        c = self.challenge
        if c.get('algorithm', 'MD5').upper() != 'MD5':
            raise CameraBeepError('Algoritmo Digest no compatible')
        md5 = lambda text: hashlib.md5(text.encode('utf-8')).hexdigest()
        realm, nonce = c['realm'], c['nonce']
        first = md5(f'{self.username}:{realm}:{self.password}')
        second = md5(f'{method}:{uri}')
        self.nc += 1
        nc = f'{self.nc:08x}'; cnonce = secrets.token_hex(8)
        extra = ''
        if c.get('qop'):
            if 'auth' not in [q.strip() for q in c['qop'].split(',')]:
                raise CameraBeepError('QOP Digest no compatible')
            response = md5(f'{first}:{nonce}:{nc}:{cnonce}:auth:{second}')
            extra = f',qop=auth,nc={nc},cnonce="{cnonce}"'
        else: response = md5(f'{first}:{nonce}:{second}')
        quote = lambda text: text.replace('\\', '\\\\').replace('"', '\\"')
        value = (f'Digest username="{quote(self.username)}",realm="{quote(realm)}",'
                 f'nonce="{quote(nonce)}",uri="{quote(uri)}",response="{response}"') + extra
        if c.get('opaque'): value += ',opaque="' + quote(c['opaque']) + '"'
        return value

    def request(self, method, uri, extra=None):
        if any(c in uri for c in '\r\n'): raise CameraBeepError('URI de audio inválida')
        for _ in range(2):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0: raise CameraBeepError('Timeout de sesión de audio')
            self.cseq += 1
            headers = {'CSeq': str(self.cseq), 'User-Agent': 'CamDetector-beep', 'Require': BACKCHANNEL}
            if self.session: headers['Session'] = self.session
            if self.challenge: headers['Authorization'] = self._auth(method, uri)
            headers.update(extra or {})
            text = f'{method} {uri} RTSP/1.0\r\n' + ''.join(f'{k}: {v}\r\n' for k,v in headers.items()) + '\r\n'
            self.sock.settimeout(min(self.timeout, remaining))
            self.sock.sendall(text.encode('utf-8'))
            status, response, body = self._response()
            if response.get('cseq') != str(self.cseq): raise CameraBeepError('CSeq de audio no coincide')
            if status == 401:
                value = response.get('www-authenticate', '')
                if not value.lower().startswith('digest '): raise CameraBeepError('La cámara no ofrece Digest')
                self.challenge = parse_keqv_list(parse_http_list(value[7:]))
                if not {'realm','nonce'} <= self.challenge.keys(): raise CameraBeepError('Digest incompleto')
                continue
            if status != 200: raise CameraBeepError(f'La cámara rechazó {method} (RTSP {status})')
            if response.get('session'): self.session = response['session'].split(';',1)[0]
            return response, body
        raise CameraBeepError('La cámara rechazó las credenciales de audio')


def backchannel_track(sdp: str):
    for section in re.split(r'(?m)^m=', sdp)[1:]:
        lines = section.replace('\r', '').splitlines()
        if not lines[0].startswith('audio ') or 'a=sendonly' not in lines: continue
        payloads = lines[0].split()[3:]
        for line in lines:
            match = re.fullmatch(r'a=rtpmap:(\d+) PCMU/8000(?:/1)?', line, re.I)
            if match and match[1] in payloads:
                control = next((v[10:] for v in lines if v.startswith('a=control:')), None)
                if control: return control, int(match[1])
    raise CameraBeepError('La cámara no anuncia retorno PCMU a 8 kHz')


class CameraBeeper:
    def __init__(self, host, username, password, path='/stream1', port=554, timeout=2.0,
                 amplitude=0.35):
        self.host, self.port, self.path = host, port, path
        self._username, self._password = username, password
        self.timeout = timeout
        self.amplitude = amplitude

    def beep(self, duration=0.2, stop=None):
        return self.play_audio(beep_audio(duration, self.amplitude), stop)

    def play_wav(self, path: Path, stop=None, amplitude=0.7):
        return self.play_audio(wave_audio(path, amplitude), stop)

    def play_audio(self, audio: bytes, stop=None):
        """Envía PCMU a 8 kHz por una sesión propia y de duración acotada."""
        if not isinstance(audio, bytes) or not 1 <= len(audio) <= 33600:
            raise ValueError('Audio PCMU vacío o demasiado largo')
        stop = stop or threading.Event()
        if stop.is_set(): return 0
        uri = f'rtsp://{self.host}:{self.port}{self.path}'
        with socket.create_connection((self.host,self.port),timeout=self.timeout) as sock:
            rtsp = _Rtsp(sock,self._username,self._password,self.timeout)
            try:
                headers, body = rtsp.request('DESCRIBE',uri,{'Accept':'application/sdp'})
                control, payload_type = backchannel_track(body.decode('utf-8','replace'))
                base = headers.get('content-base',uri)
                parsed_base = urlsplit(base)
                if parsed_base.hostname != self.host or (parsed_base.port or 554) != self.port:
                    raise CameraBeepError('Dirección de retorno fuera de la cámara')
                if control.startswith('rtsp://'): track_uri=control
                elif control.startswith('/'): track_uri=f'rtsp://{self.host}:{self.port}'+control
                else: track_uri=base.rstrip('/')+'/'+control
                parsed = urlsplit(track_uri)
                if parsed.hostname != self.host or (parsed.port or 554) != self.port:
                    raise CameraBeepError('Pista de retorno fuera de la cámara')
                headers,_ = rtsp.request('SETUP',track_uri,{'Transport':'RTP/AVP/TCP;unicast;interleaved=0-1'})
                if not rtsp.session: raise CameraBeepError('La cámara no asignó sesión de audio')
                match=re.search(r'interleaved=(\d+)-(\d+)',headers.get('transport',''),re.I)
                if not match or not 0<=int(match[1])<=255:
                    raise CameraBeepError('La cámara no aceptó audio RTP sobre TCP')
                channel=int(match[1])
                rtsp.request('PLAY',uri)
                seq=secrets.randbits(16); timestamp=secrets.randbits(32); ssrc=secrets.randbits(32)
                started=time.monotonic(); packets=0
                for offset in range(0,len(audio),160):
                    if stop.wait(max(0,started+offset/8000-time.monotonic())): break
                    remaining = rtsp.deadline - time.monotonic()
                    if remaining <= 0: raise CameraBeepError('Timeout de envío de audio')
                    sock.settimeout(min(self.timeout, remaining))
                    payload=audio[offset:offset+160].ljust(160,b'\xff')
                    rtp=struct.pack('!BBHII',0x80,payload_type | (0x80 if offset==0 else 0),seq,timestamp,ssrc)+payload
                    sock.sendall(b'$'+bytes([channel])+struct.pack('!H',len(rtp))+rtp)
                    seq=(seq+1)&65535; timestamp=(timestamp+160)&0xffffffff; packets+=1
                # Permitir que se reproduzca el último paquete antes de cerrar.
                stop.wait(0.04)
                return packets if not stop.is_set() else 0
            finally:
                if rtsp.session:
                    try: rtsp.request('TEARDOWN',uri)
                    except (OSError,CameraBeepError,ValueError): pass
