# La Estrella: reemplazo de la central Siemens

Análisis del 17-dic-2026. Pedido: reemplazar la central analógica (Siemens HiPath 1120) por algo moderno, portar sus
números, mantener los internos, sumar como internos las 3 sucursales del edificio separado y seguir derivando desde el
agente de Atentina. Anura cotizó su central virtual y es cara.

## Respuesta corta

- **No pueden usar nuestra cuenta de Anura.** La cláusula 26 de Anura prohíbe ceder o revender el servicio y el
  número; un número portado a nuestra cuenta queda a nombre de Atentina y, si se van, lo pierden
  ([`anura-terminos-2026.md`](../proveedores/anura-terminos-2026.md)).
- **Sí pueden contratar el mismo plan que tenemos, a su nombre:** una troncal SIP de Anura, que se paga por paquetes
  de 5 canales simultáneos con números ilimitados ($ 102.000 por mes el paquete en nuestra calculadora; confirmar el
  precio vigente). Portan sus números a esa cuenta.
- **La central la ponemos nosotros:** Asterisk en un servidor chico, con los mismos internos. Teléfonos IP en los
  11 puestos, sobre el cableado de red que ya tienen y alimentados por un switch PoE; las 3 sucursales también con
  teléfonos IP por internet, con su número de interno.

## Arquitectura propuesta

```
 Telecom (hoy) ──portabilidad──► Anura, cuenta de La Estrella (troncal SIP, 5 canales)
                                          │ SIP
                                          ▼
                         Asterisk de La Estrella (VPS administrado)
                          │ internet               │ internet               │ troncal / número
                          ▼                        ▼                        ▼
            Oficina: switch PoE + 11 IP   Sucursales: 3 teléfonos IP    Agente de Atentina
            sobre el cableado de red      (internos propios)
```

### Dónde corre la central: VPS, no en la oficina

| | VPS (recomendado) | Mini PC en la oficina |
|---|---|---|
| Sucursales remotas | Se registran saliendo a internet; nada que abrir en ningún router | Hay que abrir puertos en el router de la oficina; con CGNAT (común en Telecom) no funciona sin IP fija |
| Si se cae internet en la oficina | Sucursales siguen hablando entre sí y con afuera | Se cae todo lo externo y las sucursales |
| Costo | US$ 6–12 por mes | Una vez, US$ 150–250 + UPS |
| Llamadas internas de la oficina | Pasan por internet (90 kbps por llamada, irrelevante) | Locales |

Sin internet no hay llamadas externas en ninguno de los dos casos, porque la troncal de Anura es por internet. No va
en server2: es la central de otra empresa y no tiene que compartir host ni Asterisk con la voz de producción.

### Proveedor del VPS

Con 3 llamadas a la vez y G.711 sin transcodificar alcanza 1 vCPU y 1 GB. Requisitos: IPv4 pública fija, UDP sin
filtrar (SIP y RTP), virtualización que permita WireGuard, snapshots.

| Proveedor | Dónde | Precio (dic-2026, cotizar) | Por qué |
|---|---|---|---|
| **DonWeb Cloud Server** (recomendado) | Rosario | ~$ 5.200–11.500 por mes (promoción y lista) | Más cerca de Resistencia y de Anura (Buenos Aires); factura en pesos. La IP puede figurar como de EE. UU. (no afecta a SIP) |
| Vultr | São Paulo | ~US$ 7,5 por mes (recargo de 1,5× sobre US$ 5) | Red estable, cobro por hora, snapshots; ~35–45 ms más hasta Buenos Aires |

Antes de contratar: medir ping y jitter desde la fibra de La Estrella a `cloudmeter.donweb.com` y a São Paulo, y
confirmar que el Cloud Server de DonWeb deja instalar WireGuard. Descartados: AWS y Google Cloud (caros por tráfico
saliente y más complejos para esto) y la capa gratuita de Oracle (puede reclamar instancias ociosas).

### Teléfonos

Tienen cableado de red en los puestos: teléfonos IP en todos, sin ATA ni central en la oficina. Equipos y costos en
"Instalación por lugar".

Lo que el Asterisk resuelve sin costo: mismos números de interno, grupos de timbre, transferencia (con flash en los
analógicos), horario diurno y nocturno, menú de bienvenida si lo quieren, grabación y llamadas entre oficina y sucursales
como internos.

**Salientes desde los teléfonos:** cualquier teléfono llama a internos (gratis, no ocupa canal) y afuera por la troncal
de Anura de La Estrella, con su número público como caller ID (o el de la boletería, si se porta). El minuto lo paga
su cuenta de Anura y cada saliente ocupa 1 de los 5 canales (las entrantes no). Se configura en su Asterisk:

- **Permisos por interno:** solo internos, locales, celulares o larga distancia. Internacional y 0600 bloqueados para
  todos, también en el panel de Anura.
- **Mismo hábito que hoy:** si hoy sacan línea con 0, se mantiene (0 + número).
- **Fraude:** claves largas por teléfono, TLS, fail2ban y alerta por gasto. Un teléfono o una clave robada llama a
  cuenta de ellos.
- **Emergencias:** Anura no rutea 911, 100 ni 107 (cláusula 27). Se puede desviar esos números a un celular de la
  empresa o avisar en cada puesto que se llama desde un celular.

## Cómo se conecta el agente de Atentina

**Fase 1, sin desarrollo (con lo que hay hoy):**
- **Entrada al agente:** la ruta entrante de su número principal en su Asterisk llama a nuestro número de Atentina por
  su troncal (llamada entre números de Anura, $ 0). Reemplaza el desvío de Telecom y permite reglas: siempre, fuera de
  horario o si nadie atiende en N segundos.
- **Derivación del agente a la central:** igual que hoy, el agente llama a un número de ellos. Para que no vuelva al
  agente, su Asterisk rutea por caller ID: lo que llega desde nuestro número va al grupo de la operadora o al área. O un
  segundo número de su cuenta solo para derivaciones (Anura no cobra números extra).
- **Derivación directa a un puesto sin canal de Anura:** los Fanvil admiten varias cuentas; la línea 2 del teléfono de la
  operadora o de una sucursal se registra en nuestro Asterisk como teléfono IP del equipo
  ([`TELEFONOS_IP.md`](../../docs/features/TELEFONOS_IP.md), en el código, falta la primera prueba real). Los ATA no
  sirven para esto.
- **Costo en canales:** las entrantes no ocupan canal en Anura. Una llamada que va al agente y vuelve derivada ocupa 1
  canal de ellos y 1 nuestro (la derivación).

**Objetivo, con desarrollo (nivel 3): troncal SIP directa entre su central y nuestra plataforma.** Es la recomendada;
la fase 1 sirve solo mientras se construye.

```
 Llamante ─► Anura (cuenta de ellos) ─► Asterisk de La Estrella (VPS) ══WireGuard══► Asterisk de server2 ─► LiveKit ─► agente
                                         ▲                                                │
                                         └──────── derivación al interno 23 ◄─────────────┘
```

- **Sin nuestro plan de Anura:** ni canales, ni minutos de telefonía, ni número nuestro. Su Anura solo ve una entrante.
  Comercialmente es un plan "sin telefonía" (sección 6 de `comercial/calculadora-costos.html`: solo inferencia) y
  limpia el tema de la cláusula 26: no les revendemos telefonía.
- **Derivación a un interno o grupo** ("te paso con boletería"), con el whisper, los reintentos, la toma de mensaje y
  la vuelta a la IA de hoy: el tramo es una llamada nuestra a su central en vez de a un celular.
- **Respaldo en su central:** si nuestra plataforma no responde, su Asterisk hace sonar a la operadora. Hoy, con el
  desvío de Telecom, eso no existe.
- **Salientes** (campañas, llamada de prueba) pueden salir por su central con su número, pagadas por ellos. Opcional.

Qué hay que construir de nuestro lado:
1. **Troncal por cliente en nuestro Asterisk:** endpoint con credenciales y contexto propio, por WireGuard entre los dos
   hosts (sin abrir SIP a internet). Entrante: solo puede llegar a números de ese cliente. Saliente hacia su central:
   solo internos de esa troncal. Es lo que impide que una central ajena use nuestro Anura o llame a otro cliente.
2. **Números externos:** cargar sus números públicos en la plataforma como números del cliente que llegan por su
   troncal, no por Anura. El worker ya rutea por número marcado (`sip.trunkPhoneNumber`); falta el origen del número
   y que no cuente canal ni minuto de Anura.
3. **Interno como destino de una persona o un área**, como el teléfono IP: destino `interno` + troncal, en la definición
   del equipo, la API, el MCP y la UI.
4. **Grabación completa** sobre el canal de la troncal (hoy `line-record` solo sobre el de Anura).

Es el producto "troncal SIP del cliente", reutilizable para cualquier empresa con central. Toca Asterisk de
producción, aislamiento entre clientes y el contrato del equipo: entra al ciclo completo con plan del
`technical-leader`.

## Descartado

- **Central virtual de Anura:** el presupuesto que pasaron.
- **Mantener la Siemens con un gateway FXO a Anura:** lo más barato (un HT813, ~US$ 80), pero las sucursales no pueden ser
  internos: la HiPath 1120 no tiene internos IP (verificar el modelo exacto en la placa).
- **Central en hardware tipo Grandstream UCM6302:** ~US$ 450, hace lo mismo que el Asterisk pero sigue necesitando
  ATA y tiene el problema de los puertos para las sucursales.

## Instalación por lugar

Las líneas de Telecom no se conectan a nada nuevo: después de la portabilidad, los números llegan por internet a la
cuenta de Anura de La Estrella y Anura los entrega a su Asterisk en el VPS. Cada teléfono se registra en ese Asterisk.

**Administración con teléfonos IP (recomendado: tienen cableado de red en los puestos):**

| Qué | Para qué | Referencia |
|---|---|---|
| 10 teléfonos IP con PoE (Fanvil X303G o similar, con puerto gigabit para la PC) | Se registran directo en el Asterisk del VPS: sin ATA ni central en la oficina. Pantalla con nombre y número de quien llama, transferir y estacionar con tecla | US$ 60–80 c/u |
| 1 teléfono IP con teclas BLF para la operadora (Fanvil X4U o similar) | Ve qué internos están ocupados y transfiere con un botón | US$ 100 |
| Switch TP-Link TL-SG1218MPE (16 gigabit PoE+, 2 gigabit sin PoE, 2 SFP; 192 o 250 W según versión) | Va entre el router (que queda como está) y los puestos: alimenta los teléfonos por el cable de red, sin fuentes en cada puesto. 11 teléfonos consumen ~60 W. Es "Easy Smart": permite priorizar la voz (QoS) si hiciera falta | US$ 200–260 |
| UPS chica | Router, switch y, por PoE, todos los teléfonos | US$ 90 |

- **Sin recablear:** tienen un solo cable por oficina y lo usa la PC. El cable entra al teléfono y la PC se enchufa al
  segundo puerto del teléfono. Con puerto de 10/100 la PC queda a 100 Mbps; por eso el modelo gigabit.
- **Alimentación sin switch PoE (lo más barato):** cada teléfono con su fuente de 5 V en el escritorio (~US$ 8, aparte
  si no viene en la caja) y el switch actual queda como está. Ahorra ~US$ 150–200; a cambio, los teléfonos no quedan
  en la UPS del rack.
- **PoE sin cambiar el switch actual:** un inyector PoE gigabit 802.3af por cable (TP-Link TL-POE150S, ~US$ 20) en el
  rack, entre el switch y el cable del puesto. Para pocos teléfonos; para 11 son 11 aparatos y 11 enchufes al mismo
  costo que el switch PoE.
- **Oficina con más teléfonos que cables:** un switch de escritorio de 5 puertos gigabit (~US$ 15) junto al teléfono, o
  un teléfono Wi-Fi para el segundo puesto.
- La homologación de Anura no importa: los teléfonos se registran en nuestro Asterisk, no en Anura.
- Una sola marca y modelo: el Asterisk les entrega la configuración (aprovisionamiento) y no se carga a mano.
- Total Administración: ~US$ 890–1.150.

**Administración con los analógicos (si no quieren cambiar los teléfonos):**

| Qué | Para qué | Referencia |
|---|---|---|
| ATA Grandstream HT818 + HT814 (12 puertos; 2 × HT818 si quieren puertos libres) | Junto a la Siemens. Cada par que hoy sale de un puerto de interno de la Siemens hacia la regleta pasa a un puerto del ATA, con el mismo número de interno | US$ 350 (460) |
| Switch de 8 puertos con PoE | ATA, teléfono de la operadora y router en el mismo lugar | US$ 60 |
| Teléfono IP con teclas BLF para la operadora | Ve qué internos están ocupados y transfiere con un botón | US$ 80 |
| UPS chica | Router de fibra, switch y ATA: sin ella, un corte de luz deja sin teléfono | US$ 90 |
| Router de fibra | Apagar SIP ALG ("SIP Helper"); no hay que abrir puertos | — |

- Los analógicos tienen que marcar por tonos y transferir con flash (tecla R o "Flash"). Probarlo en cada modelo.
- El cambio de cada puesto es mover un cable en la regleta: se puede hacer de a uno y volver atrás.
- La Siemens y las 3 líneas de Telecom quedan conectadas hasta que termina la portabilidad.

**Boleterías (3 puestos en el edificio separado):**

| Qué | Para qué | Referencia |
|---|---|---|
| Internet en el edificio (cualquier conexión; un router 4G sirve de respaldo) | El teléfono se registra en el VPS por internet; 90 kbps por llamada | lo que tengan |
| 1 teléfono IP por puesto (Fanvil V60P) con su fuente, o un ATA HT802 con el analógico que ya tienen | Es un interno más: llama y recibe de Administración sin costo y sale por los números de la empresa | US$ 90–120 c/u (US$ 50 el ATA) |
| Cable de red al puesto (o el teléfono por Wi-Fi, si el modelo lo admite) | — | — |

Si alguna boletería tiene su propia línea de Telecom publicada, se porta a la misma cuenta de Anura (los números no
tienen costo extra) y entra directo a su interno o al agente.

**Total de equipos:** todo IP, ~US$ 1.160–1.510 (Administración y 3 boleterías); con los analógicos en
Administración por ATA, ~US$ 870–1.050. Más el VPS (US$ 6–12 por mes) y
el abono de Anura (1 paquete de 5 canales).

## Orden de implementación

1. **Armar y probar sin tocar Telecom:** VPS con Asterisk, cuenta de Anura de La Estrella con un número nuevo,
   ATA en paralelo a la Siemens con 2 o 3 puestos, una sucursal con teléfono IP, entrada y derivación del agente.
2. **Pasar los puestos** de la Siemens al ATA en la regleta (minutos por puesto, se puede volver atrás).
3. **Portabilidad** de los 2 números públicos a su cuenta de Anura: la pide Anura con la firma del titular y la última
   factura de Telecom. Mientras dura, la Siemens sigue recibiendo. **No dar de baja en Telecom antes de que termine:
   una línea dada de baja pierde el número.**
4. **Pasar la derivación del agente** a la central nueva y recién ahí dar de baja la tercera línea de Telecom.
5. **Apagar la Siemens.**

## Qué falta saber

**De Anura:**
1. Si portan números fijos del 0362 (Resistencia) a una cuenta nueva, plazo y corte durante el cambio.
2. Precio vigente del plan troncal: abono, paquete de canales, minuto a fijo y a celular.
3. Si la llamada entre dos cuentas de Anura es $ 0.

**De La Estrella (respondido el 17-dic-2026):**
- 3 líneas de Telecom: 2 entrantes con los números públicos y 1 conectada a la central, que recibe las derivaciones
  del agente.
- Como mucho 3 llamadas a la vez.
- Fibra de alta velocidad.
- Ninguna línea tiene posnet, alarma ni fax.

Falta: lista de internos (número, puesto, quién) y cómo atiende hoy la central (operadora, grupos, horario
nocturno); si hay red en cada escritorio; internet de las sucursales; y un celular para emergencias, porque el número
portado no llama al 911 (cláusula 27 de Anura).

### Qué cambia con esas respuestas

- **Se portan solo los 2 números públicos.** La línea de las derivaciones se da de baja: la reemplaza un número de su
  cuenta de Anura (sin costo extra) o la ruta por caller ID. La derivación deja de pagar minuto a un fijo de Telecom.
- **Canales en la fase 1:** en Anura las entrantes no ocupan canal. Cada llamada que su central manda al agente ocupa 1
  canal de ellos (la saliente hacia nuestro número); la derivación de vuelta entra y no ocupa. Del nuestro, solo la
  derivación (1). Con 3 llamadas a la vez, el pico es 3 canales: **alcanza 1 paquete de 5**.
- **La fase 2 no ahorra paquetes:** su valor es derivar a un interno puntual y no hacer la vuelta por Anura.
- **Fibra:** sobra ancho de banda (3 llamadas G.711 son ~270 kbps). Sigue conviniendo el VPS por las sucursales; si
  la fibra tiene IP pública fija, la central en la oficina también es viable.

## Costos que no definimos todavía

- Qué les cobramos por instalar y administrar la central (abono mensual por el VPS y el soporte).
- El modelo de responsabilidad: si se cae su teléfono, el primer llamado es a nosotros. Ponerlo en el contrato.
