# Pitido de reconocimiento en el altavoz de la cámara

El aviso se emite cuando el reconocimiento confirma una identidad. No se
emite por movimiento, detección YOLO, candidato pendiente ni rostro desconocido.
No usa voz, TTS, micrófono del Raspberry ni un servicio externo.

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
El tono es de 880 Hz, amplitud digital configurable (35 % por defecto, antes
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
duracion_s = 0.2
amplitud = 0.35
espera_s = 30.0
```

Reiniciar `camdetector` después de cambiarlo. Por defecto está desactivado.
Usa la ruta `rostro.hd_ruta`, las credenciales locales y el puerto RTSP 554.
Solo se admite retorno PCMU mono a 8 kHz sobre TCP. Una cámara sin esa capacidad
registra un fallo de envío y mantiene el reconocimiento funcionando.

Un trabajador separado tiene cola máxima de cuatro avisos. La pausa de 30 s
es por identidad y cámara, aunque se cree otra trayectoria; entre dos tonos
de la misma cámara hay al menos dos segundos. Una reverificación del mismo
nombre que no cambie la identidad no genera otro evento ni otro sonido.
El reconocimiento y YOLO no esperan al altavoz ni reintentan tonos en bucle.

```bash
cd ~/EdgeSecurityCam
.venv/bin/python tools/pitido.py --camera 192.168.100.109
.venv/bin/python tools/pitido.py --camera 192.168.100.109 --amplitud 0.35
journalctl -u camdetector -f --grep='pitido| = '
```

El comando manual envía un solo tono aunque el aviso automático esté
desactivado, y no aplica la pausa por identidad. Para desactivar el automático,
poner `activo=false` y reiniciar el servicio.
`--amplitud` permite probar sin editar el TOML; el rango admitido es 0.05–0.8.
Cambiar la amplitud no añade paquetes ni prolonga el aviso.

## Prueba de reconocimiento con escena vacía

1. Dejar la imagen físicamente sin personas y esperar el cierre natural de
   sesión (`resumen de sesión` en el journal). Una trayectoria oculta puede
   conservarse hasta 120 s; por el borde la espera suele ser de 10 s.
2. Entrar una sola persona, manteniendo el rostro visible y de frente unos
   segundos. Registrar entrada real, inicio de trayectoria y confirmación.
3. El pitido indica que se confirmó el nombre, no solo que YOLO vio una persona.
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
