"""Fotograma del vídeo principal (HD) en ráfaga.

La foto ONVIF de la W51-TY sale solo a 640x360 y su resolución no se puede
cambiar (firmware: res_cnt = 0). La cara se toma del vídeo principal
(2880x1616), abierto solo cuando alguien necesita reconocimiento: abrirlo y
obtener el primer fotograma cuesta ~1 s y ~0,35 s de CPU; tenerlo abierto
costaría ~90 % de un núcleo (medido el 2026-10-13).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from src.sources.video import open_rtsp


@dataclass(frozen=True)
class HdSample:
    frame: np.ndarray
    received_at: float            # reloj local; no timestamp de exposición
    elapsed_ms: float


class HdFrameGrabber:
    def __init__(self, url: str, max_reads: int = 30) -> None:
        self._url = url
        self._max_reads = max_reads

    def grab(self) -> tuple[np.ndarray | None, float]:
        """Abre el vídeo HD, toma el primer fotograma completo y lo cierra.

        Devuelve (fotograma o None, segundos que tardó).
        """
        started = time.monotonic()
        samples = self.iter_frames(count=1)
        try:
            sample = next(samples, None)
            return (sample.frame if sample else None), time.monotonic() - started
        finally:
            samples.close()

    def iter_frames(self, count: int = 3, window_s: float = 0.4, stop=None):
        """Una apertura y selección acotada, sin guardar una lista de HD.

        La ventana empieza al recibir el primer fotograma. Las lecturas
        bloqueantes dependen del timeout RTSP, no de esta ventana.
        Cerrar el generador libera la conexión, incluso con errores.
        """
        started = time.monotonic()
        capture = open_rtsp(self._url, open_timeout_ms=3000, read_timeout_ms=1500)
        first = None
        delivered = 0
        try:
            for _ in range(self._max_reads):
                if stop is not None and stop.is_set():
                    break
                if first is None and time.monotonic() - started >= 4.5:
                    break
                if first is not None and time.monotonic() - first >= window_s:
                    break
                ok, image = capture.read()
                if ok and image is not None:
                    received = time.monotonic()
                    if first is None:
                        first = received
                    yield HdSample(image, received, (received - started) * 1000)
                    del image
                    delivered += 1
                    if delivered >= max(1, min(count, 5)):
                        break
        finally:
            capture.release()
