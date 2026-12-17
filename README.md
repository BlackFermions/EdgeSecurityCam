# CamDetector

Servicio del **nodo de sitio**: recibe las alarmas de detección que la cámara
calcula en su propio procesador, las verifica con YOLO, **sigue a cada persona
mientras está en la imagen** y guarda todo en una base SQLite local junto con
la configuración de la cámara vigente en ese momento. Sin interfaz gráfica:
registro en consola y en `logs/`.

Objetivo de esta etapa: **calibrar la detección de la cámara** (qué detecta,
con qué retraso, cuántas falsas alarmas), clasificar cada alarma como persona
confirmada o falsa alarma y registrar cada aparición de una persona con un
código propio. Más adelante, la base local será la cola de envío hacia el NOC.

## Instalación en el servidor (Windows)

Requisitos: Python 3.11 o superior (probado con 3.12) y acceso de red a la
cámara.

```powershell
# 1. Copiar la carpeta CamDetector al servidor y abrir PowerShell en ella
.\instalar.bat          # crea .venv, instala dependencias y descarga yolo26n

# 2. Editar claves.txt con el usuario y la contraseña de la cámara
#    y, si hace falta, config\camdetector.toml (parámetros por cámara)

# 3. Iniciar (la IP por defecto está en ejecutar.bat)
.\ejecutar.bat
.\ejecutar.bat 192.168.100.109
```

`ejecutar.bat` guarda el registro en `logs\camdetector.log`, la base en
`data\camdetector.db` y las fotos en `capturas\`.

La instalación descarga ~1 GB (PyTorch en CPU). Sin YOLO, la recepción de
alarmas y la base no necesitan dependencias: `python escuchar_alarmas.py --no-yolo`.

## Instalación en Raspberry Pi / Linux

Mismo código; los archivos propios de Linux (instalador, servicio systemd,
guía paso a paso) están en [`raspberry/`](raspberry/README.md):

```bash
bash raspberry/instalar.sh --servicio --camara 192.168.100.109
```

Selección de rostros, evaluación sin ampliar la galería y vuelta a la versión
anterior: [reconocimiento en Raspberry](docs/reconocimiento_raspberry.md).

El aviso de reconocimiento reproduce **«Persona autorizada»** en el altavoz
de la cámara desde un WAV incluido, sin generar TTS en la Raspberry.
Configuración, prueba manual y reversión al tono: [audio de reconocimiento](docs/pitido_camara.md).

El registro (`logs/camdetector.log`) rota solo: 10 archivos de 5 MB como máximo.

## Integración de pruebas con el NOC

`tools/noc_enviar.py` conecta automáticamente las alarmas confirmadas y sus
resultados faciales con el receptor SIA del piloto, como **RP / TEST en zona
010**. Conserva una cola propia con ACK y reintentos; lee SQLite sin modificar
las marcas del emisor MQTT. Los nombres confirmados se incluyen en el texto de
la trama. Instalar en la Raspberry con `bash tools/instalar_noc_envio.sh`.
La primera activación omite las alarmas ya confirmadas del historial.
Ver instalación, registros y alcance en la [guía NOC](docs/noc.md).

`tools/noc.py` permite observar alarmas confirmadas desde SQLite o MQTT y
preparar propuestas SIA con deduplicación y registro diario. Es una etapa de
**simulación local**: no envía señales al receptor. La demo y la lectura SQLite
no requieren paquetes nuevos. Ver [guía NOC](docs/noc.md).

`tools/noc_prueba.py` realiza una **prueba SIA real y puntual**, comprueba el
ACK y busca la señal en la API. Usa código de test RP, cuenta y zona provisionales;
es independiente del observador y no activa el envío automático de alarmas.

## Uso directo

```powershell
.\.venv\Scripts\python escuchar_alarmas.py --camera 192.168.100.109
.\.venv\Scripts\python escuchar_alarmas.py --camera 192.168.100.109 --raw   # cada evento
.\.venv\Scripts\python escuchar_alarmas.py --camera 192.168.100.109 --no-yolo

# Formato de YOLO: auto (defecto) = ONNX/NCNN si están exportados, si no PyTorch
.\.venv\Scripts\python tools\exportar_yolo.py --formatos onnx    # exportar y validar
.\.venv\Scripts\python escuchar_alarmas.py --camera 192.168.100.109 --yolo-formato pt

# Ventana con el vídeo analizado en tiempo real (q o Esc para cerrar)
.\.venv\Scripts\python escuchar_alarmas.py --camera 192.168.100.109 --ver

# Resumen de la base para calibrar
.\.venv\Scripts\python tools\resumen.py
.\.venv\Scripts\python tools\resumen.py --desde 2026-10-06T20:00 --ultimas 30

# Diagnóstico de la cámara: servicios ONVIF, temas, eventos y configuración
.\.venv\Scripts\python tools\sondear_eventos.py 192.168.100.109 --seconds 60
```

Con `--ver` se abre una ventana por cámara (también `.\ejecutar.bat 192.168.100.109 --ver`):

- **verde:** posición puesta por YOLO en ese fotograma;
- **celeste:** posición estimada con flujo óptico (sin YOLO);
- **rojo:** el flujo óptico la perdió; marco rojo: movimiento nuevo fuera de las personas;
- **gris fino:** en gracia: `oculta` (perdida en el interior) o `saliendo` (junto a un borde);
- abajo, el motivo por el que se ejecutó YOLO; arriba, fotogramas, inferencias
  y porcentaje sin YOLO;
- en reposo muestra la cámara en vivo con el aviso "REPOSO: YOLO dormido".

Para ver la cámara en reposo, la ventana abre **su propia conexión RTSP**
(solo con `--ver`): el análisis sigue sin abrir el vídeo hasta que la cámara
avisa, igual que sin ventana. Sirve para comprobar a simple vista si la
cámara deja de avisar con alguien en la imagen (p. ej. en zonas oscuras).

Necesita escritorio (no funciona en un servidor sin pantalla) y consume más
CPU (decodificar el vídeo continuo y dibujar); es para depurar y calibrar.

**Parámetros por cámara:** `config/camdetector.toml` (se crea en la instalación
desde `config/camdetector.example.toml` y no se versiona). Cada cámara puede
tener sus propios valores; lo no escrito toma el valor por defecto. Los
parámetros aplicados se guardan con la configuración de la cámara en la
base. Lista completa, rangos y cómo calibrar: [docs/parametros.md](docs/parametros.md).
Para ver los valores efectivos: `python tools\parametros.py --camera IP`.

Sin `--camera`, busca la cámara por su MAC con ONVIF. Varias cámaras se indican
repitiendo `--camera`. Otras opciones: `--config`, `--db`, `--no-db`, `--config-interval`,
`--yolo-size` (416 por defecto), `--yolo-confidence`, `--model`,
`--snapshots-dir`, `--motion-mode`, `--idle-check-seconds` (10 por defecto,
0 la desactiva), `--idle-min-confidence` (0,50). Estas opciones sustituyen
el parámetro del archivo para todas las cámaras.

Salida típica:

```
[192.168.100.109] Human Detect  ACTIVADO · sensibilidad 90 · duración 20 s · región toda la imagen
[192.168.100.109] Motion Detect ACTIVADO · sensibilidad 80 · duración 2 s · región toda la imagen
[192.168.100.109] las alarmas se registran como movimiento (Motion Detect activo: puede ser cualquier movimiento)
[192.168.100.109] suscrito a eventos ONVIF
[192.168.100.109] >>> MOVIMIENTO DETECTADO
[192.168.100.109]     persona cam109-20261006-145731-1 entró (confianza 0.88 · YOLO por confirmacion)
[192.168.100.109]     ✔ PERSONA CONFIRMADA · 1 persona · confianza 0.88 · a los 1.4 s
[192.168.100.109] <<< fin de movimiento (6.2 s)
[192.168.100.109]     persona cam109-20261006-145740-1 entró (confianza 0.74 · YOLO por movimiento_nuevo)
[192.168.100.109]     persona cam109-20261006-145731-1 salió (34.2 s visible · 21 detecciones YOLO)
[192.168.100.109]     persona cam109-20261006-145740-1 salió (12.0 s visible · 9 detecciones YOLO)
[192.168.100.109]     resumen de sesión: 1 alarma(s), 1 confirmada(s) · máximo 2 persona(s) · 2 seguida(s) · 0 reaparición(es) · foto capturas/2026-10-06/...jpg
[192.168.100.109]     eficiencia: 412 fotogramas · 52 YOLO (87% sin YOLO) · motivos: ...
[192.168.100.109] CONFIGURACIÓN CAMBIADA: Motion Detect: sensitivity 80 → 60
[192.168.100.109] no se pudo leer la configuración web (la interfaz web de la cámara no respondió)
[192.168.100.109] configuración web recuperada tras 60 s
```

## Cómo funciona

```
REPOSO                 ALARMA DE LA CÁMARA          PERSONAS PRESENTES
1 fotograma a YOLO     YOLO ~5 fps hasta el         YOLO ~1 fps (3 s si están quietas)
cada 10 s              veredicto (4–8 s)            + flujo óptico entre detecciones
      └── la cámara avisa ──►     │                 + salvaguardas que despiertan a YOLO
                                  └── persona confirmada ──►│
                                                            └─ nadie y sin alarma ─► REPOSO
```

1. **Configuración:** al arrancar y cada 60 s lee Human Detect, Motion Detect,
   modelo y firmware por la web de la cámara. Si cambió, crea una nueva versión
   en la base y lo muestra en el registro. Si la web deja de responder se avisa
   una sola vez, y al volver se registra cuánto duró la caída (también en
   `evento_sistema`, tipo `recuperacion`).
2. **Alarmas:** se suscribe a los eventos ONVIF (PullPoint); la conexión la
   inicia el nodo, sin abrir puertos. La cámara reenvía el estado ~5 veces por
   segundo; el programa lo reduce a **inicio** y **fin** con duración.
3. **Interpretación:** en la W51-TY, Human Detect y Motion Detect salen por el
   mismo tema. Con Motion Detect apagado la alarma se registra como persona;
   con Motion Detect activo, como movimiento. Se ajusta solo si la
   configuración cambia.
4. **Verificación en reposo:** la cámara no avisa en zonas oscuras ni con
   personas quietas, y sin aviso el análisis no se despertaría. Por eso, cada
   10 s sin sesión abierta se toma **un** fotograma (foto suelta ONVIF
   `GetSnapshotUri`; si la cámara no la ofrece, RTSP abierto y cerrado al
   momento) y pasa por YOLO. Si hay una persona (confianza ≥ 0,50) se abre una
   sesión como si hubiera llegado una alarma, registrada con **tipo `reposo`**
   ("la cámara no avisó"), lo que permite medir cuántas veces falla la cámara.
   Tras un disparo espera 60 s antes de volver a disparar (evita repetir
   sesiones por un objeto quieto confundido con persona). Coste: ~130 ms de
   YOLO cada 10 s (~1–2% de un núcleo).
5. **Sesión de análisis:** la primera alarma abre el substream RTSP
   (`/stream2`); las alarmas siguientes se unen a la misma sesión. La sesión
   dura mientras la alarma siga activa **o haya personas seguidas**, y se
   cierra sola después.
6. **Verificación de cada alarma** (YOLO26 nano, 416 px, solo clase persona):
   - **confirmada:** persona en 2 inferencias seguidas;
   - **descartada:** 4 s sin ver a nadie; si YOLO vio a alguien al menos una
     vez (p. ej. con poca luz), espera hasta 8 s antes de descartar, para no
     dar un veredicto que luego haya que corregir (puede pasar a confirmada si
     alguien aparece después);
   - **sin_video:** no se pudo abrir el vídeo;
   - aunque la alarma dure 1–2 s, se analiza hasta tener veredicto;
   - al cerrar la sesión se escribe **un único resumen** (alarmas,
     confirmadas, máximo de personas, foto) y una línea de eficiencia; cada
     alarma guarda sus datos en la base.
7. **Seguimiento corporal (algoritmos clásicos, sin redes neuronales):** YOLO
   crea las trayectorias y corrige su posición; entre dos inferencias:
   - **flujo óptico Lucas-Kanade** a media resolución mueve y **escala** cada
     caja (se agranda o achica cuando la persona se acerca o se aleja);
   - un **filtro de Kalman** de velocidad constante combina el flujo (ruidoso)
     con YOLO (preciso) y **predice dónde está** quien dejó de verse;
   - la **asignación húngara** reparte detecciones y personas de forma óptima;
   - un **histograma de color del torso** (0,14 ms por persona) impide
     intercambiar personas con ropa distinta y recupera a quien reaparece en
     otro sitio. Con IR u oscuridad no hay color y solo cuenta la posición.

    Cada aparición recibe un código legible
   `cam109-AAAAMMDD-HHMMSS-n` (cámara, fecha y hora de aparición, subnúmero si
   aparecen varias en el mismo segundo) y un UUID. Para no cambiar el código
   de una misma persona (*ID switch*) se usan las ideas de ByteTrack:
   - **asociación por superposición o cercanía:** si el flujo óptico se quedó
     atrás y la caja ya no se superpone, una detección cercana sigue siendo la
     misma persona;
   - **detecciones débiles** (confianza 0,15–0,40): mantienen viva una
     trayectoria existente, pero nunca crean personas ni confirman alarmas;
   - **gracia:** quien deja de verse no se da por ido de inmediato; si
     reaparece cerca de donde Kalman lo esperaba (el radio crece con el tiempo
     hasta 1,25 tamaños de caja) recupera su código **por posición**; si
     estaba oculto en el interior y reaparece lejos, lo recupera **por
     apariencia** solo si la ropa es muy parecida (≥ 0,80) y sin otra
     candidata similar;
   - **cruces:** si hay varias personas, la ropa claramente distinta
     (similitud < 0,30) impide intercambiar sus códigos, salvo superposición
     muy alta. Con una sola persona el color no veta nada: un torso parcial o
     en sombra cambia de color sin cambiar de persona;
   - **continuidad:** las personas nuevas entran por los bordes. Una
     detección que aparece **en el interior** habiendo alguien perdido o sin
     pareja es esa misma persona (salvo ropa claramente distinta); solo una
     detección junto a un borde puede ser alguien que entra.
8. **Salir o desaparecer.** Nadie desaparece de una casa: solo se sale por un
   borde de la imagen, moviéndose hacia él. Si YOLO deja de ver a alguien
   (2 inferencias y 2 s):

   | Última situación | Estado | Si no reaparece |
   |---|---|---|
   | Junto a un borde (8% del ancho/alto) **y moviéndose hacia él** (≥ 20 px/s, según Kalman) | saliendo | a los 10 s: **salió por el borde** |
   | En el interior, **o quieta junto a un borde** | **oculta** (mueble, zona oscura, agachada, falla) | se la busca con YOLO cada 3 s; a los 2 min: **DESAPARECIÓ**, anomalía a revisar |

   Mientras haya personas en gracia u ocultas la sesión sigue abierta.
9. **Salvaguardas.** El ahorro solo aplica a seguir a quien ya fue detectado;
   detectar lo nuevo nunca se retrasa más de ~0,5 s. YOLO se ejecuta si:

   | Motivo | Cuándo |
   |---|---|
   | `alarma` | la cámara inicia una alarma nueva (de inmediato) |
   | `confirmacion` | hay una alarma sin veredicto (cada 0,2 s) |
   | `movimiento_nuevo` | la diferencia de fotogramas muestra cambios fuera de las personas seguidas (máx. 1 cada 0,5 s; el aviso queda retenido hasta que YOLO corra) |
   | `trayectoria_perdida` | el flujo óptico pierde a alguien, p. ej. en zonas oscuras (máx. 1 cada 0,5 s) |
   | `intervalo` | 1 s sin YOLO con personas en movimiento, 3 s si están quietas |
   | `vigilancia` | alarma activa sin personas seguidas (1 por segundo) o personas ocultas/saliendo por encontrar (cada 3 s) |

   La base registra cuántas inferencias hubo por motivo y **por qué motivo se
   detectó cada persona**. Si aparecen personas nuevas detectadas por
   `intervalo`, la puerta de movimiento no las vio a tiempo y hay que ajustarla.
10. **Base local:** alarmas, veredictos, personas seguidas y estadísticas de
   cada sesión, con la versión de configuración vigente.

### Consumo medido (PC de pruebas, 8 núcleos, CPU, sin GPU)

| | RAM | Tiempo |
|---|---|---|
| Python + OpenCV | ~35 MB | — |
| + PyTorch + YOLO26n cargado | ~320–390 MB | carga ~8 s |
| Inferencia a 640 / 416 / 320 px | | ~132 / ~68 / ~55 ms |

Sesión de 15 s con personas reales recortadas de capturas de esta cámara
moviéndose sobre la sala vacía (vídeo sintético a 10 fps):

| | Inferencias YOLO | CPU |
|---|---|---|
| YOLO en cada fotograma | 44 de 44 (no alcanza a procesar todos) | 87% de un núcleo |
| **YOLO + flujo óptico + salvaguardas** | **13 de 79 (84% sin YOLO)** | **31% de un núcleo** |

La persona que aparece a mitad del vídeo se detectó ~0,6 s después, por
`movimiento_nuevo`. La RAM no cambia: la ocupa PyTorch.

**YOLO exportado (2026-11-26, mismo PC, 416 px, cámara real):** ONNX da
detecciones idénticas a PyTorch y gasta ~2,5× menos CPU por inferencia
(93 frente a 235 ms de CPU). NCNN es fiel a su exportación pero cambia la cabeza de YOLO26.
Detalle en `docs/calibracion/2026-11-26_yolo_formatos.md`. PyTorch sigue
cargado (Ultralytics lo usa para preparar la imagen): la RAM no baja.

`escuchar_alarmas.py` define `KMP_BLOCKTIME=0` y `OMP_WAIT_POLICY=PASSIVE`: sin
ellas los hilos de PyTorch siguen ocupando CPU después de cada inferencia. Lo
mismo pasa con ONNX Runtime (3 s de CPU en 1 s de esperas): `src/detection/yolo.py`
desactiva esa espera activa (`allow_spinning = 0`).

## Reconocimiento facial

Apagado por defecto: se activa por cámara con `[camaras."IP".rostro] activo = true`
y una galería (`face_gallery/<persona>/*.jpg`, no se versiona). Los modelos
YuNet y SFace (OpenCV Zoo, Apache-2.0) se descargan y verifican solos.

- Se reconoce **una vez por persona seguida**, no en cada fotograma: tras
  cada inferencia de YOLO se piden intentos solo para quien lo necesita.
- La cara sale del **vídeo HD** (`/stream1`), abierto en ráfagas por un
  trabajador aparte: un fotograma HD sirve a todas las personas pendientes.
- Cada intento: franja de la cabeza → YuNet → calidad (tamaño, frontalidad,
  nitidez, brillo) → solo si pasa, SFace y comparación con la galería (varias
  huellas por persona; similitud máxima, con margen frente a la segunda).
- **2 coincidencias** → nombre; **5 intentos con cara válida** sin
  coincidencia → `Persona N` **desconocida**. Sin cara (de espaldas), la
  espera se duplica hasta 30 s. Se reverifica cada 60 s y tras reaparecer.
- Registro: `persona …-1 entró como Persona 1`, `persona …-1 = Brayan
  (similitud 0.61 · 9 intento(s) de rostro)`; con `--raw`, cada intento.
- Cada intento se guarda en `rostro_intento` (y el recorte en
  `capturas/rostros/`) para calibrar el umbral por cámara.

**Galería** (`face_gallery/<Nombre>/`, nunca se sube a Git):

```powershell
# Enrolar desde la cámara (ventana HD; ESPACIO guarda si la cara está en verde)
python tools\galeria.py capturar --camera 192.168.100.109 --nombre "Pablo Fanola"
# Revisar calidad de cada foto y si alguna se confunde con otra persona
python tools\galeria.py revisar --camera 192.168.100.109
```

Las fotos tomadas con la propia cámara suben la similitud (mismo ángulo, luz
y lente). Las fotos de perfil no ayudan: en vivo solo se reconocen caras de
frente. Tras añadir fotos, reiniciar CamDetector.

**Recortes:** cada intento guarda la cabeza (con margen) en
`capturas/rostros/AAAA-MM-DD/` para calibrar; se borran solos tras
`rostro.recortes_dias` (7). Son datos biométricos: solo en el nodo.

Plan, mediciones y decisiones: [docs/plan_rostro.md](docs/plan_rostro.md).

## Base de datos del nodo (`data/camdetector.db`, esquema v4)

| Tabla | Una fila por | Contenido |
|---|---|---|
| `config_camara` | versión de configuración de una cámara | `vigente_desde`/`vigente_hasta`, Human/Motion Detect (activo, sensibilidad, duración), modelo, firmware, parámetros de IA y seguimiento, configuración completa en JSON (`datos`) |
| `alarma` | alarma de la cámara o de la verificación en reposo | UUID, cámara, `config_id`, tipo (`human`, `motion` o `reposo` = la cámara no avisó), inicio, fin, duración, veredicto, máximo de personas, confianza, fotogramas, segundos hasta la primera persona, foto, nota |
| `persona_track` | aparición de una persona | UUID, `codigo` legible, cámara, alarma y sesión, entrada, última vista, salida, segundos visible, confianza máxima, detecciones YOLO, `motivo_deteccion`, `recuperaciones` y `recuperaciones_apariencia`, nota (salió por el borde / DESAPARECIÓ en el centro / sesión terminada) |
| `rostro_intento` | intento de reconocimiento facial | persona, resultado (coincide / bajo_umbral / ambiguo / sin_cara / calidad / union), calidad de la cara, mejor y segunda coincidencia con su similitud, recorte, tiempos |
| `sesion_analisis` | sesión de análisis | inicio, fin, fotogramas, inferencias YOLO, ahorro, inferencias y personas nuevas por motivo, reapariciones por método (JSON) |
| `evento_sistema` | evento del nodo | inicio, fin, conexión, desconexión, cambios de configuración, errores |

- Horas en UTC (ISO 8601); `tools/resumen.py` las muestra en hora local.
- `enviado` queda en NULL hasta que el NOC confirme la recepción; cualquier
  actualización de la fila la vuelve a marcar como pendiente (patrón outbox).
- Los identificadores son UUID generados en el nodo: el NOC podrá descartar
  reenvíos duplicados.
- Una base anterior se actualiza sola al arrancar (tablas y columnas nuevas).
- El código de una persona identifica **una aparición**, no a la persona: si
  sale y vuelve a entrar recibe otro código. Unir apariciones es trabajo de
  Re-ID y del reconocimiento facial (siguientes etapas).

## Resumen diario en un archivo

`tools/resumen_diario.py` consulta SQLite en modo de solo lectura y guarda
`logs/resumen_diario/AAAA-MM-DD.log`, con fechas en `America/Lima`. Incluye
totales de alarmas, apariciones por nombre reconocido, entrada y salida de
cada aparición, estado y similitud facial, resultados de los intentos y
eventos del sistema. Cada aparición cuenta una entrada, no una persona
distinta; un registro sin salida no demuestra presencia actual.

En la Raspberry, generar el resumen de hoy o de una fecha concreta:

```bash
.venv/bin/python tools/resumen_diario.py --fecha hoy
.venv/bin/python tools/resumen_diario.py --fecha 2026-11-26
```

Para actualizarlo automáticamente cada cinco minutos (ejecutar con el usuario
habitual, desde la carpeta del proyecto):

```bash
bash tools/instalar_resumen_diario.sh
```

El instalador crea `camdetector-resumen.service` y `camdetector-resumen.timer`;
no modifica el servicio de detección ni necesita reiniciarlo. El temporizador
arranca con el sistema y regenera hoy y ayer, para recoger identificaciones y
cierres posteriores a medianoche. Cada archivo se reemplaza de forma atómica:
las ejecuciones no agregan filas duplicadas. Los archivos anteriores se conservan;
para regenerar una fecha anterior a ayer, usar `--fecha AAAA-MM-DD`.

```bash
systemctl list-timers camdetector-resumen.timer --no-pager
journalctl -u camdetector-resumen.service -n 20 --no-pager
cat "logs/resumen_diario/$(TZ=America/Lima date +%F).log"
```

Las filas de personas se asignan al día de su entrada; las alarmas e intentos
faciales se cuentan por su propia fecha. SQLite sigue siendo la fuente: el
archivo refleja los datos guardados al generarlo, no un registro continuo de
presencia. La opción `--zona` permite otra zona IANA y `--carpeta` otra salida.
En Windows, si falta la base de zonas horarias, instalar el paquete `tzdata`.

## Registro diario del rendimiento de la Raspberry

Instalar desde la Raspberry, con el usuario habitual y desde el proyecto:

```bash
bash tools/instalar_monitor_raspberry.sh
```

Instala únicamente `psutil` y el servicio independiente `camdetector-monitor`.
No reinstala PyTorch ni modifica o reinicia la cámara o el resumen de personas.
Se puede volver a ejecutar para actualizar el monitor; arranca con el equipo.

- Cada 10 segundos escribe una muestra en `logs/rendimiento/AAAA-MM-DD.csv`.
- Cada 5 minutos actualiza `logs/rendimiento/AAAA-MM-DD.log` con última lectura,
  media de muestras, mínimos, máximos y la hora de cada extremo. También lo
  guarda al cambiar el día y al detenerse normalmente.
- Las fechas usan `America/Lima`. Al reiniciar, reconstruye las estadísticas
  del día desde el CSV; conserva los archivos de días anteriores.

Mide CPU total, núcleo más ocupado, RAM utilizada y disponible, swap,
temperatura SoC/CPU, frecuencia, carga a 1/5/15 minutos, disco libre y usado,
tiempo desde el arranque, CPU y RAM residente del proceso principal de
CamDetector. RAM utilizada = total menos disponible. Tanto CPU total como
CPU de CamDetector se normalizan: 100 % equivale a toda la capacidad del equipo.

Los picos son **observados**: CPU es la media del intervalo entre muestras;
temperatura y RAM son lecturas puntuales. No permite reconstruir picos
anteriores a instalarlo ni garantiza captar eventos más cortos que el muestreo.
No es una prueba de estrés ni mide tiempos de inferencia de YOLO.

`vcgencmd get_throttled` aporta avisos de bajo voltaje, frecuencia limitada,
throttling y límite térmico suave. El resumen separa los bits activos de los
históricos: estos últimos son desde el arranque, no necesariamente del día.
Si no hay permiso, utilidad o sensor, registra `n/d` en vez de inventar un cero.
Referencia: [utilidades oficiales de Raspberry Pi](https://www.raspberrypi.com/documentation/computers/os.html#vcgencmd).

```bash
systemctl status camdetector-monitor --no-pager
journalctl -u camdetector-monitor -n 20 --no-pager
cat "logs/rendimiento/$(TZ=America/Lima date +%F).log"
tail -n 5 "logs/rendimiento/$(TZ=America/Lima date +%F).csv"
```

Para una lectura manual (con el servicio del monitor detenido), usar
`.venv/bin/python tools/monitor_raspberry.py --una-vez`. Las opciones
`--intervalo`, `--resumen-cada`, `--zona`, `--carpeta` y `--servicio`
permiten ajustar el muestreo, la salida y el proceso observado. En Linux,
un bloqueo impide dos escritores simultáneos sobre la misma carpeta.

## Hallazgos sobre la Vatilon W51-TY (firmware V1.15.29)

- Declara dos temas: `UserAlarm/IVA/HumanShapeDetect` y
  `RuleEngine/CellMotionDetector/Motion`. En la práctica solo envía el segundo,
  para Human Detect y Motion Detect a la vez.
- Con Motion Detect desactivado, mover una silla o un folder no dispara alarma;
  una persona sí.
- Human Detect **no detecta bien a personas de espaldas**; por eso Motion
  Detect queda activo como disparador y YOLO confirma.
- En **zonas oscuras** la cámara no detecta movimiento. La verificación en
  reposo lo compensa en parte (si YOLO alcanza a ver a la persona); revisar
  igualmente el cambio a modo noche/IR o la iluminación.
- Cada detección tiene su Alarm Duration: la duración de la alarma da una pista
  de qué la disparó (≈2 s movimiento, ≥20 s persona).
- Con Motion Detect activo (sensibilidad 80) hubo falsas alarmas sin nadie en
  la sala; YOLO las descartó todas (3 de 3 el 2026-10-06).
- La ventana del lado derecho puede generar falsas alarmas: conviene excluirla
  en **Region** en ambas detecciones.

## Calibración pendiente

| Prueba | Qué medir |
|---|---|
| Persona de frente / lado / espaldas | Alarmas y confirmaciones de YOLO por orientación |
| Persona quieta / sentada | ¿La alarma se mantiene o se corta? ¿El seguimiento la conserva? |
| Dos personas que se cruzan | ¿Se mantienen sus códigos o se intercambian? |
| Persona que se mueve rápido o se agacha | ¿Conserva su código? (antes cambiaba: 3 códigos en 2 min) |
| Persona en la zona oscura | ¿Queda `oculta` y recupera su código al volver a verse? |
| Caminar detrás de un mueble y salir por otro lado | ¿Reaparece con su código (por posición o por apariencia)? |
| Sentarse junto al borde, en la zona oscura | ¿Queda oculta y conserva su código, sin "salió por el borde"? |
| Entrar por el borde (cuerpo parcial → completo) | ¿Un solo código desde la entrada? |
| Entrada mientras ya hay alguien | ¿Se detecta por `movimiento_nuevo` y con qué retraso? |
| Objetos, cortinas, cambios de luz | Falsas alarmas de la cámara y cuántas descarta YOLO |
| Noche con IR y zonas oscuras | Detección, falsas alarmas y trayectorias perdidas |
| Distancia y ángulo | Hasta dónde detecta; personas parciales en el borde |

## Siguientes etapas

1. **Re-ID ligero** (p. ej. OSNet x0.25, pocas huellas por trayectoria) para
   unir apariciones de la misma persona: reentradas y cruces.
2. **Reconocimiento facial** (YuNet + SFace de CameraCaptor) para poner nombre
   a la trayectoria.
3. **Modelo en ONNX sin PyTorch** para bajar la RAM en hardware edge.

## Arquitectura modular

Cada módulo tiene una interfaz fija y se puede mejorar o reemplazar por
dentro sin tocar los demás:

```
 FUENTES (sources)           PERCEPCIÓN                                    SALIDAS
┌──────────────────┐  ┌────────────┐  ┌────────────┐  ┌─────────────┐   ┌────────────────┐
│ camera_events    │─►│ detection  │─►│ tracking   │─►│ identity    │   │ storage        │
│ (alarma ONVIF)   │  │ (YOLO)     │  │ (flujo,    │  │ (color del  │   │ (SQLite)       │
│ camera_config    │  └────────────┘  │  Kalman,   │  │  torso →    │   ├────────────────┤
│ video, snapshot  │        ▲         │  húngaro)  │  │  Re-ID)     │   │ outputs        │
└──────────────────┘        │         └────────────┘  └─────────────┘   │ (foto, --ver)  │
                    ┌───────┴──────────────────────┐  ┌─────────────┐   ├────────────────┤
                    │ analysis: política de YOLO,  │  │ faces       │   │ (futuro: NOC,  │
                    │ veredicto, sesión, reposo    │  │ (próximo)   │   │  voz, luces)   │
                    └──────────────────────────────┘  └─────────────┘   └────────────────┘
                                     node.py une los módulos
```

| Módulo | Interfaz | Implementación actual | Reemplazo previsto |
|---|---|---|---|
| `detection` | `PersonDetector.detect(frame) → FrameResult` | `YoloPersonDetector` (YOLO26n, PyTorch) | ONNX sin PyTorch, NPU |
| `identity` | `AppearanceModel.signature / similarity / blend` | `ColorHistogramAppearance` | Re-ID (p. ej. OSNet) |
| `tracking` | `TrackManager.flow_step / apply_detections` | flujo LK + Kalman + húngaro | — |
| `analysis` | `yolo_reason`, `VerificationTracker`, `AnalysisManager` | reglas actuales | — |
| `faces` | `FaceDetector.detect`, `FaceRecognizer.embed` | YuNet + SFace | SFace int8, modelos más ligeros, NPU |

## Estructura

```
escuchar_alarmas.py          punto de entrada (argumentos, registro, arranque)
instalar.bat / ejecutar.bat  instalación y arranque en Windows
raspberry/                   instalación y servicio en Raspberry Pi / Linux (ver su README)
requirements.txt
claves.example.txt           plantilla de credenciales (claves.txt no se versiona)
src/node.py                  servicio del nodo: une los módulos
src/settings.py              parámetros por cámara (validación y documentación)
src/credentials.py           credenciales de la cámara
src/sources/                 1-2 · entradas
    camera_events.py           suscripción ONVIF e inicio/fin de alarmas
    camera_config.py           lectura, huella y cambios de configuración
    camera_web.py              web de la cámara (solo lectura)
    discovery.py               búsqueda de la cámara por MAC
    video.py                   URL y apertura del RTSP
    snapshot.py                fotograma suelto (foto ONVIF o RTSP)
    hd.py                      fotograma del vídeo HD en ráfaga
src/detection/               3 · detector de personas
    base.py                    interfaz PersonDetector y FrameResult
    yolo.py                    YoloPersonDetector (PyTorch, ONNX o NCNN)
src/tracking/                4 · seguimiento clásico
    geometry.py, flow.py, kalman.py, gate.py, assignment.py, manager.py
src/identity/                5 · identidad corporal
    base.py                    interfaz AppearanceModel
    color.py                   histograma de color del torso
src/faces/                   6-7 · rostro
    base.py                    interfaces FaceDetector / FaceRecognizer
    yunet.py, sface.py         YuNet (cara) y SFace (huella)
    quality.py                 franja de la cabeza y calidad de la cara
    gallery.py                 galería con varias huellas por persona
    engine.py                  un intento: franja → YuNet → calidad → SFace
    models.py                  descarga y verificación de los modelos
src/analysis/                8 · decisiones
    policy.py                  cuándo y por qué ejecutar YOLO (salvaguardas)
    verdict.py                 veredicto de cada alarma
    session.py                 sesión de análisis por cámara
    idle.py                    verificación periódica en reposo
    face_policy.py             cuándo intentar el rostro y cómo decidir
    face_worker.py             trabajador del rostro (ráfagas HD)
src/storage/                 9 · base SQLite del nodo
src/outputs/                 12 · salidas
    annotate.py                cajas sobre las fotos
    viewer.py                  ventana --ver
tools/resumen.py             resumen de la base para calibrar
tools/parametros.py          parámetros efectivos por cámara
tools/exportar_yolo.py       exporta YOLO a ONNX/NCNN y lo valida contra PyTorch
tools/rendimiento.py         prueba de rendimiento del equipo con la cámara real
tools/galeria.py             enrolar personas desde la cámara y revisar la galería
tools/sondear_eventos.py     diagnóstico de la cámara
config/camdetector.example.toml   plantilla de parámetros por cámara
docs/                        parámetros, plan del rostro y calibraciones
tests/                       pruebas: python -m unittest discover -s tests -t .
data/ logs/ capturas/ models/   datos locales (no se versionan)
```

YOLO (Ultralytics) se distribuye bajo AGPL-3.0: revisar la licencia antes de
un uso comercial.
