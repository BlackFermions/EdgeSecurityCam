"""Vídeo RTSP de la cámara."""

from __future__ import annotations

import os
from urllib.parse import quote

import cv2


SUB_STREAM_PATH = "/stream2"
FFMPEG_OPTIONS = "rtsp_transport;tcp|stimeout;5000000|rw_timeout;5000000"


def rtsp_url(host: str, username: str, password: str, port: int = 554,
             path: str = SUB_STREAM_PATH) -> str:
    return (f"rtsp://{quote(username, safe='')}:{quote(password, safe='')}"
            f"@{host}:{port}{path}")




def open_rtsp(url: str, *, open_timeout_ms: int | None = None,
              read_timeout_ms: int | None = None) -> cv2.VideoCapture:
    """Abre un RTSP por TCP con tiempos de espera acotados."""
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", FFMPEG_OPTIONS)
    params = []
    if open_timeout_ms is not None:
        params += [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, open_timeout_ms]
    if read_timeout_ms is not None:
        params += [cv2.CAP_PROP_READ_TIMEOUT_MSEC, read_timeout_ms]
    if params:
        return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG)
