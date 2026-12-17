from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock
from pathlib import Path

from src.node import CamDetectorNode
from src.outputs.beep import RecognitionBeeps
from src.settings import CameraSettings


class NotificationTests(unittest.TestCase):
    def test_voice_notification_replaces_beep_in_background(self):
        played=threading.Event()
        class Voice:
            def play_wav(self,path,stop,amplitude):
                self.args=(path,amplitude)
                played.set(); return 74
            def beep(self,*args): raise AssertionError('No debe emitir pitido en modo voz')
        voice=Voice()
        worker=RecognitionBeeps({'cam':voice},{'cam':{'modo':'voz','archivo':'aviso.wav',
                                  'voz_amplitud':0.7,'espera_s':30}})
        with self.assertLogs('alarmas',level='INFO') as logs:
            worker.start()
            self.assertTrue(worker.notify('cam','Diego'))
            self.assertTrue(played.wait(1))
            self.assertFalse(worker.notify('cam','Diego'))
            worker.close()
        self.assertEqual(voice.args,(Path('aviso.wav'),0.7))
        self.assertTrue(any('Persona autorizada' in line for line in logs.output))

    def test_node_resolves_packaged_voice_independently_of_working_directory(self):
        settings=CameraSettings('cam')
        settings.set('pitido','activo',True,'test')
        base=Path(__file__).resolve().parents[1]
        node=CamDetectorNode(['cam'],'u','p',None,settings={'cam':settings},base_dir=base)
        params=node._beeps._params['cam']
        self.assertEqual(params['modo'],'voz')
        self.assertEqual(Path(params['archivo']),base/'assets/audio/persona_autorizada.wav')
        self.assertTrue(Path(params['archivo']).is_file())
        node._beeps.close()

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
