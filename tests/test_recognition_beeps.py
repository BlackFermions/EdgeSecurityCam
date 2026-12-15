from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock

from src.node import CamDetectorNode
from src.outputs.beep import RecognitionBeeps


class NotificationTests(unittest.TestCase):
    def worker(self,beeper=None):
        self.now=0.0
        return RecognitionBeeps({'cam':beeper or Mock()},
                                {'cam':{'duracion_s':0.2,'espera_s':30}},lambda:self.now)

    def test_cooldown_is_by_identity_not_track(self):
        worker=self.worker()
        self.assertTrue(worker.notify('cam','Diego'))
        self.now=10
        self.assertFalse(worker.notify('cam','Diego'))
        self.assertTrue(worker.notify('cam','Brayan'))
        self.now=31
        self.assertTrue(worker.notify('cam','Diego'))
        self.assertFalse(worker.notify('otra','Diego'))
        self.assertFalse(worker.notify('cam',None))

    def test_queue_and_shutdown_are_bounded(self):
        worker=self.worker()
        for name in ['a','b','c','d']: self.assertTrue(worker.notify('cam',name))
        self.assertFalse(worker.notify('cam','e'))
        worker.close()
        self.assertFalse(worker.notify('cam','f'))

    def test_slow_audio_does_not_block_notification(self):
        entered=threading.Event()
        class Slow:
            def beep(self,duration,stop):
                entered.set(); stop.wait(2); return 0
        worker=self.worker(Slow()); worker.start()
        try:
            self.assertTrue(worker.notify('cam','Diego'))
            self.assertTrue(entered.wait(1))
            self.assertTrue(worker.notify('cam','Brayan'))
        finally: worker.close()
        self.assertFalse(worker.is_alive())

    def test_failed_speaker_does_not_kill_worker(self):
        done=threading.Event()
        class Broken:
            def beep(self,*args): done.set(); raise OSError('unavailable')
        worker=self.worker(Broken())
        with self.assertLogs('alarmas',level='WARNING'):
            worker.start(); worker.notify('cam','Diego'); self.assertTrue(done.wait(1)); worker.close()

    def test_node_only_notifies_confirmed_identity(self):
        node=CamDetectorNode(['cam'],'u','p',None)
        node._beeps=Mock()
        track=SimpleNamespace(camera='cam',identity='Diego',code='track1',face_score=0.7,face_attempts=2,label='Persona 1')
        node._on_track('identified',track,None)
        node._beeps.notify.assert_called_once_with('cam','Diego')
        node._on_track('unknown',track,None)
        node._on_face_attempt(track,SimpleNamespace(match=None,problems=(),faces_in_band=0,
                                                    result='sin_cara',elapsed_ms=1,crop=None),1000)
        self.assertEqual(node._beeps.notify.call_count,1)
        node._closing=True
        node._on_track('identified',track,None)
        self.assertEqual(node._beeps.notify.call_count,1)


if __name__=='__main__': unittest.main()
