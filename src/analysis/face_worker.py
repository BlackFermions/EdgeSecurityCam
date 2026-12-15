"""Mejor cara por ráfaga corta, colas acotadas y un voto por trayectoria."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from src.faces.engine import FaceEngine

log = logging.getLogger("alarmas")


@dataclass(frozen=True)
class BoxObservation:
    box: tuple
    observed_at: float
    generation: int = 0


class FaceWorker(threading.Thread):
    def __init__(self, camera: str, engine: FaceEngine, grabber,
                 current_boxes: Callable[[set[str]], dict[str, BoxObservation]],
                 sub_size: Callable[[], tuple[int, int] | None], params: dict) -> None:
        super().__init__(name=f"rostro-{camera}", daemon=True)
        self.camera = camera
        self._engine = engine
        self._grabber = grabber
        self._current_boxes = current_boxes
        self._sub_size = sub_size
        self._params = params
        self._limit = params.get("pendientes_max", 16)
        self._pending: dict[str, int] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._halt = threading.Event()
        self.results: queue.Queue = queue.Queue(maxsize=self._limit)
        self._tokens = max(1.0, params["presupuesto_sface_s"])
        self._last_refill = time.monotonic()
        self.grabs = 0
        self.grab_failures = 0
        self.samples = 0
        self.expanded = 0
        self.stale_skips = 0
        self.max_box_age_ms = 0.0

    def request(self, track_id: str, generation: int = 0) -> bool:
        with self._lock:
            if track_id not in self._pending and len(self._pending) >= self._limit:
                return False
            self._pending[track_id] = generation
        self._wake.set()
        return True

    def _refill(self) -> None:
        now = time.monotonic()
        rate = self._params["presupuesto_sface_s"]
        self._tokens = min(max(1.0, rate), self._tokens + (now - self._last_refill) * rate)
        self._last_refill = now

    def _publish(self, item) -> None:
        while not self._halt.is_set():
            try:
                self.results.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def _process(self, pending: dict[str, int]) -> None:
        started = time.monotonic()
        selected = {}
        freshest = self._params.get("desfase_max_s", 1.0)
        delivered = 0
        samples = self._grabber.iter_frames(
            count=self._params.get("rafaga_fotogramas", 3),
            window_s=self._params.get("rafaga_ventana_s", 0.4), stop=self._halt)
        self.grabs += 1
        try:
            for sample in samples:
                delivered += 1
                self.samples += 1
                size = self._sub_size()
                observations = self._current_boxes(set(pending))
                for track_id, generation in pending.items():
                    if self._halt.is_set():
                        break
                    observation = observations.get(track_id)
                    if observation is None or observation.generation != generation or size is None:
                        continue
                    age = abs(sample.received_at - observation.observed_at)
                    self.max_box_age_ms = max(self.max_box_age_ms, age * 1000)
                    if age > freshest or time.monotonic() - sample.received_at > freshest:
                        self.stale_skips += 1
                        continue
                    candidate = self._engine.prepare(sample.frame, observation.box, size, self._params)
                    self.expanded += int(candidate.expanded)
                    previous = selected.get(track_id)
                    if previous is None or candidate.rank > previous[0].rank:
                        selected[track_id] = (candidate, sample.received_at)
                del sample
        finally:
            samples.close()
        if not delivered:
            self.grab_failures += 1
        hd_ms = (time.monotonic() - started) * 1000
        for track_id, generation in pending.items():
            if self._halt.is_set():
                break
            chosen = selected.pop(track_id, None)
            observation = self._current_boxes({track_id}).get(track_id)
            attempt = None
            if chosen is not None and observation is not None and observation.generation == generation:
                candidate, received_at = chosen
                self._refill()
                if time.monotonic() - received_at > freshest:
                    self.stale_skips += 1
                elif candidate.face is None or self._tokens >= 1:
                    attempt = self._engine.recognize(candidate, self._params)
                    if candidate.face is not None:
                        self._tokens -= 1  # también consume si falla el alineamiento
            self._publish((track_id, generation, attempt, hd_ms))

    def run(self) -> None:
        while not self._halt.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            with self._lock:
                pending, self._pending = self._pending, {}
            if not pending or self._halt.is_set():
                continue
            self._refill()
            if self._tokens < 1:
                dropped = []
                with self._lock:
                    for key, generation in pending.items():
                        if key not in self._pending and len(self._pending) < self._limit:
                            self._pending[key] = generation
                        elif key not in self._pending:
                            dropped.append((key, generation, None, 0.0))
                for item in dropped:
                    self._publish(item)
                self._halt.wait(min(1.0, (1 - self._tokens) / self._params["presupuesto_sface_s"]))
                self._wake.set()
                continue
            try:
                self._process(pending)
            except Exception as error:
                # No imprimir URLs/credenciales que pueda incluir la excepción.
                self.grab_failures += 1
                log.warning("[%s] fallo de ráfaga facial (%s); se reintentará",
                            self.camera, type(error).__name__)
                for key, generation in pending.items():
                    self._publish((key, generation, None, 0.0))

    def request_stop(self) -> None:
        self._halt.set()
        self._wake.set()
