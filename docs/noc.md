# Integración de pruebas con el NOC

Esta etapa permite observar alarmas reales y preparar propuestas SIA-DCS
localmente. **`tools/noc.py` no envía alarmas a la central.**
El cliente MQTT opcional solo se suscribe. CamDetector y EmisorNodo siguen
funcionando con sus servicios actuales. No hay que reiniciarlos ni reinstalar
sus dependencias.

La herramienta separada `tools/noc_prueba.py` sí envía una señal real y puntual
de test RP, verifica su ACK y comprueba su aparición en la API. Se describe
abajo. Para conectar automáticamente las detecciones y los resultados faciales,
usar el servicio independiente `tools/noc_enviar.py` descrito a continuación.

## Envío automático de alarmas y reconocimiento facial

El piloto conecta la cámara **192.168.100.109** con el receptor TCP
**57.165.34.9:5000**, cuenta provisional **0001**, **zona 010**, partición
**0010**, R0/L0. Todas las señales se clasifican como **RP / TEST / OK**;
la web puede mostrar la zona como **10**, sin ceros iniciales.

```text
CamDetector -> SQLite (solo lectura) -> cola NOC propia -> SIA TCP -> receptor
                    |
                    +-> EmisorNodo -> MQTT (servicio existente)
```

Se envía una señal por alarma con veredicto `confirmada`. El reconocimiento
puede terminar después: cuando una trayectoria asociada a esa alarma alcanza
`identificada` o `desconocida`, se envía una actualización con la misma
referencia `A=`. El vínculo procede de `persona_track.alarma_id`, no de la
proximidad de las horas ni del candidato más parecido. Una trayectoria sin
ese vínculo no genera una actualización facial en este piloto.

Ejemplo de los textos adicionales conservados en `raw_event`:

```text
piloto-02 A=123456abcdef PERSONA R=pendiente
piloto-02 A=123456abcdef P=1234abcd R=I N=Brayan S=0.63
```

`R=I` significa identidad confirmada por CamDetector; `R=D`, desconocida.
`S=` es la similitud facial, no una probabilidad. `P=` distingue trayectorias
dentro de una alarma. Un rostro pendiente o un candidato que aún no reúne
los votos necesarios **no se envía como nombre confirmado ni como desconocido**.
Cambios de similitud sin cambio de identidad no generan otra señal. Una
alarma puede tener varias trayectorias de la misma persona física; este
adaptador conserva esas asociaciones y no corrige la fragmentación del tracker.

La API actual guarda estos datos en el texto de la trama: **no ofrece campos
estructurados de nombre o estado facial**. Los nombres se transliteran a ASCII
y pueden abreviarse para respetar los 80 caracteres del texto; el registro
local conserva el nombre completo y los identificadores de origen. No se
transmiten imágenes ni la galería.

### Instalar en la Raspberry

Desde la sesión SSH habitual, sin `sudo` delante de `bash`:

```bash
cd ~/EdgeSecurityCam
git pull --ff-only origin RaspInstall
bash tools/instalar_noc_envio.sh
```

El instalador copia `config/noc_envio.example.toml` como
`config/noc_envio.toml` si no existe, comprueba la base y crea el servicio
**camdetector-noc.service**, habilitado al arrancar. Pide la contraseña de sudo
para registrar ese servicio. No instala paquetes ni reinicia CamDetector o
EmisorNodo. La configuración real queda ignorada por Git.

**La primera activación omite las alarmas ya confirmadas del historial**.
Desde entonces recupera cambios durante interrupciones del servicio y conserva
entregas pendientes tras reinicios. No borrar `data/noc_envio.sqlite` si se
quiere conservar ese punto de inicio y la cola.

```bash
journalctl -u camdetector-noc -f -n 15 --no-pager
.venv/bin/python tools/noc_enviar.py --estado
tail -n 10 "logs/noc/envio/$(TZ=America/Lima date +%F).jsonl"
```

Ctrl+C termina el seguimiento del diario, no el servicio. Para detener los
envíos: `sudo systemctl stop camdetector-noc`.

### Entrega, recuperación y límites

- Consulta SQLite cada dos segundos, sin cargar modelos de IA. No cambia la
  base de CamDetector ni sus marcas `enviado`/`sync_enviado`. El consumo añadido
  debe medirse en la Raspberry; no se ha medido allí durante el desarrollo.
- La cola propia `data/noc_envio.sqlite` guarda secuencia, contenido, intentos,
  trama y ACK. Los registros diarios de intentos se añaden en
  `logs/noc/envio/AAAA-MM-DD.jsonl`, usando la fecha de Perú.
- Se comprueban CRC, longitud, cuenta y secuencia del ACK. Una actualización
  facial espera el ACK de su alarma. `confirmado_sia=true` acredita ese acuse,
  no una consulta posterior a la API; el servicio no consulta HTTP por evento.
- Los fallos de red se reintentan a los 5, 10, 20… segundos hasta un máximo de
  300 segundos entre intentos. Se conserva la secuencia y el contenido lógico;
  se actualiza la hora UTC de la trama al reintentar. Un ACK perdido o una
  interrupción después de la recepción puede producir una repetición en el
  NOC: la entrega no garantiza unicidad en el receptor. La referencia `A=`
  permite relacionar esos registros.
- NAK, DUH y ACK inválidos dejan la entrega como `rechazada`, con su motivo,
  sin repetirla automáticamente. Después de resolver el motivo:
  `.venv/bin/python tools/noc_enviar.py --reintentar-rechazadas`.
- El perfil guarda una cámara por zona. Cambiar cuenta, zona, origen o receptor
  exige otra ruta de cola para evitar enviar pendientes al destino equivocado.
  Un cambio de instancia de CamDetector también se detiene con error visible.
- No hay BA, restauración BR ni supervisión periódica NULL automática. La
  política operativa y las asignaciones definitivas siguen pendientes del NOC.

Comprobación sin enviar: `.venv/bin/python tools/noc_enviar.py --comprobar`.
La exclusión de proceso evita dos emisores simultáneos sobre la misma cola.

La prueba controlada desde PC del 1 de diciembre verificó dos RP sintéticos:
alarma pendiente y posterior identidad `PRUEBA FACIAL`, con la misma referencia,
ACK válido y ambos visibles como TEST/OK en zona 10. Evidencia:
[noc_envio_prueba_2026-12-01.json](noc_envio_prueba_2026-12-01.json).
Esto valida el recorrido del adaptador al receptor; queda comprobar el servicio
con detecciones reales una vez instalado en la Raspberry.

## Situación comprobada el 1 de diciembre de 2026

- EmisorNodo publica por MQTT v5 con TLS en el broker configurado. Las filas
  `enviado` se marcan tras PUBACK del broker; no son acuses de la aplicación NOC.
- Su contrato de veredictos es `noc/v1/<nodo>/evento/veredicto`, con `v=1`,
  `nodo`, `instancia`, `tipo`, `ocurrido_en` y `datos`. La alarma de origen está
  en `datos.alarma_id`; `datos.veredicto` puede ser `confirmada`, `descartada`, etc.
- La web facilitada `http://57.165.34.9:8000/` muestra las señales del receptor.
  Su OpenAPI expone GET `/api/health`, GET `/api/events` y DELETE `/api/events`.
  No documenta POST de alarmas. DELETE borra el historial y no forma parte de
  estas pruebas.
- `/api/health` anunciaba un receptor en puerto 5000, cuenta `0001`, sin cifrado
  SIA. Esto no acredita TCP/UDP, acceso externo, una cuenta asignada a nuestra
  Raspberry ni interoperabilidad. La prueba TCP posterior, descrita abajo,
  sí verificó ACK y aparición en la API usando parámetros provisionales.

Una posible arquitectura centralizada posterior es:

```text
CamDetector -> SQLite -> EmisorNodo -> broker MQTT -> adaptador SIA -> receptor NOC
                                          |
                                    observador MQTT

Observación local disponible sin acceso al broker (sin envío):
SQLite (solo lectura) -> observador local -> registro y propuesta SIA
```

## Prueba completamente local

Desde `~/EdgeSecurityCam`, con Python 3.11 o posterior:

```bash
.venv/bin/python tools/noc.py demo
```

Usa ejemplos sintéticos del contrato MQTT real. Debe registrar una propuesta,
detectar una repetición e ignorar tres mensajes (inicio de movimiento, veredicto
descartado y rostro). Usa **cuenta ficticia 9999 y zona ficticia 001**, únicamente
en la demo. No son asignaciones del NOC. Una segunda ejecución con la misma base
de demo reconocerá también la propuesta anterior como duplicada.

La demo guarda su estado en `data/noc_demo.sqlite` y sus registros diarios en
`logs/noc/demo/AAAA-MM-DD.jsonl`. Cada registro declara `modo=simulacion` y
`enviado_al_noc=false`. La fecha del archivo es el día de observación en Perú;
las horas ISO y la fecha dentro de la trama usan UTC. En Windows se utiliza
`.venv\Scripts\python.exe`; si no hay base de zonas horarias, instalar `tzdata`
en ese entorno. No hace falta ningún paquete MQTT para esta prueba.

## Revisar alarmas reales de la Raspberry

```bash
.venv/bin/python tools/noc.py observar --una-vez --ultimas 10
```

Revisa las diez filas de alarma más recientemente actualizadas. Solo los
veredictos confirmados generan propuestas. Para seguir cambios nuevos:

```bash
.venv/bin/python tools/noc.py observar
```

Consulta cada dos segundos, desde la hora de arranque del observador, con un
solapamiento de dos segundos para releer cambios recientes. Ctrl+C termina solo
el observador. No es un nuevo servicio de envío: al cerrarlo no observa ese
intervalo; el EmisorNodo original mantiene su propia cola y funcionamiento.
Para revisar un período anterior explícitamente:

```bash
.venv/bin/python tools/noc.py observar --una-vez --ultimas 100 --desde 2026-12-01T00:00:00-05:00
```

La fuente se abre con SQLite `mode=ro` y una instantánea de lectura. El
observador escribe exclusivamente su propio estado y sus registros. No cambia
`enviado`, `sync_enviado`, la configuración o los servicios de CamDetector.
El consumo añadido no se ha medido en la Pi; este modo es para sesiones de
prueba. No carga YOLO, OpenCV ni los modelos faciales.

Los registros reales se guardan en `data/noc_simulacion.sqlite` y
`logs/noc/observacion/AAAA-MM-DD.jsonl`. Para consultar el archivo de hoy:

```bash
tail -n 10 "logs/noc/observacion/$(TZ=America/Lima date +%F).jsonl"
```

La base propia es el registro durable. Los JSONL son vistas regenerables:

```bash
.venv/bin/python tools/noc.py exportar --fecha 2026-12-01
```

Esto recupera la vista incluso si el proceso se interrumpió después de guardar
la propuesta y antes de escribir el archivo diario.

## Cuenta y zonas

El archivo real opcional es `config/noc.toml` (ignorado por Git). Si no existe,
se usa `config/noc.example.toml`. La plantilla usa la zona de prueba **010**
y partición **0010** elegidas por el usuario; deja la cuenta vacía. El registro
resultante será `pendiente_config`, sin trama. El observador no utiliza por
defecto la cuenta 0001 del receptor. La herramienta de prueba real sí usa
esa cuenta provisional de laboratorio.

Cuando exista una asignación se puede copiar la plantilla y editarla. La
herramienta seguirá siendo exclusivamente de simulación aun con esos datos.
Una propuesta pendiente puede completarse al releer esa misma alarma con la
configuración nueva; conserva su día de observación original. Una propuesta
ya simulada no se vuelve a generar por cambios de configuración.

El código `BA` es una propuesta de laboratorio, no una decisión de armar o
disparar alarmas de intrusión ante cualquier presencia. La política operativa
debe acordarse con el NOC antes de transmitir.

## Deduplicación y alcance del observador de simulación

- Se usa `(nodo, instancia, alarma_id)` como identidad, no el ID de publicación
  ni la etiqueta `Persona N`. Las repeticiones MQTT, actualizaciones de una misma
  alarma y reinicios del observador no crean propuestas nuevas.
- Se aceptan solo veredictos `confirmada` del nodo y contrato configurados.
  Movimiento sin veredicto, descartes, filas de sincronización y eventos faciales
  no producen una alarma SIA.
- No se copian nombres, fotos, recortes ni la galería al registro del adaptador.
- Las tramas de laboratorio usan ASCII, secuencia persistente 0001–9999,
  CRC-16/ARC, longitud del cuerpo y timestamp UTC. La zona se codifica después
  del código (por ejemplo BA003); la partición `ri0001` es otro dato.
- El observador `tools/noc.py` no tiene envío SIA TCP/UDP, cifrado AES, comprobación de ACK, reintentos de entrega,
  supervisión NULL ni restauraciones automáticas en esta etapa. El parser de
  laboratorio comprueba delimitadores, longitud y CRC; no es un receptor SIA completo.
- El fin de Motion Detect no demuestra que hayan salido todas las personas;
  no se convierte automáticamente a una restauración BR.
- Una simulación no confirma compatibilidad ni cumplimiento completo de DC-09.

## Entrada MQTT opcional

Necesita un certificado con permiso de suscripción al canal del nodo. No se
debe dar por supuesto que el certificado emisor permita lectura. Configurar
`[mqtt]` en `config/noc.toml` con broker, puerto y rutas de CA, certificado y
clave. Las rutas relativas se resuelven desde la raíz del proyecto.

```bash
.venv/bin/python -m pip install -r tools/requirements-noc-mqtt.txt
.venv/bin/python tools/noc.py mqtt
```

El observador usa un client ID aleatorio propio, distinto de `piloto-02`,
verifica TLS y comprueba la concesión de la suscripción. Se suscribe únicamente
a `noc/v1/piloto-02/evento/veredicto`. Ignora mensajes retained. No publica
mensajes, ni cambia el destino o el certificado del EmisorNodo. Si se pierde
la conexión o no puede seguir el ritmo, termina con un error visible; no es un
consumidor durable para producción. El reenvío histórico y la recuperación de
desconexiones del futuro adaptador de entrega requieren su propia implementación.

También acepta un archivo JSONL de mensajes con `topic` y `payload`:

```bash
.venv/bin/python tools/noc.py jsonl tests/fixtures/noc_eventos.jsonl
```

## Validaciones y pendientes de integración

```bash
.venv/bin/python -m unittest tests.test_noc tests.test_noc_transport tests.test_noc_delivery
```

Las pruebas cubren un vector independiente de CRC-16/ARC, una trama ACK pública,
zonas y UTC, validación de entradas, persistencia de deduplicación, cuenta/zona
pendientes, lectura SQLite y preservación de las marcas del emisor. Las pruebas
de suscripción utilizan un cliente simulado, sin conectarse a la central.
Las pruebas de entrega cubren el arranque sin historial, correlación facial,
candidatos pendientes, cambios de identidad, reintentos persistentes, orden de
acuse, rechazo visible, exclusión de emisor y preservación de la base fuente.

Referencias de formato: [SIA DC-09](https://www.securityindustry.org/industry-standards/dc-09-2026/),
[documento DC-09-2021 de SIA, copia publicada](https://tecnologiasegura.co/wp-content/uploads/2024/03/SIA.pdf),
[vector ACK de Swissdotnet](https://github.com/Swissdotnet/sia-dc-09-library/blob/main/sia-dc-09-parsing/src/test/java/ch/swissdotnet/siadc09/tests/SerializationStandardTest.java).
El encoder es una implementación propia; no incorpora código de esa biblioteca.

El piloto automático ya implementa transporte TCP, acuses y reintentos usando
la fuente SQLite. Para uso operativo quedan por acordar cuenta, zonas y
particiones definitivas, política de activación/restauración, seguridad y
control de duplicados del receptor. Una migración del adaptador al broker
central también necesita permisos de lectura MQTT. La API HTTP y sus permisos
requieren definición para uso operativo.

## Prueba real de conexión SIA (1 de diciembre de 2026)

Se probó contra el receptor facilitado, con autorización de pruebas. Desde la
PC se obtuvo un ACK válido y una señal visible como **TEST / OK** en la API.
La evidencia está en [noc_prueba_2026-12-01.json](noc_prueba_2026-12-01.json).

| Parámetro provisional | Valor probado |
|---|---|
| Destino | 57.165.34.9:5000 |
| Transporte | TCP confirmado; UDP no respondió a una prueba de supervisión |
| Cuenta | 0001, compartida con el receptor de laboratorio |
| Receptor / prefijo | R0 / L0 |
| Partición | 0999 |
| Zona del código | 999 |
| Código | RP, prueba automática de comunicación |
| Texto adicional | PRUEBA PILOTO-02 y un marcador único |

Dos particularidades se comprobaron en el receptor:

1. Si se omite R, genera un ACK con el texto literal `None` donde iría el
   número de receptor. Incluir **R0** devuelve un ACK válido. El cliente no
   acepta el ACK defectuoso como éxito.
2. La API toma `zone` del campo `ri` (partición). Con `ri0001/RP999` mostró
   zona 1; con **ri0999/RP999** mostró zona 999. Igualar ambos valores mantiene
   esta prueba separada visualmente de la zona 1 del panel. Es una adaptación
   al receptor actual, no una asignación operativa ni una definición general
   de zona en SIA.

La prueba inicial de la tabla anterior utilizó zona 999. La configuración
actual, elegida después por el usuario, es **zona 010 y partición 0010**.
La API puede mostrarla como **10**, sin ceros iniciales; la trama mantiene
`ri0010/RP010`. Una configuración local existente `config/noc.toml` conserva
sus propios valores y tiene prioridad sobre la plantilla.

Para repetir la prueba **desde la Raspberry**, actualizar la rama y ejecutar:

```bash
cd ~/EdgeSecurityCam
git pull --ff-only origin RaspInstall
.venv/bin/python tools/noc_prueba.py --texto "PRUEBA PILOTO-02 RASPBERRY"
```

Este comando **envía una señal RP real al receptor de pruebas**. No envía BA,
no borra señales y no activa un servicio permanente. Cada ejecución es un test
nuevo, con secuencia entre 9000 y 9999 y marcador aleatorio propio. El texto
admite hasta 80 caracteres ASCII incluyendo el marcador, sin corchetes.

Comprobar que devuelve `confirmado_sia=true` y `visible_en_api=true`. Los
resultados y sus tramas/ACK se guardan en `logs/noc/pruebas/AAAA-MM-DD.jsonl`.
Un ACK solo no garantiza que el evento esté visible en la API; se informa
por separado y se termina con código 2 si no se puede verificar esa parte.
El texto adicional queda preservado en `raw_event`; la API no lo convierte
actualmente en campos propios de identidad facial.

Para una prueba solo de supervisión (puede no aparecer en la lista de eventos):

```bash
.venv/bin/python tools/noc_prueba.py --tipo null --api -
```

Se puede elegir `--host`, `--puerto`, `--transporte tcp|udp`, `--cuenta`,
`--zona`, `--particion`, `--receptor`, `--api`, `--timeout` y `--intentos`.
Por defecto se realiza **un solo intento**. Los reintentos opcionales (máximo 3)
conservan trama y secuencia. CRC, longitud, cuenta y secuencia del ACK se
comprueban; NAK, DUH y respuestas mal formadas se consideran rechazo.

La prueba desde PC no demuestra conectividad desde la Raspberry ni entrega
continua. El servicio descrito al principio conecta alarmas y resultados
faciales con su propia cola; su instalación y prueba con la cámara real se
realizan en la Raspberry. Los parámetros definitivos y la política operativa
siguen pendientes. Las marcas del emisor MQTT existente y la base de detección
no se modifican.
