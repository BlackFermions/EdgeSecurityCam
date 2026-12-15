"""Motor de rostro: de la caja de una persona (substream) a una identidad.

Pasos de un intento, del más barato al más caro:

1. convertir la caja del substream a coordenadas del fotograma HD (con margen,
   porque la persona pudo moverse entre ambos fotogramas);
2. recortar la franja de la cabeza y buscar caras con YuNet (unos ms);
3. dos o más caras en la franja → caja unida: no se reconoce;
4. calidad de la mejor cara (tamaño, frontalidad, nitidez, brillo);
5. solo si pasa: SFace (~36 ms) y comparación con la galería.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import numpy as np

from src.faces.base import Face, FaceDetector, FaceRecognizer
from src.faces.gallery import Gallery, Match
from src.faces.quality import FaceQuality, clamp_box, expand_box, face_quality, head_band


@dataclass(frozen=True)
class FaceAttempt:
    result: str                  # coincide / bajo_umbral / ambiguo / sin_cara / calidad / union
    quality: FaceQuality | None
    faces_in_band: int
    match: Match | None
    problems: tuple[str, ...]
    crop: np.ndarray | None      # recorte de la cara (para calibrar)
    elapsed_ms: float
    search_expanded: bool = False

    @property
    def counts(self) -> bool:
        """¿Se llegó a comparar con la galería? (cuenta para votos e intentos)."""
        return self.match is not None


@dataclass(frozen=True)
class PreparedFace:
    """Candidato con recorte propio: nunca retiene el fotograma HD entero."""

    result: str
    quality: FaceQuality | None = None
    faces: int = 0
    problems: tuple[str, ...] = ()
    crop: np.ndarray | None = None
    face: Face | None = None
    elapsed_ms: float = 0.0
    expanded: bool = False

    @property
    def rank(self) -> tuple:
        q = self.quality
        quality = (q.frontal * min(q.sharpness / 100, 1)
                   * min(q.size_px / 96, 1)) if q else 0.0
        return (self.face is not None, q is not None, quality)


class FaceEngine:
    def __init__(self, detector: FaceDetector, recognizer: FaceRecognizer,
                 gallery: Gallery) -> None:
        self.detector = detector
        self.recognizer = recognizer
        self.gallery = gallery
        self._lock = threading.Lock()    # los modelos de OpenCV no son seguros entre hilos

    def prepare(self, hd_frame: np.ndarray, sub_box, sub_size: tuple[int, int],
                params: dict, crop_margin: float = 0.15) -> PreparedFace:
        started = time.perf_counter()
        height, width = hd_frame.shape[:2]
        sx, sy = width / sub_size[0], height / sub_size[1]
        x1, y1, x2, y2 = sub_box
        original = (x1 * sx, y1 * sy, x2 * sx, y2 * sy)
        person = expand_box(original, crop_margin)
        bx1, by1, bx2, by2 = clamp_box(head_band(person, params["franja_cabeza"],
                                                 params["franja_min_ancho"]), width, height)
        band = hd_frame[by1:by2, bx1:bx2]

        expanded = False

        def done(result, quality=None, faces=0, problems=(), crop=None, face=None):
            return PreparedFace(result, quality, faces, tuple(problems), crop, face,
                                (time.perf_counter() - started) * 1000, expanded)

        def detect(image):
            with self._lock:
                return [f for f in self.detector.detect(image)
                        if f.score >= params["yunet_puntuacion"]]

        if band.size == 0:
            return done("sin_cara")
        faces = detect(band)
        if not faces:
            # No abrir la búsqueda a toda la escena. Mantener el ancho y
            # ampliar solo la parte superior de la misma persona una vez.
            _, _, _, rescue_y2 = clamp_box(
                head_band(person, params.get("franja_rescate", 0.55),
                          params["franja_min_ancho"]), width, height)
            if rescue_y2 > by2:
                expanded = True
                by2 = rescue_y2
                band = hd_frame[by1:by2, bx1:bx2]
                faces = detect(band)
        if not faces:
            return done("sin_cara", crop=band.copy() if params.get("guardar_recortes", False) else None)
        if len(faces) >= 2:
            return done("union", faces=len(faces))
        # La cara se pasa a coordenadas del fotograma HD completo: la calidad,
        # el recorte y el alineamiento de SFace usan la imagen entera, no la
        # franja (que puede cortar la barbilla).
        face = faces[0].shifted(bx1, by1)
        # El margen ayuda a localizar, pero no debe adjudicar una cara cuyo
        # centro esté fuera de la caja original de la persona.
        if not (original[0] <= face.x + face.width / 2 <= original[2]
                and original[1] <= face.y + face.height / 2 <= original[3]):
            return done("sin_cara")
        if face.y + face.height >= by2 - 2 and by2 < height:
            # La cara toca el borde inferior de la franja (persona mirando
            # hacia abajo, 2026-10-13): se vuelve a buscar con la franja
            # ampliada para tener la cara completa.
            ey2 = min(height, int(person[3]), int(face.y + face.height * 2.2))
            larger = hd_frame[by1:ey2, bx1:bx2]
            again = detect(larger)
            expanded = True
            if len(again) >= 2:
                return done("union", faces=len(again))
            if again:
                cx, cy = face.x + face.width / 2, face.y + face.height / 2
                refined = again[0].shifted(bx1, by1)
                if (abs(refined.x + refined.width / 2 - cx) > face.width / 2
                        or abs(refined.y + refined.height / 2 - cy) > face.height / 2):
                    return done("sin_cara")
                face = refined
                if not (original[0] <= face.x + face.width / 2 <= original[2]
                        and original[1] <= face.y + face.height / 2 <= original[3]):
                    return done("sin_cara")
        quality = face_quality(hd_frame, face)
        # Recorte con margen (cabeza completa): revisable a ojo y reutilizable
        # en la galería. La calidad y la huella usan la cara, no el recorte.
        fx1, fy1, fx2, fy2 = clamp_box(expand_box(face.box, params["recortes_margen"]),
                                       width, height)
        crop = hd_frame[fy1:fy2, fx1:fx2].copy()
        problems = quality.problems(params["cara_min_px"], params["frontal_min"],
                                    params["nitidez_min"], params["brillo_min"])
        if face.y + face.height > height - 2 or face.y < 1:
            problems.append("cortada")
        if problems:
            return done("calidad", quality, 1, problems, crop)
        # Alinear sobre el recorte con margen permite soltar el HD y elegir
        # la mejor cara de la ráfaga antes de ejecutar SFace una sola vez.
        return done("lista", quality, 1, crop=crop, face=face.shifted(-fx1, -fy1))

    def recognize(self, prepared: PreparedFace, params: dict) -> FaceAttempt:
        started = time.perf_counter()
        def done(result, match=None, problems=prepared.problems):
            return FaceAttempt(result, prepared.quality, prepared.faces, match,
                               tuple(problems), prepared.crop,
                               prepared.elapsed_ms + (time.perf_counter() - started) * 1000,
                               prepared.expanded)
        if prepared.face is None:
            return done(prepared.result)
        with self._lock:
            vector = self.recognizer.embed(prepared.crop, prepared.face)
        if vector is None:
            return done("calidad", problems=("no alineable",))
        match = self.gallery.match(vector, params["umbral"], params["margen_segundo"])
        return done(match.reason, match)

    def analyze(self, hd_frame: np.ndarray, sub_box, sub_size: tuple[int, int],
                params: dict, crop_margin: float = 0.15) -> FaceAttempt:
        return self.recognize(self.prepare(hd_frame, sub_box, sub_size, params, crop_margin), params)
