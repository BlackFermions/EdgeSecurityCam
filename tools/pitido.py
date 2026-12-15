"""Envía un pitido manual al altavoz de la cámara por retorno RTSP."""
from pathlib import Path
import argparse
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.credentials import read_credentials
from src.settings import load_settings,SettingsError
from src.sources.camera_beep import CameraBeeper,CameraBeepError


def main():
    if hasattr(sys.stdout,'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--camera',required=True)
    parser.add_argument('--config',type=Path,default=ROOT/'config/camdetector.toml')
    parser.add_argument('--credentials-file',type=Path,default=ROOT/'claves.txt')
    parser.add_argument('--duracion',type=float)
    parser.add_argument('--amplitud',type=float)
    args=parser.parse_args()
    try:
        params=load_settings(args.config,[args.camera])[args.camera]
        username,password=read_credentials(args.credentials_file)
        duration=args.duracion if args.duracion is not None else params.get('pitido','duracion_s')
        amplitude=args.amplitud if args.amplitud is not None else params.get('pitido','amplitud')
        count=CameraBeeper(args.camera,username,password,path=params.get('rostro','hd_ruta'),
                           amplitude=amplitude).beep(duration)
        print(f'Tono enviado: {count} paquetes PCMU. Confirme físicamente que se escucha.')
        return 0
    except (OSError,ValueError,SettingsError,CameraBeepError) as error:
        # OSError puede contener información del backend: registrar solo clase.
        print('No se pudo enviar el tono:',type(error).__name__,file=sys.stderr)
        return 1


if __name__=='__main__': raise SystemExit(main())
