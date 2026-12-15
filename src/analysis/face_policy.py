"""Cuándo intentar reconocer a una persona y cómo decidir quién es.

Principio: reconocer UNA VEZ por trayectoria. El tracker ya sabe que la
persona del código ...-1 es la misma de hace 5 minutos; basta con ponerle
nombre una vez y volver a mirar solo ante duda.

Estados de cada persona seguida:

    pendiente ──(votos con el mismo nombre)──► identificada
        └────(intentos con cara válida sin coincidencia)──► desconocida

- Un intento "válido" es el que llegó a compararse con la galería. Los que
  no tienen cara, la tienen de mala calidad o encuentran dos caras en la
  franja (caja unida) no cuentan: solo esperan el siguiente turno.
- Identificada o desconocida, se vuelve a verificar cada
  ``reverificar_cada_s`` o de inmediato si la trayectoria se recuperó tras
  perderse (pudo cambiar de persona).
"""

from __future__ import annotations

from collections import Counter
import math
from dataclasses import dataclass, field

PENDING, IDENTIFIED, UNKNOWN = "pendiente", "identificada", "desconocida"


@dataclass
class FaceState:
    status: str = PENDING
    name: str | None = None
    score: float = 0.0
    votes: Counter = field(default_factory=Counter)
    best_scores: dict = field(default_factory=dict)
    valid_attempts: int = 0
    attempts: int = 0
    last_attempt: float = float("-inf")
    decided_at: float | None = None
    requested: bool = False
    recheck: bool = False            # forzar verificación (reaparición, cruce)
    misses_in_row: int = 0           # intentos seguidos sin cara utilizable
    max_valid_score: float = 0.0     # mejor similitud en intentos válidos (a quien sea)
    last_vote_at: float | None = None
    generation: int = 0            # resultados anteriores a una recuperación se descartan
    first_seen: float | None = None  # inicio monotónico de esta trayectoria; no se renueva al reaparecer
    recovery_fast_until: float = float("-inf")
    last_recovery_fast: float = float("-inf")


def invalidate_evidence(state: FaceState, now: float | None = None,
                        params: dict | None = None) -> bool:
    """Una trayectoria recuperada exige evidencias nuevas, no votos anteriores.

    Se conserva la identidad histórica hasta tener otra decisión; no se
    vuelve a emitir como recién confirmada por el mero hecho de reaparecer.
    """
    state.votes.clear()
    state.best_scores.clear()
    state.last_vote_at = None
    state.valid_attempts = 0
    state.max_valid_score = 0.0
    state.generation += 1
    state.requested = False
    state.recheck = True
    # La posición recuperada no demuestra identidad. Exigir evidencia nueva
    # y permitir varias capturas ágiles aun en una trayectoria antigua.
    # Las pérdidas repetidas no prolongan ni reinician continuamente la ventana.
    if now is not None and params is not None:
        window = params.get("arranque_rapido_s", 0.0)
        pause = max(window, params.get("recuperacion_pausa_s", 30.0))
        if window > 0 and now - state.last_recovery_fast >= pause:
            state.recovery_fast_until = now + window
            state.last_recovery_fast = now
            return True
    return False


def fast_acquisition(state: FaceState, now: float, params: dict) -> bool:
    if params.get("arranque_rapido_s", 0.0) <= 0:
        return False
    return (now < state.recovery_fast_until
            or (state.status == PENDING and state.first_seen is not None
                and 0 <= now - state.first_seen < params["arranque_rapido_s"]))


def current_wait(state: FaceState, params: dict, now: float | None = None) -> float:
    """Espera antes del siguiente intento: se duplica con cada intento sin cara
    utilizable (persona de espaldas o mirando abajo), hasta ``espera_max_s``."""
    # Evitar enteros exponenciales enormes en ejecuciones largas sin cara.
    exponent = min(state.misses_in_row, 30)
    wait = min(params["espera_entre_intentos_s"] * 2 ** exponent,
               params["espera_max_s"])
    # Una entrada breve no debe perderse por la espera de una persona de
    # espaldas. Acelerar la adquisición inicial o una recuperación admitida,
    # sin prolongar la ventana por intentos fallidos.
    if now is not None and fast_acquisition(state, now, params):
        wait = min(wait, params.get("espera_inicial_s", 0.25))
    return wait


def should_attempt(state: FaceState, now: float, person_height_px: float,
                   params: dict) -> bool:
    if state.requested or person_height_px < params["persona_min_alto_px"]:
        return False
    if state.recheck:
        # Reapareció tras perderse: un intento inmediato, sin la espera
        # acumulada. La marca se consume aquí; si no hay cara, la espera vuelve
        # a crecer (2026-10-13: la marca solo se borraba con un intento válido
        # y reiniciaba la espera en cada turno de una persona sin cara).
        if now - state.last_attempt < min(params["espera_entre_intentos_s"],
                                         current_wait(state, params, now)):
            return False
        state.recheck = False
        state.misses_in_row = 0
        return True
    if now - state.last_attempt < current_wait(state, params, now):
        return False
    if state.status == PENDING or fast_acquisition(state, now, params):
        return True
    return (state.decided_at is not None
            and now - state.decided_at >= params["reverificar_cada_s"])


def register_attempt(state: FaceState, attempt, now: float, params: dict
                     ) -> tuple[str, str | None, float] | None:
    """Aplica el resultado de un intento. Devuelve un evento si cambió algo:
    ("identificada", nombre, similitud) o ("desconocida", None, mejor similitud).
    """
    state.requested = False
    state.attempts += 1
    state.last_attempt = now
    if (state.last_vote_at is not None
            and now - state.last_vote_at > params.get("votos_ventana_s", 20.0)):
        state.votes.clear()
        state.best_scores.clear()
        state.last_vote_at = None
    if not attempt.counts:
        state.misses_in_row += 1
        return None
    state.misses_in_row = 0
    state.valid_attempts += 1
    match = attempt.match
    if not math.isfinite(match.score):
        return None
    state.max_valid_score = max(state.max_valid_score, match.score)
    if match.name is not None:
        if state.votes and match.name not in state.votes:
            state.votes.clear()
            state.best_scores.clear()
        state.votes[match.name] += 1
        if state.last_vote_at is None:
            state.last_vote_at = now   # inicio de la ventana, no se prolonga con cada voto
        state.best_scores[match.name] = max(state.best_scores.get(match.name, 0.0), match.score)
        # Una coincidencia muy segura identifica sola; si no, hacen falta votos.
        if (state.votes[match.name] >= params["votos"]
                or match.score >= params["umbral_seguro"]):
            changed = state.status != IDENTIFIED or state.name != match.name
            state.status, state.name = IDENTIFIED, match.name
            state.score = state.best_scores[match.name]
            state.decided_at = now
            state.votes.clear()
            state.best_scores.clear()
            state.last_vote_at = None
            state.recovery_fast_until = float("-inf")
            if changed:
                return (IDENTIFIED, match.name, state.score)
        return None
    # Una comparación válida sin coincidencia interrumpe la cadena de
    # votos. Sin cara/calidad no son votos negativos y solo generan espera.
    state.votes.clear()
    state.best_scores.clear()
    state.last_vote_at = None
    # Desconocida solo si NINGÚN intento alcanzó el umbral. Si alguno lo hizo
    # (un candidato), se sigue intentando hasta el doble antes de rendirse:
    # caras cortadas o inclinadas bajan la similitud de una persona conocida
    # (2026-10-13: Brayan 0,70 una vez y 0,26–0,34 con la cara cortada).
    candidate = state.max_valid_score >= params["umbral"]
    limit = params["intentos_max"] * (2 if candidate else 1)
    if state.status == PENDING and state.valid_attempts >= limit:
        state.status, state.decided_at = UNKNOWN, now
        state.recovery_fast_until = float("-inf")
        state.score = state.max_valid_score
        return (UNKNOWN, None, state.score)
    if state.status != PENDING:
        # Verificación sin coincidencia: se mantiene la decisión anterior y se
        # programa la siguiente verificación.
        state.decided_at = now
    return None
