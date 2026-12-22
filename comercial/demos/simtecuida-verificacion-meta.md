# SIM Te Cuida: checklist de verificación del negocio en Meta

**Para enviar al cliente.** Objetivo: que Meta verifique el negocio del portfolio "Dardo" (dueño del número
de WhatsApp +54 9 11 5761-4050) y suba el límite de mensajería de 250 a 2.000/día. Con 2.000, Atentina activa
las llamadas de WhatsApp del número y las atiende el agente de su 0800. La verificación es un trámite de
Meta, gratis y una sola vez; Atentina no tiene acceso a sus datos de Meta Business.

**Estado verificado el 24-nov-2026:** portfolio `not_verified`, límite `TIER_250`. No le pidimos esto para
habilitar mensajes: los mensajes ya andan; solo las llamadas necesitan el límite.

## Antes de empezar: 5 datos que tenés que confirmar

1. **Acceso con control total** al portfolio comercial de Meta donde vive el número de WhatsApp
   (business.facebook.com, configuración → personas: el usuario que inicia la verificación tiene que ser
   administrador con control total).
2. **Razón social exacta** como figura en tus documentos oficiales (no el nombre de fantasía "SIM Te Cuida"
   si en los documentos dice otra cosa; el nombre de fantasía va como nombre alternativo).
3. **Tipo de persona:** persona humana (monotributo/autónomo) o sociedad (SA/SRL/etc.).
4. **Datos del portfolio:** en Configuración → Información del negocio, revisar que nombre legal, dirección,
   teléfono y sitio web estén cargados y **coincidan letra por letra con los documentos**. El sitio
   (simtecuida.com.ar) tiene que cargar por https. La mayoría de los rechazos son por una diferencia acá.
5. **Un mail del dominio propio** (ej. contacto@simtecuida.com.ar): es el método de confirmación que
   recomienda Meta. Si no tienen, revisar si pueden crearlo antes del trámite.

## Documentos a tener a mano (PDF o imagen, legibles, vigentes)

Uno de los primeros cuatro valida el **nombre legal** + dirección o teléfono; el quinto solo suma si falta
dirección o teléfono:

| # | Documento | Qué valida | Notas |
|---|---|---|---|
| 1 | **Constancia de inscripción en ARCA (ex AFIP)** con CUIT y domicilio fiscal | Nombre legal + dirección | El más fuerte y el primero a probar. Es documento fiscal emitido por la autoridad: sirven los **autogestionados** (constancia de inscripción), no los que ustedes llenaron |
| 2 | **Estatuto o contrato social** (si es sociedad) | Nombre legal + dirección | Con sello o firma de la inscripción |
| 3 | **Habilitación comercial** de la municipalidad / registro o licencia del negocio | Nombre legal + dirección | |
| 4 | **Extracto bancario** a nombre del negocio | Nombre legal + dirección | De la cuenta empresarial o del titular |
| 5 | **Factura de un servicio** (luz, internet, teléfono) a nombre del negocio, con dirección visible | **Solo dirección y teléfono** | No sirve para el nombre legal. Antigua: menos de 3 meses |

Ojo con:
- El **nombre legal tiene que aparecer escrito** igual que en el formulario en al menos un documento. Una
  factura a nombre de una persona distinta o sin razón social no suma.
- **Tapan los datos personales** que no hagan falta (número de documento, etc.) antes de subir.
- Sin sello o firma oficial no acredita nada: los formularios autocompletados por el propio negocio los
  rechaza Meta.
- Español está bien; no hace falta traducción.

## Paso a paso (10 minutos)

1. Entrar a **business.facebook.com** con la cuenta de Facebook que administra el portfolio.
2. Selector arriba a la izquierda: elegir el portfolio del WhatsApp (+54 9 11 5761-4050, "Dardo").
3. **Configuración** (engranaje) → **Centro de seguridad**.
4. Botón **Iniciar verificación**.
5. Completar: país, tipo de empresa, **nombre legal**, dirección, teléfono, sitio web. Todo como en los
   documentos (punto 4 de arriba).
6. Si Meta muestra un listado de registros públicos y el negocio no aparece: **"Mi negocio no aparece"** →
   sube los documentos del checklist.
7. Elegir medio de aviso (**email** recomendado) → **Enviar para revisión**.

## Después de enviar

- **Tiempos:** Meta publica **hasta 14 días hábiles**; en la práctica suele ser mucho menos. El estado se ve
  en Configuración → Centro de seguridad.
- **Si aprueban:** el límite pasa a 2.000/día en el día (avisan por email y por notificación). Con eso
  avisarnos: **la parte de las llamadas la dejamos lista nosotros** (config en Meta, teléfono e inventario)
  en menos de una hora y hacemos la prueba de llamada juntos.
- **Si rechazan:** el motivo llega por email y por notificación. Antes de reenviar, comparar letra por letra
  formulario contra documento (nombre, domicilio, teléfono): el rechazo más común es un dato que no coincide.
  Si coincide y rechaza igual, apelar desde el mismo Centro de seguridad o abrir ticket en el soporte de Meta
  para empresas; reenviar el mismo papel sin cambios no suele cambiar el resultado. Pasarnos el motivo: lo
  leemos y te decimos qué corregir.

## Interno (Atentina)

- El trámite lo inicia el cliente o lo iniciamos nosotros si nos agregan como admin del portfolio con sus
  documentos a mano (con su consentimiento explícito). Preferible que ellos hagan los clics.
- Al aprobarse: activar llamadas con el token de la cuenta (ENABLED + SDES + PCMA + `sip.atentina.com.ar:5061`),
  leer la clave SIP, agregar el endpoint `5491157614050` en `pjsip_whatsapp.conf` (ciclo, `make calls-active && make up-pbx`)
  y cargar `+541157614050` en `phone_numbers` (cliente SIM te cuida, agente `sofia_atencion`; el trunk se
  actualiza en caliente). Pendiente opcional: pedir a Meta acceso PLBV para no depender del cliente en las
  próximas altas.
- Mientras tanto ya se puede preparar lo de Asterisk e inventario sin esperar a Meta.
