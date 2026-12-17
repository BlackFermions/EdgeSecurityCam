"""Aviso de identidad en segundo plano, con cola y repeticiones limitadas."""
from __future__ import annotations

import logging
from pathlib import Path
import queue
import threading
import time

log=logging.getLogger('alarmas')


class RecognitionBeeps(threading.Thread):
    def __init__(self,beepers,params,clock=time.monotonic):
        super().__init__(name='pitidos-identidad',daemon=True)
        self._beepers=beepers
        self._params=params
        self._clock=clock
        self._halt=threading.Event()
        self._lock=threading.Lock()
        self._queue=queue.Queue(maxsize=4)
        self._last={}

    def notify(self,camera,name):
        if self._halt.is_set() or camera not in self._beepers or not name: return False
        now=self._clock()
        key=(camera,name)
        with self._lock:
            if now-self._last.get(key,float('-inf'))<self._params[camera]['espera_s']: return False
            try: self._queue.put_nowait((camera,name))
            except queue.Full: return False
            if len(self._last)>=128 and key not in self._last:
                self._last.pop(min(self._last,key=self._last.get))
            self._last[key]=now
        return True

    def run(self):
        last_sent={}
        while not self._halt.is_set():
            try: camera,name=self._queue.get(timeout=0.25)
            except queue.Empty: continue
            if self._halt.wait(max(0,2-(self._clock()-last_sent.get(camera,float('-inf'))))): break
            try:
                params=self._params[camera]
                voice=params.get('modo','pitido')=='voz'
                if voice:
                    count=self._beepers[camera].play_wav(Path(params['archivo']),self._halt,
                                                         amplitude=params['voz_amplitud'])
                else:
                    count=self._beepers[camera].beep(params['duracion_s'],self._halt)
                if count:
                    if voice:
                        log.info('[%s] audio «Persona autorizada» enviado al confirmar %s (%d paquetes PCMU)',camera,name,count)
                    else:
                        log.info('[%s] pitido enviado al confirmar %s (%d paquetes PCMU)',camera,name,count)
                    last_sent[camera]=self._clock()
            except Exception as error:
                # El fallo del altavoz no cambia identidad/veredicto ni bloquea el vídeo.
                log.warning('[%s] no se pudo enviar el aviso de reconocimiento (%s)',camera,type(error).__name__)

    def close(self):
        self._halt.set()
        if self.is_alive(): self.join(timeout=11)
