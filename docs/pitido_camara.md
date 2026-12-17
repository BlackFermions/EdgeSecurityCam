# Audio de reconocimiento en el altavoz de la cámara

El aviso se emite cuando el reconocimiento confirma una identidad. No se
emite por movimiento, detección YOLO, candidato pendiente ni rostro desconocido.
Desde el 17-12-2026 reproduce el WAV fijo **«Persona autorizada»** en lugar
del pitido. La voz española se preparó una vez en Windows (Microsoft Helena
Desktop). La Raspberry solo reproduce el archivo; no ejecuta TTS ni usa
servicios externos, micrófono o modelos de voz. El modo `pitido` conserva el tono.

El WAV incluido, `assets/audio/persona_autorizada.wav`, dura 1.26575 s y tiene
unos 20 KB: PCM16 mono a 8 kHz. Su texto, voz, duración y SHA-256 constan en
el JSON adyacente. Puede regenerarse en un Windows con voz española mediante
`python tools/preparar_audio_autorizada.py`; esto no es necesario para instalar
ni ejecutar CamDetector en la Raspberry.

## Cámara y protocolo comprobados

Vatilon W51-TY, firmware V1.15.29-20250108, nodo piloto 192.168.100.109.
El DESCRIBE RTSP con `Require: www.onvif.org/ver20/backchannel` anuncia
`audio, sendonly, PCMU/8000`, control `audioback`. La prueba del 15-12-2026
completó autenticación Digest, SETUP, PLAY, envío de 20 paquetes RTP/TCP y
TEARDOWN. El usuario confirmó que se escuchó durante la prueba de las
14:54 del 15-12-2026, aunque bajo con la amplitud inicial. Las consultas AudioOutputs ONVIF devuelven vacío
en este firmware: se usa directamente el canal RTSP que sí anuncia.

No se cambian alarmas internas, volumen persistente, luces ni ajustes de
detección de la cámara. Se abre una conexión de audio independiente del vídeo.
La voz usa un pico digital de 0.70 por defecto y 0.1 s de silencio a cada lado;
el envío completo son 74 paquetes RTP/PCMU (1.48 s, incluido el relleno final).
Se confirma físicamente la inteligibilidad junto a la cámara: un envío correcto
no demuestra que se haya oído. La espera por identidad sigue siendo de 30 s.

El tono opcional es de 880 Hz, amplitud digital configurable (35 % por defecto, antes
12 % fijo), con rampas de inicio y fin, 0.2 s de tono y 0.1 s de silencio a
cada lado. No hay un bucle de sirena. La amplitud de la señal es unas 2.9
veces la anterior; esto no significa 2.9 veces de volumen percibido. Hay que
volver a confirmar la audibilidad del ajuste junto a la cámara.

Referencia del protocolo: [ONVIF Streaming, sección 5.3](https://www.onvif.org/specs/stream/ONVIF-Streaming-Spec.pdf).

## Activar por cámara

En `config/camdetector.toml`:

```toml
[camaras."192.168.100.109".pitido]
activo = true
modo = "voz"
archivo = "assets/audio/persona_autorizada.wav"
voz_amplitud = 0.70
duracion_s = 0.2
amplitud = 0.35
espera_s = 30.0
```

Reiniciar `camdetector` después de cambiarlo. Por defecto está desactivado.
Cuando está activado, el modo por defecto es `voz`. Se mantiene el nombre
de sección `[pitido]` por compatibilidad con la configuración instalada.
`duracion_s` y `amplitud` solo afectan al modo `pitido`; `voz_amplitud` afecta
a la voz. La ruta del WAV es relativa al proyecto, no al directorio de trabajo.
Usa la ruta `rostro.hd_ruta`, las credenciales locales y el puerto RTSP 554.
Solo se admite retorno PCMU mono a 8 kHz sobre TCP. Una cámara sin esa capacidad
registra un fallo de envío y mantiene el reconocimiento funcionando. Un WAV
ausente o inválido también se registra como fallo del aviso; no modifica la
identidad ni reproduce un tono de sustitución silenciosamente.

Un trabajador separado tiene cola máxima de cuatro avisos. La pausa de 30 s
es por identidad y cámara, aunque se cree otra trayectoria; entre dos avisos
de la misma cámara hay al menos dos segundos. Una reverificación del mismo
nombre que no cambie la identidad no genera otro evento ni otro sonido.
El reconocimiento y YOLO no esperan al altavoz ni reintentan avisos en bucle.
Solo se acepta WAV PCM16 mono a 8 kHz de hasta 4 s y 256 KiB; la lectura y
conversión a PCMU están acotadas y ocurren en el trabajador de avisos. No se
retienen listas de audios ni se abre un motor de síntesis. La conexión RTSP
tiene timeout de apertura de 2 s y una sesión de envío de hasta 8 s. Al cerrar,
se cancela la reproducción pendiente y se liberan conexión y archivo.

```bash
cd ~/EdgeSecurityCam
.venv/bin/python tools/audio_camara.py --camera 192.168.100.109
# Prueba explícita del tono anterior:
.venv/bin/python tools/pitido.py --camera 192.168.100.109
.venv/bin/python tools/pitido.py --camera 192.168.100.109 --amplitud 0.35
journalctl -u camdetector -f --grep='audio|voz|pitido| = '
```

El comando manual envía un solo aviso aunque el aviso automático esté
desactivado, y no aplica la pausa por identidad. Para desactivar el automático,
poner `activo=false` y reiniciar el servicio.
`--amplitud` permite probar sin editar el TOML; el rango admitido es 0.05–0.8.
Cambiar la amplitud no añade paquetes ni prolonga el aviso.
Para probar la voz con otro pico, usar `tools/audio_camara.py --camera IP
--amplitud 0.70`. El comando del tono y el comando de voz son independientes
del modo automático. Para recuperar el tono automático, poner `modo="pitido"`
y reiniciar.

## Prueba de reconocimiento con escena vacía

1. Dejar la imagen físicamente sin personas y esperar el cierre natural de
   sesión (`resumen de sesión` en el journal). Una trayectoria oculta puede
   conservarse hasta 120 s; por el borde la espera suele ser de 10 s.
2. Entrar una sola persona, manteniendo el rostro visible y de frente unos
   segundos. Registrar entrada real, inicio de trayectoria y confirmación.
3. La frase indica que se confirmó el nombre, no solo que YOLO vio una persona.
4. Salir y esperar el cierre. Respetar al menos 30 s desde el aviso anterior
   para repetir un tono automático de la misma persona.

El cierre por límite de 900 s no demuestra que la escena haya quedado vacía.
Varias trayectorias tampoco equivalen a varias personas físicas. Verificar
visualmente estas condiciones antes de comparar latencia o precisión.

## Respaldo y reversión

La revisión previa al pitido es `74016b8`, conservada en la etiqueta
`backup/raspinstall-pre-pitido-20261215`. La copia original anterior a las
mejoras faciales, `c52b3ec`, también se conserva.

El despliegue guarda el TOML previo al pitido. Para volver al código 74016b8,
restaurar también ese TOML: el código anterior no conoce el grupo `[pitido]`.
Conservar las bases de datos actuales al revertir; no se cambia su esquema.

La versión previa a la voz fija es `517c565`, conservada en
`backup/raspinstall-pre-voz-20261217`. El despliegue de voz usa los nuevos
valores por defecto y conserva el TOML local. Si después se escriben claves
como `modo`, `archivo` o `voz_amplitud`, restaurar el TOML del respaldo al
revertir a `517c565`, que no conoce esas claves. La voz no cambia los modelos,
la galería, los umbrales, el flujo facial ni el transporte al NOC.
