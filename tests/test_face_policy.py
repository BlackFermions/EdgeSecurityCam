import unittest
from types import SimpleNamespace

from src.analysis.face_policy import (
    IDENTIFIED,
    PENDING,
    UNKNOWN,
    FaceState,
    invalidate_evidence,
    current_wait,
    register_attempt,
    should_attempt,
)
from src.faces.gallery import Match
from src.settings import CameraSettings


PARAMS = CameraSettings("cam").section("rostro")      # votos 2, intentos_max 5, espera 1,5 s


def attempt(name=None, score=0.55, valid=True):   # < umbral_seguro (0,60)
    if not valid:
        return SimpleNamespace(counts=False, match=None)
    reason = "coincide" if name else "bajo_umbral"
    return SimpleNamespace(counts=True, match=Match(name, score, name or "X", None, 0.0, reason))


class ShouldAttemptTests(unittest.TestCase):
    def test_pending_person_is_attempted(self):
        self.assertTrue(should_attempt(FaceState(), 10.0, 120, PARAMS))

    def test_waits_between_attempts(self):
        state = FaceState(last_attempt=9.0)
        self.assertFalse(should_attempt(state, 10.0, 120, PARAMS))
        self.assertTrue(should_attempt(state, 10.6, 120, PARAMS))

    def test_small_person_is_not_attempted(self):
        self.assertFalse(should_attempt(FaceState(), 10.0, 30, PARAMS))

    def test_one_request_at_a_time(self):
        self.assertFalse(should_attempt(FaceState(requested=True), 10.0, 120, PARAMS))

    def test_identified_only_rechecked_periodically_or_on_doubt(self):
        state = FaceState(status=IDENTIFIED, name="Brayan", decided_at=100.0, last_attempt=100.0)
        self.assertFalse(should_attempt(state, 130.0, 120, PARAMS))
        self.assertTrue(should_attempt(state, 160.0, 120, PARAMS))
        state.recheck = True                               # reapareció tras perderse
        self.assertTrue(should_attempt(state, 102.0, 120, PARAMS))


class BackoffTests(unittest.TestCase):
    """2026-10-13: personas de espaldas o mirando la laptop; sin espera
    creciente se abría el vídeo HD cada ~3 s sin parar."""

    def test_wait_doubles_without_face_up_to_max(self):
        state = FaceState()
        waits = []
        for t in range(8):
            register_attempt(state, attempt(valid=False), float(t), PARAMS)
            waits.append(current_wait(state, PARAMS))
        self.assertEqual(waits[:5], [3.0, 6.0, 12.0, 24.0, 30.0])
        self.assertEqual(waits[-1], 30.0)

    def test_valid_face_resets_wait(self):
        state = FaceState()
        for t in range(4):
            register_attempt(state, attempt(valid=False), float(t), PARAMS)
        register_attempt(state, attempt(None, 0.3), 10.0, PARAMS)
        self.assertEqual(current_wait(state, PARAMS), 1.5)


class InitialAcquisitionTests(unittest.TestCase):
    def test_observed_first_miss_retries_without_three_second_pause(self):
        # Prueba real: primer resultado sin cara a los 1,71 s, siguiente
        # resultado a los 6,376 s por pausa de 3 s + otra apertura HD.
        state = FaceState(first_seen=0)
        register_attempt(state, attempt(valid=False), 1.71, PARAMS)
        self.assertFalse(should_attempt(state, 1.95, 120, PARAMS))
        self.assertTrue(should_attempt(state, 1.97, 120, PARAMS))
        legacy = dict(PARAMS, arranque_rapido_s=0)
        self.assertFalse(should_attempt(state, 1.97, 120, legacy))
        self.assertTrue(should_attempt(state, 4.72, 120, legacy))

    def test_window_is_bounded_and_preserves_accumulated_backoff(self):
        state = FaceState(first_seen=0)
        for now in (1, 2, 3, 4):
            register_attempt(state, attempt(valid=False), now, PARAMS)
        self.assertEqual(current_wait(state, PARAMS, 7.9), 0.25)
        self.assertEqual(current_wait(state, PARAMS, 8), 24)
        self.assertFalse(should_attempt(state, 8, 120, PARAMS))

    def test_candidate_retries_quickly_without_counting_a_miss_as_vote(self):
        state = FaceState(first_seen=0)
        register_attempt(state, attempt('Diego', 0.55), 1, PARAMS)
        self.assertTrue(should_attempt(state, 1.26, 120, PARAMS))
        self.assertIsNone(register_attempt(state, attempt(valid=False), 2, PARAMS))
        event = register_attempt(state, attempt('Diego', 0.56), 3, PARAMS)
        self.assertEqual(event, (IDENTIFIED, 'Diego', 0.56))
        self.assertFalse(should_attempt(state, 3.3, 120, PARAMS))

    def test_recovery_does_not_renew_window_or_duplicate_inflight_work(self):
        state = FaceState(first_seen=0, last_attempt=9, requested=True)
        self.assertFalse(should_attempt(state, 9.5, 120, PARAMS))
        invalidate_evidence(state)
        self.assertEqual(state.first_seen, 0)
        self.assertFalse(should_attempt(state, 9.5, 120, PARAMS))
        self.assertTrue(should_attempt(state, 10.6, 120, PARAMS))

    def test_initial_window_still_requires_minimum_person_size(self):
        state = FaceState(first_seen=0)
        self.assertFalse(should_attempt(state, 1, 30, PARAMS))


class RecheckTests(unittest.TestCase):
    def test_old_pending_track_gets_fast_retries_after_recovery(self):
        state = FaceState(first_seen=0, last_attempt=90, misses_in_row=8)
        self.assertTrue(invalidate_evidence(state, 100, PARAMS))
        self.assertTrue(should_attempt(state, 100, 120, PARAMS))
        register_attempt(state, attempt(valid=False), 101.7, PARAMS)
        self.assertFalse(should_attempt(state, 101.9, 120, PARAMS))
        self.assertTrue(should_attempt(state, 102, 120, PARAMS))
        self.assertEqual(state.first_seen, 0)

    def test_repeated_recoveries_invalidate_votes_without_extending_window(self):
        state = FaceState(first_seen=0)
        self.assertTrue(invalidate_evidence(state, 100, PARAMS))
        register_attempt(state, attempt('Diego', 0.55), 101, PARAMS)
        self.assertFalse(invalidate_evidence(state, 103, PARAMS))
        self.assertEqual(state.recovery_fast_until, 108)
        self.assertEqual(state.last_recovery_fast, 100)
        self.assertEqual(state.generation, 2)
        self.assertFalse(state.votes)
        self.assertFalse(invalidate_evidence(state, 129.9, PARAMS))
        self.assertTrue(invalidate_evidence(state, 130, PARAMS))
        self.assertEqual(state.recovery_fast_until, 138)

    def test_unknown_track_can_recover_name_without_waiting_sixty_seconds(self):
        state = FaceState(status=UNKNOWN, first_seen=0, last_attempt=90, decided_at=90)
        invalidate_evidence(state, 100, PARAMS)
        self.assertTrue(should_attempt(state, 100, 120, PARAMS))
        register_attempt(state, attempt(None, 0.3), 101, PARAMS)
        self.assertTrue(should_attempt(state, 101.3, 120, PARAMS))
        self.assertEqual(register_attempt(state, attempt('Diego', 0.7), 103, PARAMS),
                         (IDENTIFIED, 'Diego', 0.7))
        self.assertFalse(should_attempt(state, 103.3, 120, PARAMS))

    def test_same_name_reconfirmation_closes_boost_without_new_event(self):
        state = FaceState(status=IDENTIFIED, name='Diego', first_seen=0,
                          last_attempt=90, decided_at=90)
        invalidate_evidence(state, 100, PARAMS)
        self.assertTrue(should_attempt(state, 100, 120, PARAMS))
        self.assertIsNone(register_attempt(state, attempt('Diego', 0.55), 101, PARAMS))
        self.assertTrue(should_attempt(state, 101.3, 120, PARAMS))
        self.assertIsNone(register_attempt(state, attempt('Diego', 0.56), 103, PARAMS))
        self.assertEqual(state.name, 'Diego')
        self.assertFalse(should_attempt(state, 105, 120, PARAMS))

    def test_new_name_needs_fresh_votes_after_recovery(self):
        state = FaceState(first_seen=0)
        register_attempt(state, attempt('Diego', 0.55), 90, PARAMS)
        invalidate_evidence(state, 100, PARAMS)
        self.assertIsNone(register_attempt(state, attempt('Brayan', 0.55), 101, PARAMS))
        self.assertEqual(register_attempt(state, attempt('Brayan', 0.56), 103, PARAMS),
                         (IDENTIFIED, 'Brayan', 0.56))

    def test_disabled_fast_mode_and_expired_windows_keep_normal_backoff(self):
        state = FaceState(first_seen=0)
        self.assertFalse(invalidate_evidence(state, 100, dict(PARAMS, arranque_rapido_s=0)))
        invalidate_evidence(state, 100, PARAMS)
        should_attempt(state, 100, 120, PARAMS)
        register_attempt(state, attempt(valid=False), 107, PARAMS)
        self.assertFalse(should_attempt(state, 108, 120, PARAMS))
        self.assertEqual(current_wait(state, PARAMS, 108), 3)

    def test_early_recovery_does_not_consume_recheck_before_minimum_wait(self):
        state = FaceState(status=IDENTIFIED, name='Diego', last_attempt=10, decided_at=10, recheck=True)
        self.assertFalse(should_attempt(state, 10.5, 120, PARAMS))
        self.assertTrue(state.recheck)
        self.assertTrue(should_attempt(state, 11.6, 120, PARAMS))

    def test_recheck_is_consumed_and_backoff_resumes(self):
        # 2026-10-13 12:21: Persona 2 reapareció y, sin cara, se intentó cada
        # ~4 s durante más de un minuto (36 ráfagas HD en 4 minutos).
        state = FaceState()
        for t in range(4):
            register_attempt(state, attempt(valid=False), float(t), PARAMS)
        state.recheck = True
        self.assertTrue(should_attempt(state, 10.0, 120, PARAMS))
        self.assertFalse(state.recheck)
        state.requested = True
        register_attempt(state, attempt(valid=False), 10.0, PARAMS)
        waits = []
        for t in (13.1, 19.2, 31.3):
            self.assertTrue(should_attempt(state, t, 120, PARAMS))
            register_attempt(state, attempt(valid=False), t, PARAMS)
            waits.append(current_wait(state, PARAMS))
        self.assertEqual(waits, [6.0, 12.0, 24.0])
        self.assertFalse(should_attempt(state, 40.0, 120, PARAMS))


class CandidateTests(unittest.TestCase):
    def test_log_2026_10_13_1739_is_not_unknown(self):
        # Brayan: 0,26 / 0,45 / 0,70 / 0,28 / 0,34 (las bajas con la cara cortada).
        state = FaceState()
        params = dict(PARAMS, umbral_seguro=0.99)        # sin la regla de coincidencia segura
        for t, (name, score) in enumerate([(None, 0.26), (None, 0.449), ("Brayan", 0.70),
                                           (None, 0.28), (None, 0.34)]):
            self.assertIsNone(register_attempt(state, attempt(name, score), float(t), params))
        self.assertEqual(state.status, PENDING)          # sigue siendo candidato

    def test_strong_single_match_identifies(self):
        state = FaceState()
        event = register_attempt(state, attempt("Brayan", 0.70), 1.0, PARAMS)
        self.assertEqual(event, (IDENTIFIED, "Brayan", 0.70))

    def test_candidate_gives_up_after_double_attempts(self):
        state = FaceState()
        params = dict(PARAMS, umbral_seguro=0.99)
        register_attempt(state, attempt("Brayan", 0.50), 0.0, params)
        events = [register_attempt(state, attempt(None, 0.3), float(t), params)
                  for t in range(1, 10)]
        self.assertEqual(events[-1][0], UNKNOWN)
        self.assertTrue(all(e is None for e in events[:-1]))


class RegisterAttemptTests(unittest.TestCase):
    def test_old_votes_expire(self):
        state = FaceState()
        register_attempt(state, attempt('Diego', 0.55), 1, PARAMS)
        self.assertIsNone(register_attempt(state, attempt('Diego', 0.55), 25, PARAMS))
        self.assertEqual(state.status, PENDING)

    def test_different_candidate_breaks_votes(self):
        state = FaceState()
        for i,name in enumerate(['Diego','Brayan','Diego']):
            self.assertIsNone(register_attempt(state, attempt(name, 0.55), i*2, PARAMS))
        self.assertEqual(state.status, PENDING)

    def test_failed_valid_match_breaks_votes(self):
        state = FaceState()
        register_attempt(state, attempt('Diego', 0.55), 1, PARAMS)
        register_attempt(state, attempt(None, 0.3), 3, PARAMS)
        self.assertIsNone(register_attempt(state, attempt('Diego', 0.55), 5, PARAMS))

    def test_recovery_invalidates_votes_and_inflight_generation(self):
        state = FaceState(requested=True)
        register_attempt(state, attempt('Diego', 0.55), 1, PARAMS)
        invalidate_evidence(state)
        self.assertEqual(state.generation, 1)
        self.assertFalse(state.requested)
        self.assertTrue(state.recheck)
        self.assertIsNone(register_attempt(state, attempt('Diego', 0.55), 3, PARAMS))

    def test_long_offline_backoff_is_bounded(self):
        self.assertEqual(current_wait(FaceState(misses_in_row=100000), PARAMS), 30)

    def test_two_votes_identify(self):
        state = FaceState()
        self.assertIsNone(register_attempt(state, attempt("Brayan", 0.55), 1.0, PARAMS))
        event = register_attempt(state, attempt("Brayan", 0.61), 3.0, PARAMS)
        self.assertEqual(event, (IDENTIFIED, "Brayan", 0.61))
        self.assertEqual(state.status, IDENTIFIED)

    def test_invalid_attempts_do_not_count(self):
        state = FaceState()
        for t in range(10):                                # sin cara, de perfil, unida...
            self.assertIsNone(register_attempt(state, attempt(valid=False), t, PARAMS))
        self.assertEqual((state.status, state.valid_attempts, state.attempts), (PENDING, 0, 10))

    def test_unknown_after_max_valid_attempts(self):
        state = FaceState()
        events = [register_attempt(state, attempt(None, 0.22 + i / 100), i, PARAMS)
                  for i in range(5)]
        self.assertEqual(events[:4], [None] * 4)
        self.assertEqual(events[4][0], UNKNOWN)
        self.assertAlmostEqual(events[4][2], 0.26)

    def test_one_lucky_match_does_not_identify(self):
        state = FaceState()
        register_attempt(state, attempt("Brayan"), 1.0, PARAMS)
        for t in range(2, 6):
            register_attempt(state, attempt(None, 0.3), t, PARAMS)
        self.assertEqual(state.status, PENDING)      # candidato: sigue intentando
        self.assertIsNone(state.name)
        for t in range(6, 11):
            register_attempt(state, attempt(None, 0.3), t, PARAMS)
        self.assertEqual(state.status, UNKNOWN)      # al doble de intentos se rinde
        self.assertIsNone(state.name)

    def test_identity_can_change_with_enough_votes(self):
        state = FaceState()
        register_attempt(state, attempt("Diego"), 1.0, PARAMS)
        register_attempt(state, attempt("Diego"), 2.0, PARAMS)
        register_attempt(state, attempt("Brayan"), 70.0, PARAMS)
        event = register_attempt(state, attempt("Brayan"), 72.0, PARAMS)
        self.assertEqual(event[:2], (IDENTIFIED, "Brayan"))

    def test_reconfirming_same_name_emits_nothing(self):
        state = FaceState()
        register_attempt(state, attempt("Diego"), 1.0, PARAMS)
        register_attempt(state, attempt("Diego"), 2.0, PARAMS)
        register_attempt(state, attempt("Diego"), 70.0, PARAMS)
        self.assertIsNone(register_attempt(state, attempt("Diego"), 72.0, PARAMS))
        self.assertEqual(state.decided_at, 72.0)


if __name__ == "__main__":
    unittest.main()
