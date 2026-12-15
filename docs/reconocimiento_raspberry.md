# Reconocimiento facial: revisión del 15 de diciembre de 2026

Esta revisión mantiene YuNet, SFace y la galería existente. No cambia los
umbrales de similitud (`umbral=0.45`, `umbral_seguro=0.60`, margen `0.08`).
No instala dependencias ni modifica el esquema SQLite v4 ni el transporte NOC.

## Adquisición inicial rápida

En la prueba del 15-12 a las 14:25:47, la trayectoria de Diego se confirmó
a los 6.376 s: primer resultado `sin_cara` a los 1.710 s, pausa de 3 s y
segundo resultado `coincide` (0.6883). El pitido se envió después de confirmar.
La entrada física puede preceder a la creación de la trayectoria.

Ahora, durante los primeros `arranque_rapido_s=8` segundos de una trayectoria
pendiente, la pausa tras cada resultado se limita a `espera_inicial_s=0.25` s.
La captura/selección HD y el reconocimiento se suman a esa pausa: no son
cuatro reconocimientos por segundo. Se mantiene una sola solicitud en vuelo
por trayectoria, las colas acotadas y el presupuesto SFace por cámara.

La ventana empieza al observar por primera vez la trayectoria en la sesión;
los fallos no la renuevan. Al terminar, vuelve la espera progresiva acumulada
(hasta 30 s). Las recuperaciones tienen su propia ventana acotada, descrita
abajo. Fuera de esas ventanas, una identidad decidida conserva su
reverificación periódica. No se mantiene abierto el HD entre ráfagas.

Esto elimina 2.75 s de espera programada entre los dos intentos de esa
prueba, si ambos hubieran tenido los mismos resultados y duraciones. No
demuestra todavía una latencia real menor: cambiar el instante de captura
cambia las imágenes. Repetir una prueba con hora de entrada conocida.
Los filtros, el umbral 0.45, la vía segura 0.60 y los votos no cambian.

Puede aumentar el uso de CPU al entrar personas o aparecer trayectorias
nuevas falsas. La ventana es breve por trayectoria, no un límite global
de CPU si hay entradas continuas. Comparar el monitor con actividad similar.
Para desactivar este ajuste, poner `arranque_rapido_s=0` en `[camaras."IP".rostro]`
y reiniciar. La versión previa es `a338597`, conservada en
`backup/raspinstall-pre-rapido-20261215`; no cambia el TOML local ni el esquema
de las bases al instalar o revertir este ajuste.

## Trayectorias recuperadas

La prueba de las 14:54:22 confirmó Diego (0.7545) en una trayectoria creada
a las 14:47:48, recuperada por posición a las 14:54:08. La versión `3a9c607`
solo aceleraba los primeros ocho segundos desde la creación: no se activó
el modo rápido para esa trayectoria antigua. Esto impide usar su hora de
creación como si fuese la entrada física de Diego.

Una recuperación por posición, continuidad o apariencia ahora puede abrir
una ventana facial de `arranque_rapido_s=8` s, con pausa de 0.25 s tras cada
resultado. Se aplica también si la trayectoria estaba marcada desconocida
o identificada. La posición corporal no confirma el nombre: se invalidan
los votos y resultados de generaciones anteriores y se exigen coincidencias
faciales nuevas con los mismos umbrales. La identidad histórica se conserva
durante la reverificación; no prueba que la persona recuperada sea la misma.

Los inicios de ventanas de recuperación de una misma trayectoria se separan
al menos `recuperacion_pausa_s=30` s (y nunca menos que la duración de la
ventana). Recuperaciones repetidas siguen invalidando la evidencia anterior,
pero no prolongan la ventana ni adelantan la siguiente. Así, una trayectoria
que se pierde continuamente no mantiene un modo rápido permanente. Los
intentos en curso siguen acotados por las colas, generación y presupuesto
existentes. Varias trayectorias o entradas continuas pueden elevar la CPU.

Al confirmar o reconfirmar un nombre se cierra la ventana de recuperación.
Reconfirmar el mismo nombre no genera otro evento de identificación ni otro
pitido. Fuera de la ventana vuelve la política habitual. El journal muestra
`búsqueda facial rápida reactivada` con el código de trayectoria.

Este ajuste cubre la decisión facial al recuperar un cuerpo. No reemplaza
el algoritmo geométrico de asociación ni demuestra que ya estén resueltos
los recortes mal situados. Validar de nuevo entrada física, trayectoria,
captura, nombre y sonido. Respaldo previo: `3a9c607`, etiqueta
`backup/raspinstall-pre-recuperacion-20261215`.

## Captura y decisión

1. YOLO y el flujo óptico mantienen la posición de cada trayectoria.
2. El trabajador abre el HD bajo demanda y examina hasta tres fotogramas,
   durante una ventana de 0.4 s desde el primero recibido. La apertura tiene
   timeout de 3 s y cada lectura de 1.5 s; la ventana no incluye bloqueos de red.
3. Busca en la franja de cabeza. Si no encuentra cara, amplía una sola vez
   hacia abajo hasta el 55 % superior de la persona, manteniendo el ancho.
   Dos caras son ambiguas: no se elige una arbitrariamente. La ampliación
   para completar una barbilla también rechaza si aparecen dos caras.
4. Conserva solo el mejor recorte por trayectoria: primero una cara que pase
   todos los filtros; después frontalidad, nitidez y tamaño. No conserva una
   lista de fotogramas HD ni ejecuta SFace para cada fotograma.
5. SFace compara una vez por trayectoria y ráfaga. Los tres fotogramas NO
   cuentan como tres votos. Se aplica el presupuesto antes de cada SFace,
   incluso con varias personas o un presupuesto inferior a uno por segundo.
6. Dos coincidencias consecutivas del mismo nombre, dentro de 20 s,
   confirman. Una coincidencia de al menos 0.60 mantiene la vía rápida.
   Sin cara/calidad no son votos negativos. Una comparación válida sin
   coincidencia, un candidato distinto o una recuperación invalidan los votos.

Se corrige además el desplazamiento de las filas YuNet: solo se desplazan
`x`, `y` y los cinco puntos, nunca ancho ni alto. La frontalidad se calcula
sobre la línea de los ojos para que una inclinación de cabeza en la imagen
no se confunda por sí sola con un giro de perfil. Sigue siendo una heurística
de simetría, no una estimación 3D de pose.

Las cajas se actualizan también entre inferencias YOLO. Se descartan muestras
con antigüedad local superior a 1 s y resultados de una revisión anterior a
una recuperación. La identidad histórica ya confirmada se conserva durante
la reverificación; una reaparición no vuelve a emitirla como confirmación nueva.
La antigüedad local NO mide el instante de exposición ni el desfase interno
entre los dos RTSP: eso requiere timestamps sincronizados de la cámara.

## Memoria, consumo y diagnóstico

Las solicitudes, los resultados y los candidatos tienen límite por cámara
(`pendientes_max=16`). Los candidatos guardan recortes independientes, no
vistas que retengan un HD completo. Las capturas se liberan al terminar,
fallar o detenerse. El modelo sigue compartido y protegido entre trabajadores.

Examinar más imágenes puede subir el coste de YuNet/decodificación. Esta
revisión no demuestra por sí sola que desaparezca el crecimiento de RSS;
los asignadores de las bibliotecas todavía pueden reservar memoria. Comparar
periodos equivalentes de actividad y anotar cambios de PID al reiniciar.

Al finalizar cada sesión aparece `selección facial:` en el journal:
fotogramas HD, búsquedas ampliadas, descartes por antigüedad, fallos HD y
máximo desfase local observado entre caja y HD. Búsquedas y descartes cuentan
por persona/fotograma; no son identidades ni ráfagas adicionales.

`ms_hd` en SQLite pasa a representar el tiempo de captura/selección de la
ráfaga compartida. `ms_rostro` corresponde al candidato elegido más su SFace;
no suma el coste de todos los candidatos descartados. Para el coste total,
usar los registros de CPU del monitor.

Si `guardar_recortes=true`, los nuevos intentos sin cara guardan también la
zona buscada para poder revisar por qué fallaron. Tienen la misma retención
configurada de siete días. Los intentos antiguos sin recorte no se reconstruyen.

```bash
journalctl -u camdetector --since '10 minutes ago' --no-pager --grep='rostro|selección facial| = '
```

## Evaluar sin añadir fotos a la galería

```bash
.venv/bin/python tools/evaluar_rostro.py --camera 192.168.100.109
.venv/bin/python tools/evaluar_rostro.py --camera 192.168.100.109 --desde 2026-12-15T18:40:00+00:00 --exportar logs/revision_rostro.csv
```

El CSV se crea sin sobrescribir archivos. Revisar el recorte y la identidad
real de cada muestra: escribir el nombre exacto en `real`, `DESCONOCIDO` para
alguien fuera de la galería, o dejar vacío si no puede verificarse. No copiar
automáticamente el candidato del modelo como si fuese la verdad.

```bash
.venv/bin/python tools/evaluar_rostro.py --evaluar logs/revision_rostro.csv --umbral 0.45 --margen 0.08 --seguro 0.60
```

Esto evalúa aceptación de nombres por intento etiquetado que llegó a SFace.
No simula votos/seguimiento, ni mide precisión de personas únicas, ni permite
concluir cómo se habrían comportado caras que los filtros rechazaron.
Las capturas son un conjunto de evaluación: no se agregan a la galería.
Comparar ensayos separados de conocidos y desconocidos, con movimiento,
inclinación, oclusión y cambios de iluminación, antes de ajustar umbrales.

## Volver a la versión anterior

Referencia Git: `backup/raspinstall-pre-rostro-20261215`, commit `c52b3ec`.
Además, en el nodo piloto se guardó una copia de código, modelos, galería,
configuración local, unidades y backups SQLite consistentes en:

`/home/stpingenieria/backups/camdetector/pre-mejoras-rostro-20261215-133142-c52b3ec/`

Para volver al código anterior sin perder los registros nuevos:

```bash
cd ~/EdgeSecurityCam
sudo systemctl stop camdetector
git switch --detach backup/raspinstall-pre-rostro-20261215
sudo systemctl start camdetector
```

Se conserva la base actual: no hace falta restaurar datos históricos para
revertir código. Para retomar la revisión nueva, detener CamDetector,
`git switch RaspInstall` y arrancarlo de nuevo. La configuración local no se
sobrescribe durante el despliegue ni necesita nuevos valores explícitos.
