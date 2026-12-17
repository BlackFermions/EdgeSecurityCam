import array
import hashlib
import json
import math
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
import time
import unittest
import wave

from src.sources.camera_beep import CameraBeeper, wave_audio
from tests.test_camera_beep import Handler, SDP

ROOT = Path(__file__).resolve().parents[1]
CLIP = ROOT/'assets/audio/persona_autorizada.wav'


def write_wav(path, channels=1, width=2, rate=8000, count=800, silent=False):
    with wave.open(str(path), 'wb') as target:
        target.setparams((channels, width, rate, 0, 'NONE', 'not compressed'))
        if width == 2:
            samples = array.array('h', (0 if silent else round(10000*math.sin(i/10)) for i in range(count*channels)))
            if sys.byteorder != 'little': samples.byteswap()
            target.writeframes(samples.tobytes())
        else:
            target.writeframes(b'\x80'*(count*channels*width))


class WaveTests(unittest.TestCase):
    def test_packaged_phrase_matches_metadata_and_is_small(self):
        metadata = json.loads(CLIP.with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual(metadata['texto'], 'Persona autorizada')
        self.assertEqual(metadata['sha256'], hashlib.sha256(CLIP.read_bytes()).hexdigest())
        with wave.open(str(CLIP), 'rb') as source:
            self.assertEqual((source.getnchannels(),source.getsampwidth(),source.getframerate()), (1,2,8000))
            self.assertAlmostEqual(source.getnframes()/8000, metadata['duracion_s'])
            self.assertLess(source.getnframes(), 32000)
            self.assertEqual(len(wave_audio(CLIP)), source.getnframes()+1600)
        self.assertLess(CLIP.stat().st_size, 64044)

    def test_voice_has_padding_and_amplitude_changes_signal_without_length_change(self):
        quiet, loud = wave_audio(CLIP,0.2), wave_audio(CLIP,0.7)
        self.assertEqual(len(quiet),len(loud))
        self.assertEqual(loud[:800], b'\xff'*800)
        self.assertEqual(loud[-800:], b'\xff'*800)
        self.assertNotEqual(quiet[800:-800],loud[800:-800])
        for amplitude in [0,1,float('nan'),float('inf')]:
            with self.assertRaises(ValueError): wave_audio(CLIP,amplitude)

    def test_invalid_formats_lengths_and_silence_fail_before_network(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'test.wav'
            for kwargs in [{'channels':2},{'width':1},{'rate':16000},{'count':32001},{'count':0},{'silent':True}]:
                write_wav(path,**kwargs)
                with self.assertRaises(ValueError): wave_audio(path)
            write_wav(path)
            path.write_bytes(path.read_bytes()[:-20])
            with self.assertRaises(ValueError): wave_audio(path)
            path.write_bytes(b'x'*(256*1024+1))
            with self.assertRaises(ValueError): wave_audio(path)

    def test_missing_file_and_pre_cancelled_playback_never_connect(self):
        from unittest.mock import patch
        with patch('src.sources.camera_beep.socket.create_connection') as connect:
            with self.assertRaises(OSError):
                CameraBeeper('cam','u','p').play_wav(CLIP.with_name('no-existe.wav'))
            stop=threading.Event(); stop.set()
            self.assertEqual(CameraBeeper('cam','u','p').play_wav(CLIP,stop),0)
            for data in [b'',b'x'*33601,'texto']:
                with self.assertRaises(ValueError): CameraBeeper('cam','u','p').play_audio(data)
            connect.assert_not_called()


class VoiceTransportTests(unittest.TestCase):
    def test_complete_voice_is_sent_once_as_paced_pcmu_and_session_closes(self):
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            server.packets=[]; server.methods=[]; server.requires=[]; server.auth_ok=[]; server.errors=[]; server.sdp=SDP
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            started=time.monotonic()
            try:
                count=CameraBeeper('127.0.0.1','u','p',port=server.server_address[1]).play_wav(CLIP,amplitude=0.7)
                elapsed=time.monotonic()-started
            finally:
                server.shutdown(); thread.join(2)
            data=wave_audio(CLIP,0.7)
            expected=data.ljust(math.ceil(len(data)/160)*160,b'\xff')
            self.assertEqual(count,math.ceil(len(data)/160))
            self.assertEqual(b''.join(packet[12:] for _,packet in server.packets),expected)
            self.assertEqual(server.methods,['DESCRIBE','DESCRIBE','SETUP','PLAY','TEARDOWN'])
            self.assertFalse(server.errors)
            self.assertTrue(all(server.auth_ok))
            self.assertGreaterEqual(elapsed,len(data)/8000-0.04)
            self.assertLess(elapsed,8)

    def test_cancelled_voice_stops_promptly_and_does_not_report_complete(self):
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            server.packets=[]; server.methods=[]; server.requires=[]; server.auth_ok=[]; server.errors=[]; server.sdp=SDP
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            stop=threading.Event()
            timer=threading.Timer(0.3,stop.set); timer.start()
            try:
                count=CameraBeeper('127.0.0.1','u','p',port=server.server_address[1]).play_wav(CLIP,stop)
            finally:
                timer.cancel(); server.shutdown(); thread.join(2)
            self.assertEqual(count,0)
            self.assertLess(len(server.packets),math.ceil(len(wave_audio(CLIP))/160))
            self.assertIn('TEARDOWN',server.methods)


if __name__=='__main__': unittest.main()
