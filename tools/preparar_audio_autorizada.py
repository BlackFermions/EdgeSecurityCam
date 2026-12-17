"""Prepara en Windows el WAV fijo en español; la Raspberry no ejecuta TTS."""
from pathlib import Path
import array
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
TEXT = 'Persona autorizada'


def main():
    if os.name != 'nt':
        raise SystemExit('Este generador usa las voces españolas de Windows. El WAV ya está incluido.')
    with tempfile.TemporaryDirectory(prefix='camdetector-voz-') as temp:
        raw = Path(temp)/'voz.wav'
        env = dict(os.environ, CAMDETECTOR_AUDIO_TEMP=str(raw))
        script = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name.StartsWith('es') } | Select-Object -First 1
    if (-not $voice) { throw 'No hay una voz española instalada' }
    $synth.SelectVoice($voice.VoiceInfo.Name)
    $synth.Rate = -1
    $synth.Volume = 100
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(8000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
    $synth.SetOutputToWaveFile($env:CAMDETECTOR_AUDIO_TEMP, $format)
    $synth.Speak('Persona autorizada')
    $voice.VoiceInfo.Name
} finally { $synth.Dispose() }
'''
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                env=env, capture_output=True, text=True, check=True)
        voice = result.stdout.strip()
        with wave.open(str(raw), 'rb') as source:
            assert (source.getnchannels(), source.getsampwidth(), source.getframerate()) == (1, 2, 8000)
            samples = array.array('h', source.readframes(source.getnframes()))
        if sys.byteorder != 'little': samples.byteswap()
        peak = max(abs(v) for v in samples)
        active = [i for i, v in enumerate(samples) if abs(v) > peak * 0.01]
        if not active: raise RuntimeError('La voz generó silencio')
        samples = samples[max(0, active[0]-640):min(len(samples), active[-1]+641)]
        peak = max(abs(v) for v in samples)
        samples = array.array('h', (round(v * 0.70 * 32767 / peak) for v in samples))
        duration = len(samples)/8000
        if not 0.5 <= duration <= 4: raise RuntimeError('Duración de voz inesperada')
        if sys.byteorder != 'little': samples.byteswap()
        folder = ROOT/'assets/audio'
        folder.mkdir(parents=True, exist_ok=True)
        output = folder/'persona_autorizada.wav'
        with wave.open(str(output), 'wb') as target:
            target.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            target.writeframes(samples.tobytes())
        metadata = {'texto':TEXT, 'generador':'Windows System.Speech', 'voz':voice,
                    'formato':'PCM s16le mono 8000 Hz', 'duracion_s':duration,
                    'pico_digital':0.70, 'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
        output.with_suffix('.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(metadata,ensure_ascii=False))
        print(output)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    main()
