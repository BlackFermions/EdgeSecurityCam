"""Reproduce manualmente el WAV fijo de reconocimiento en la cámara."""
from pathlib import Path
import argparse
import sys
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.credentials import read_credentials
from src.settings import load_settings, SettingsError
from src.sources.camera_beep import CameraBeeper, CameraBeepError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--camera', required=True)
    parser.add_argument('--config', type=Path, default=ROOT/'config/camdetector.toml')
    parser.add_argument('--credentials-file', type=Path, default=ROOT/'claves.txt')
    parser.add_argument('--archivo', type=Path)
    parser.add_argument('--amplitud', type=float)
    args = parser.parse_args()
    try:
        params = load_settings(args.config, [args.camera])[args.camera]
        path = args.archivo or Path(params.get('pitido', 'archivo'))
        if not path.is_absolute(): path = ROOT/path
        amplitude = args.amplitud if args.amplitud is not None else params.get('pitido', 'voz_amplitud')
        user, password = read_credentials(args.credentials_file)
        count = CameraBeeper(args.camera, user, password, path=params.get('rostro', 'hd_ruta')).play_wav(path, amplitude=amplitude)
        print(f'Audio enviado: {count} paquetes PCMU. Confirme que se escucha «Persona autorizada».')
        return 0
    except (OSError, ValueError, SettingsError, CameraBeepError, wave.Error, EOFError) as error:
        print('No se pudo enviar el audio:', type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
