import unittest
from dataclasses import replace
from unittest.mock import patch
import time

import numpy as np

from src.analysis.face_worker import BoxObservation, FaceWorker
from src.faces.base import Face
from src.faces.engine import FaceAttempt, FaceEngine, PreparedFace
from src.faces.gallery import Gallery
from src.faces.quality import FaceQuality, frontality
from src.settings import CameraSettings
from src.sources.hd import HdFrameGrabber, HdSample

PARAMS = CameraSettings('cam').section('rostro')


def real_face(x=100, y=80, width=80, height=80):
    points = ((x+25,y+25),(x+55,y+25),(x+40,y+40),(x+28,y+60),(x+52,y+60))
    raw = np.array([x,y,width,height,*[v for p in points for v in p],0.95],np.float32)
    return Face(x,y,width,height,points,0.95,raw)


class AlignmentTests(unittest.TestCase):
    def test_shift_preserves_size_score_and_round_trips(self):
        original=real_face()
        shifted=original.shifted(200,300)
        np.testing.assert_allclose(shifted.raw[:4],[300,380,80,80])
        np.testing.assert_allclose(shifted.shifted(-200,-300).raw,original.raw)
        self.assertEqual(shifted.raw[-1],original.raw[-1])

    def test_frontality_is_invariant_to_head_roll(self):
        original=real_face()
        angle=np.deg2rad(40)
        rotation=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
        rotated=replace(original,landmarks=tuple(tuple(rotation@np.asarray(p)) for p in original.landmarks))
        self.assertAlmostEqual(frontality(rotated),frontality(original),places=6)
        profile=replace(original,landmarks=(original.landmarks[0],original.landmarks[1],
                                          (155,120),*original.landmarks[3:]))
        rotated=replace(profile,landmarks=tuple(tuple(rotation@np.asarray(p)) for p in profile.landmarks))
        self.assertAlmostEqual(frontality(rotated),frontality(profile),places=6)
        self.assertEqual(frontality(profile),0)


class Detector:
    def __init__(self,*responses): self.responses=list(responses); self.sizes=[]
    def detect(self,image):
        self.sizes.append(image.shape[:2])
        return self.responses.pop(0)


class Recognizer:
    def __init__(self): self.calls=[]
    def embed(self,image,face):
        self.calls.append((image,face))
        return np.array([1,0],np.float32)


class RescueTests(unittest.TestCase):
    def engine(self,detector):
        recognizer=Recognizer()
        gallery=Gallery(); gallery.embeddings={'Diego':np.array([[1,0]],np.float32)}
        return FaceEngine(detector,recognizer,gallery),recognizer

    def test_rescue_expands_once_and_recognizes_on_independent_crop(self):
        detector=Detector([], [real_face(y=120)])
        engine,recognizer=self.engine(detector)
        image=np.zeros((600,400,3),np.uint8)
        params=dict(PARAMS,nitidez_min=0,brillo_min=0)
        prepared=engine.prepare(image,(0,0,400,600),(400,600),params,crop_margin=0)
        self.assertEqual(len(detector.sizes),2)
        self.assertGreater(detector.sizes[1][0],detector.sizes[0][0])
        self.assertTrue(prepared.expanded)
        self.assertFalse(np.shares_memory(prepared.crop,image))
        result=engine.recognize(prepared,params)
        self.assertEqual(result.match.name,'Diego')
        self.assertEqual(recognizer.calls[0][1].raw[2],80)

    def test_rescue_does_not_choose_between_two_people(self):
        engine,recognizer=self.engine(Detector([], [real_face(),real_face(x=200)]))
        result=engine.analyze(np.zeros((600,400,3),np.uint8),(0,0,400,600),(400,600),PARAMS,0)
        self.assertEqual(result.result,'union')
        self.assertFalse(recognizer.calls)

    def test_chin_expansion_rejects_second_face(self):
        engine,recognizer=self.engine(Detector([real_face(y=120)], [real_face(),real_face(x=200)]))
        result=engine.analyze(np.zeros((400,400,3),np.uint8),(0,0,400,400),(400,400),PARAMS,0)
        self.assertEqual(result.result,'union')
        self.assertFalse(recognizer.calls)

    def test_profile_is_still_filtered(self):
        f=real_face()
        f=replace(f,landmarks=(f.landmarks[0],f.landmarks[1],(155,120),*f.landmarks[3:]))
        engine,recognizer=self.engine(Detector([f]))
        result=engine.analyze(np.zeros((600,400,3),np.uint8),(0,0,400,600),(400,600),PARAMS,0)
        self.assertIn('de perfil',result.problems)
        self.assertFalse(recognizer.calls)


class BurstEngine:
    def __init__(self): self.compared=[]
    def prepare(self,frame,box,size,params):
        value=int(frame[0,0,0])
        return PreparedFace('lista',FaceQuality(100,value/10,100,100),1,
                            crop=frame.copy(),face=real_face())
    def recognize(self,candidate,params):
        self.compared.append(int(candidate.crop[0,0,0]))
        return FaceAttempt('coincide',candidate.quality,1,None,(),candidate.crop,1)


class BurstGrabber:
    def __init__(self): self.closed=False
    def iter_frames(self,**kwargs):
        try:
            for value in [4,9,6]:
                yield HdSample(np.full((2,2,3),value,np.uint8),time.monotonic(),1)
        finally: self.closed=True


class WorkerTests(unittest.TestCase):
    def worker(self,params=None,age=0,generation=0):
        engine=BurstEngine(); grabber=BurstGrabber()
        worker=FaceWorker('cam',engine,grabber,
                          lambda ids:{key:BoxObservation((0,0,2,2),time.monotonic()-age,generation) for key in ids},
                          lambda:(2,2),params or PARAMS)
        return worker,engine,grabber

    def test_best_frame_is_chosen_before_single_comparison(self):
        worker,engine,grabber=self.worker()
        worker._process({'a':0})
        self.assertEqual(engine.compared,[9])
        self.assertEqual(worker.samples,3)
        self.assertEqual(worker.results.qsize(),1)
        self.assertEqual(worker.results.get()[:2],('a',0))
        self.assertTrue(grabber.closed)

    def test_old_boxes_and_obsolete_generations_never_vote(self):
        for kwargs in [{'age':2},{'generation':1}]:
            worker,engine,_=self.worker(**kwargs)
            worker._process({'a':0})
            self.assertFalse(engine.compared)
            self.assertIsNone(worker.results.get()[2])

    def test_budget_is_enforced_for_each_person_even_at_subunit_rate(self):
        worker,engine,_=self.worker(dict(PARAMS,presupuesto_sface_s=0.2))
        worker._process({'a':0,'b':0})
        self.assertEqual(len(engine.compared),1)
        self.assertIsNotNone(worker.results.get()[2])
        self.assertIsNone(worker.results.get()[2])

    def test_pending_and_result_queues_are_bounded(self):
        worker,_,_=self.worker(dict(PARAMS,pendientes_max=1))
        self.assertTrue(worker.request('a'))
        self.assertFalse(worker.request('b'))
        self.assertEqual(worker.results.maxsize,1)


class Capture:
    def __init__(self): self.reads=0; self.released=False
    def read(self):
        self.reads+=1
        return True,np.zeros((2,2,3),np.uint8)
    def release(self): self.released=True


class HdTests(unittest.TestCase):
    def test_count_limit_and_release(self):
        capture=Capture()
        with patch('src.sources.hd.open_rtsp',return_value=capture):
            samples=list(HdFrameGrabber('unused').iter_frames(count=3))
        self.assertEqual((len(samples),capture.reads),(3,3))
        self.assertTrue(capture.released)

    def test_early_close_releases_capture(self):
        capture=Capture()
        with patch('src.sources.hd.open_rtsp',return_value=capture):
            samples=HdFrameGrabber('unused').iter_frames()
            next(samples); samples.close()
        self.assertTrue(capture.released)

    def test_window_stops_after_first_sample(self):
        capture=Capture()
        with patch('src.sources.hd.open_rtsp',return_value=capture):
            with patch('src.sources.hd.time.monotonic',return_value=0) as clock:
                stream=HdFrameGrabber('unused').iter_frames(window_s=0.4)
                samples=[next(stream)]
                clock.return_value=1
                samples.extend(stream)
        self.assertEqual(len(samples),1)
        self.assertTrue(capture.released)

    def test_rtsp_timeouts_are_open_only_properties(self):
        import cv2
        from src.sources.video import open_rtsp
        with patch('src.sources.video.cv2.VideoCapture') as capture:
            open_rtsp('unused',open_timeout_ms=3000,read_timeout_ms=1500)
        capture.assert_called_once_with('unused',cv2.CAP_FFMPEG,
                                       [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,3000,
                                        cv2.CAP_PROP_READ_TIMEOUT_MSEC,1500])

    def test_read_exception_still_releases_capture(self):
        capture=Capture()
        with patch('src.sources.hd.open_rtsp',return_value=capture):
            with patch.object(capture,'read',side_effect=RuntimeError('read failed')):
                with self.assertRaises(RuntimeError): list(HdFrameGrabber('unused').iter_frames())
        self.assertTrue(capture.released)


if __name__=='__main__': unittest.main()
