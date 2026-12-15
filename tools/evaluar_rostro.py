"""Exporta intentos para etiquetar y evalúa umbrales sin tocar DB ni galería.

La columna real debe completarse manualmente con el nombre correcto o
DESCONOCIDO. Vacío significa sin verificar. Las métricas son por intento
comparado; no simulan los votos ni miden precisión por persona/sesión.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ['id','momento','camara','persona_id','resultado','problemas','recorte',
          'mejor','similitud','segundo','similitud_segundo','real']


def evaluate(rows, threshold=0.45, margin=0.08, safe=0.60):
    counts=Counter()
    for row in rows:
        truth=(row.get('real') or '').strip()
        if not truth:
            counts['sin_etiquetar']+=1
            continue
        counts['etiquetados']+=1
        if not row.get('mejor') or row.get('similitud') in (None,''):
            counts['sin_comparacion']+=1
            continue
        score=float(row['similitud'])
        second=float(row.get('similitud_segundo') or 0)
        if not all(math.isfinite(v) for v in (score,second)):
            raise ValueError('Hay puntuaciones no finitas')
        accepted=score>=threshold and (not row.get('segundo') or score-second>=margin)
        counts['comparados_etiquetados']+=1
        unknown=truth.upper()=='DESCONOCIDO'
        if accepted:
            correct=not unknown and row['mejor']==truth
            counts['nombre_correcto' if correct else 'nombre_incorrecto']+=1
            if score>=safe: counts['via_confirmacion_unica_correcta' if correct else 'via_confirmacion_unica_incorrecta']+=1
        else:
            counts['sin_nombre_desconocido' if unknown else 'sin_nombre_conocido']+=1
    return dict(counts)


def main(argv=None):
    if hasattr(sys.stdout,'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,default=ROOT/'data/camdetector.db')
    parser.add_argument('--camera')
    parser.add_argument('--desde',help='Fecha/hora ISO UTC de los intentos a revisar')
    parser.add_argument('--limite',type=int,default=1000)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--exportar',type=Path,help='Crear CSV de revisión; no sobrescribe')
    group.add_argument('--evaluar',type=Path,help='Leer CSV con columna real verificada manualmente')
    parser.add_argument('--umbral',type=float,default=0.45)
    parser.add_argument('--margen',type=float,default=0.08)
    parser.add_argument('--seguro',type=float,default=0.60)
    args=parser.parse_args(argv)
    if not 1<=args.limite<=10000: parser.error('--limite debe estar entre 1 y 10000')
    if not (0<=args.umbral<=args.seguro<=1 and 0<=args.margen<=1):
        parser.error('Requiere 0 <= umbral <= seguro <= 1 y margen entre 0 y 1')
    try:
        if args.evaluar:
            with args.evaluar.open(encoding='utf-8-sig',newline='') as stream:
                reader=csv.DictReader(stream)
                if not {'real','mejor','similitud','segundo','similitud_segundo'}<=set(reader.fieldnames or []):
                    raise ValueError('CSV sin las columnas de evaluación requeridas')
                result=evaluate(reader,args.umbral,args.margen,args.seguro)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            print('Evaluación por intento etiquetado. Sin nombre no equivale a identidad desconocida confirmada.')
            print('No simula votos, recuperaciones ni intentos rechazados antes de SFace.')
            return 0
        db=sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)
        db.row_factory=sqlite3.Row
        try:
            clauses=[]; values=[]
            if args.camera: clauses.append('camara=?'); values.append(args.camera)
            if args.desde: clauses.append('momento>=?'); values.append(args.desde)
            where=' WHERE '+' AND '.join(clauses) if clauses else ''
            rows=[dict(row) for row in db.execute(
                'SELECT '+','.join(FIELDS[:-1])+' FROM rostro_intento'+where+
                ' ORDER BY momento DESC,id DESC LIMIT ?',(*values,args.limite))]
        finally: db.close()
        if args.exportar:
            args.exportar.parent.mkdir(parents=True,exist_ok=True)
            with args.exportar.open('x',encoding='utf-8-sig',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=FIELDS)
                writer.writeheader(); writer.writerows(rows)
            print(f'Exportados {len(rows)} intentos: {args.exportar}')
            print('Complete real con el nombre correcto o DESCONOCIDO; deje vacío lo no verificable.')
        else:
            print('Resultados de los últimos',len(rows),'intentos:',dict(Counter(row['resultado'] for row in rows)))
        return 0
    except (OSError,sqlite3.Error,ValueError) as error:
        print('ERROR:',error,file=sys.stderr)
        return 2


if __name__=='__main__': raise SystemExit(main())
