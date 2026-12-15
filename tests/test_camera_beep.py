import hashlib
import math
import re
import socketserver
import struct
import threading
import unittest

from src.sources.camera_beep import BACKCHANNEL,CameraBeeper,CameraBeepError,backchannel_track,beep_audio,mulaw

SDP='v=0\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:track=2\r\na=recvonly\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:audioback\r\na=sendonly\r\n'


class CodecTests(unittest.TestCase):
    def test_increased_amplitude_survives_mulaw_without_clipping_or_length_change(self):
        def decode(value):
            value = (~value) & 255
            magnitude = (((value & 15) << 3) + 132) << ((value >> 4) & 7)
            return (132 - magnitude) if value & 128 else (magnitude - 132)
        quiet = beep_audio(0.2, 0.12)
        louder = beep_audio(0.2, 0.35)
        self.assertEqual(len(quiet), len(louder))
        low = [decode(v) for v in quiet[880:-880]]
        high = [decode(v) for v in louder[880:-880]]
        ratio = math.sqrt(sum(v*v for v in high) / sum(v*v for v in low))
        self.assertGreater(ratio, 2.8)
        self.assertLess(ratio, 3.05)
        self.assertLess(max(abs(v) for v in high), 12000)
        self.assertEqual(louder[:800], quiet[:800])
        self.assertEqual(louder[-800:], quiet[-800:])
        self.assertEqual(beep_audio(), louder)

    def test_invalid_amplitude_is_rejected(self):
        for value in [0, 1, float('nan'), float('inf')]:
            with self.assertRaises(ValueError): beep_audio(0.2, value)

    def test_g711_known_samples(self):
        self.assertEqual([mulaw(v) for v in [0,1000,-1000,32767,-32768]],[255,206,78,128,0])

    def test_tone_is_short_with_silence_and_ramps(self):
        audio=beep_audio(0.2)
        self.assertEqual(len(audio),3200)
        self.assertEqual(audio[:800],b'\xff'*800)
        self.assertEqual(audio[-800:],b'\xff'*800)
        self.assertGreater(len(set(audio[800:-800])),8)
        for value in [0,1,float('nan')]:
            with self.assertRaises(ValueError): beep_audio(value)

    def test_only_selects_advertised_backchannel(self):
        self.assertEqual(backchannel_track(SDP),('audioback',0))
        with self.assertRaises(CameraBeepError): backchannel_track(SDP.replace('a=sendonly','a=recvonly'))
        with self.assertRaises(CameraBeepError): backchannel_track(SDP.replace('PCMU/8000','AAC/16000'))


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(4)
        try:
            while True:
                first=self.rfile.read(1)
                if not first: break
                if first==b'$':
                    channel=self.rfile.read(1)[0]
                    length=struct.unpack('!H',self.rfile.read(2))[0]
                    self.server.packets.append((channel,self.rfile.read(length)))
                    continue
                line=(first+self.rfile.readline()).decode().strip()
                method,uri,_=line.split(' ')
                headers={}
                while True:
                    line=self.rfile.readline().decode().strip()
                    if not line: break
                    key,value=line.split(':',1); headers[key.lower()]=value.strip()
                self.server.methods.append(method)
                self.server.requires.append(headers.get('require'))
                body=b''; extra=''; status='200 OK'
                auth=headers.get('authorization')
                if not auth:
                    status='401 Unauthorized'; extra='WWW-Authenticate: Digest realm="HTMS",nonce="test-nonce"\r\n'
                else:
                    values=dict(re.findall(r'(\w+)="([^"]*)"',auth))
                    md5=lambda text:hashlib.md5(text.encode()).hexdigest()
                    expected=md5(md5('u:HTMS:p')+':test-nonce:'+md5(method+':'+uri))
                    self.server.auth_ok.append(values.get('response')==expected)
                    if method=='DESCRIBE':
                        body=self.server.sdp.encode()
                        extra=f'Content-Base: rtsp://127.0.0.1:{self.server.server_address[1]}/stream1/\r\n'
                    if method=='SETUP': extra='Session: test-session;timeout=60\r\nTransport: RTP/AVP/TCP;unicast;interleaved=6-7\r\n'
                response=f'RTSP/1.0 {status}\r\nCSeq: {headers["cseq"]}\r\n{extra}Content-Length: {len(body)}\r\n\r\n'.encode()+body
                self.wfile.write(response)
                if method=='TEARDOWN': break
        except Exception as error: self.server.errors.append(type(error).__name__)


class ProtocolTests(unittest.TestCase):
    def test_digest_setup_play_rtp_and_teardown(self):
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
            server.packets=[]; server.methods=[]; server.requires=[]; server.auth_ok=[]; server.errors=[]; server.sdp=SDP
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            try:
                packets=CameraBeeper('127.0.0.1','u','p',port=server.server_address[1],amplitude=0.4).beep()
            finally: server.shutdown(); thread.join(2)
            self.assertEqual(packets,20)
            self.assertEqual(len(server.packets),20)
            self.assertEqual(b''.join(packet[12:] for _,packet in server.packets),beep_audio(0.2,0.4))
            self.assertEqual(server.methods,['DESCRIBE','DESCRIBE','SETUP','PLAY','TEARDOWN'])
            self.assertTrue(all(server.auth_ok))
            self.assertTrue(all(value==BACKCHANNEL for value in server.requires))
            self.assertFalse(server.errors)
            previous=None
            for channel,packet in server.packets:
                version,payload,seq,stamp,ssrc=struct.unpack('!BBHII',packet[:12])
                self.assertEqual((channel,version,payload&127,len(packet)),(6,128,0,172))
                if previous:
                    self.assertEqual((seq-previous[0])&65535,1)
                    self.assertEqual((stamp-previous[1])&0xffffffff,160)
                previous=(seq,stamp)


if __name__=='__main__': unittest.main()
