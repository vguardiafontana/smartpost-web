# Piloto de WhatsApp en SmartPost Desktop

La migración se preparó en feat/whatsapp-baileys, en la copia C:\Users\valen\Downloads\smartpost-baileys. El respaldo respaldo/antes-baileys apunta a e2a3c1e, la base del plan. El motor inicial de la copia es WhatsApp Web. Los pasos de publicación y cambio de motor predeterminado están reservados para después del OK.

## Cambios por módulo

### Gateway, envíos y configuración

- app/delivery/types.py (nuevo). Define sesión, destinatarios y resultados.
- app/delivery/gateway.py (modificado). Selecciona el motor, coordina las operaciones y controla el intervalo entre envíos.
- app/delivery/playwright_engine.py (nuevo). Encapsula la sesión anterior y conserva su comportamiento de compatibilidad.
- app/delivery/baileys_engine.py (nuevo). Vincula, consulta grupos, resuelve destinatarios y traduce los resultados a mensajes de SmartPost.
- app/delivery/baileys_process.py (nuevo). Supervisa el proceso Node y el intercambio por tuberías privadas.
- app/delivery/documents.py (nuevo). Coordina los adjuntos y registra los intentos de envío.
- app/delivery/whatsapp.py (modificado). Conserva los controles de WhatsApp Web e importa el nuevo orquestador de reportes.
- app/core/state.py (modificado). Agrega tablas para adjuntos, resultados de texto y marcas de tiempo. Las tablas anteriores siguen disponibles.
- app/core/config.py (modificado). Valida el motor configurado.
- config.default.yaml (modificado). Agrega el selector, el lugar de almacenamiento de la sesión Baileys y las asociaciones de grupos.

### Módulos de escritorio

- app/delivery/report_delivery.py (nuevo). Orquesta reportes por seller, VISITAS y SAMEDAY EN RUTA.
- app/pipeline/orchestrator.py (modificado). Usa el nuevo orquestador de entrega de reportes.
- app/denuncias/whatsapp.py (modificado). Pasa los PDF y las leyendas de los sellers al gateway.
- app/mensajes_choferes/service.py (modificado). Envía por el motor elegido y registra el resultado de cada mensaje.
- app/gui/mensajes_choferes_page.py (modificado). Confirma el lote desde la pantalla y muestra el motor y los resultados.
- app/gui/busqueda_guias_page.py (modificado). Usa el acceso compartido para abrir el chat sin texto.
- app/gui/workers.py (modificado). Conecta Vincular y Archivar/Desarchivar al gateway.
- app/gui/main_window.py (modificado). Abre el QR o la ventana de compatibilidad según lo configurado y coordina el cierre.
- app/gui/settings_dialog.py (modificado). Agrega el selector, el registro de grupos, el acceso a la revisión de adjuntos y el envío de prueba.
- app/gui/whatsapp_link_dialog.py (nuevo). Muestra el QR, el estado de conexión y la posibilidad de cancelar.
- app/gui/whatsapp_tools.py (nuevo). Vincula destinos, permite revisar adjuntos dudosos y coordina las pruebas del piloto.
- desktop.py (modificado). Cierra el proceso de WhatsApp con la aplicación.

### Puente Node

- whatsapp_bridge/package.json (nuevo). Fija Baileys 7.0.0-rc14 y QRCode 1.5.4.
- whatsapp_bridge/package-lock.json (nuevo). Registra las dependencias exactas e integridad.
- whatsapp_bridge/protocol.mjs (nuevo). Valida los mensajes entre Python y Node.
- whatsapp_bridge/bridge.mjs (nuevo). Ejecuta los comandos por tuberías y ofrece un modo sin red.
- whatsapp_bridge/auth.mjs (nuevo). Conserva las claves y credenciales de sesión en SQLite dentro del directorio del usuario.
- whatsapp_bridge/socket.mjs (nuevo). Gestiona vinculación, estados y reconexión.
- whatsapp_bridge/destinations.mjs (nuevo). Resuelve grupos y normaliza los identificadores que devuelve Baileys.
- whatsapp_bridge/send.mjs (nuevo). Envía texto y documentos. Correlaciona confirmaciones con el destino y el mensaje.

### Empaquetado, pruebas y registro de trabajo

- .gitignore (modificado). Excluye dependencias y salidas locales del build.
- .github/workflows/build-installer.yml (modificado). Incluye cambios del puente en el filtro de compilación futura.
- packaging/prepare_whatsapp_bridge.ps1 (nuevo). Verifica el ZIP de Node, instala dependencias fijadas y prepara sus avisos.
- packaging/build_windows.ps1 (modificado). Ejecuta pruebas aisladas y empaqueta el puente.
- packaging/SmartPost.spec (modificado). Incluye Node y el puente en la aplicación empaquetada.
- packaging/RELEASE_NOTES.md (modificado). Describe el piloto de WhatsApp.
- app/core/self_test.py (modificado). Arranca el puente incluido en modo simulado y verifica su cierre.
- tests/test_baileys_process.py (nuevo). Prueba el IPC y que el modo sin red rechace una sesión real.
- tests/test_whatsapp_delivery.py (nuevo). Prueba exclusión mutua, límites de despacho y protección ante envíos dudosos.
- tests/test_whatsapp_callers.py (nuevo). Comprueba destinatarios, orden, leyendas y bytes de los documentos.
- tests/test_whatsapp_settings.py (nuevo). Comprueba los dos motores del selector.
- tests/test_web_updates_v295.py (modificado). Adapta una expectativa vieja a la lectura de XLS existente en Linux.
- tests/test_whatsapp_final_delay.py (modificado). Verifica la pausa final en la nueva ubicación del orquestador.
- tests/test_whatsapp_retries_v258.py (modificado). Verifica la ubicación de la lógica de reintentos y el control del grupo exacto.
- whatsapp_bridge/test/protocol.test.mjs (nuevo). Valida los parámetros y el cierre por fin de entrada.
- whatsapp_bridge/test/session.test.mjs (nuevo). Prueba persistencia de claves y el flujo QR y reconexión con eventos simulados.
- whatsapp_bridge/test/destinations.test.mjs (nuevo). Prueba grupos ambiguos y resolución de contacto por LID.
- whatsapp_bridge/test/send.test.mjs (nuevo). Prueba confirmación adelantada, confirmación ajena y recibos de grupos.
- DECISIONES.md (nuevo). Registra las decisiones de implementación.
- PROBLEMAS.md (nuevo). Registra fallos, recuperación y comprobaciones pendientes.
- PROGRESO.md (nuevo). Registra el estado de los pasos del plan.
- INFORME_MIGRACION.md (nuevo). Entrega el reporte y los pasos de prueba del piloto.

## Cómo se usa

En Configuración → WhatsApp, elegí Baileys (sin navegador) o WhatsApp Web (compatibilidad). Con Baileys, Vincular WhatsApp muestra el QR dentro de SmartPost. Los destinos provienen de los grupos configurados y de los teléfonos revisados. Si hay dos grupos iguales, elegí el correcto desde Elegir grupo de WhatsApp. Ante un envío dudoso, revisá primero el chat, después registrá lo visto en Revisar envíos sin confirmar o en el historial de Mensajes a choferes, según corresponda.

Archivar y desarchivar conserva el botón actual. Con Baileys seleccionado, SmartPost pide autorización para usar la sesión de WhatsApp Web para esa acción. Búsqueda de guías abre el chat de forma manual y sin borrador al usar Baileys.

## Verificación

La compilación ejecutó 241 pruebas de Python y 9 de Node con éxito. Después se verificaron 22 pruebas dirigidas, incluida una nueva prueba del intervalo ante un salto del reloj. El ejecutable empaquetado pasó la prueba de arranque con Chromium y el puente incluido. También pasó sin Node en PATH. Se importó el motor Baileys y se abrió SQLite desde el Node empaquetado, sin conexión a WhatsApp.

Inno Setup generó la versión de prueba 3.0.1.999 en dist-installer/SmartPost_Instalador.exe. Su SHA-256 figura en dist-installer/SHA256SUMS.txt. El registro de compilación local está en build/pilot-build.log y el resultado del arranque sin Node de sistema está en build/self-test-sin-node-path.json.

Se probó sin cuentas ni mensajes reales. Las pruebas de sesión usaron un emisor simulado. Las de entrega probaron que un recibo ajeno no confirma un mensaje, que un archivo dudoso no se reenvía incluso al cambiar el título del grupo, y que la limitación usa el reloj monotónico para los intentos efectuados durante el mismo proceso. Constan los fallos recuperados en PROBLEMAS.md. Falta comprobar el comportamiento con una cuenta real y la instalación en Windows limpio. La redistribución de la dependencia libsignal debe revisarse antes de publicar.

## Checklist de revisión

Abrí PowerShell y arrancá el ejecutable empaquetado desde la copia:

~~~powershell
Set-Location 'C:/Users/valen/Downloads/smartpost-baileys'
$env:SMARTPOST_DATA_DIR = Join-Path $env:LOCALAPPDATA 'SmartPost-Baileys-Piloto'
$env:SMARTPOST_WA_TEST_ONLY = '0'
$env:SMARTPOST_WA_PILOT = '1'
& '.\dist\SmartPost\SmartPost.exe'
~~~

1. En Configuración → WhatsApp, elegí Baileys y guardá. En el piloto, los módulos normales protegen contra envíos de producción. La acción Probar WhatsApp es la única que permite despachar una prueba.
2. Tocá Vincular WhatsApp. En tu teléfono, abrí Dispositivos vinculados, tocá Vincular un dispositivo y escaneá el QR. Comprobá que SmartPost diga «WhatsApp quedó vinculado». Cerrá SmartPost y abrilo con el mismo comando. Tocá Vincular WhatsApp y confirmá que reconoce la sesión ya guardada sin pedir otro QR.
3. En Configuración → WhatsApp → Probar WhatsApp, elegí Mi propio número. Escribí «Prueba SmartPost — texto» y confirmá con Enviar prueba. Comprobá en tu teléfono que aparece una sola copia y contrastá con el resultado que muestra SmartPost.
4. En Probar WhatsApp, elegí Un grupo de prueba y seleccioná el grupo. Elegí un Excel de datos ficticios. Dejá la leyenda vacía y confirmá. Repetí con un PDF de prueba y la leyenda «Prueba SmartPost — PDF». Revisá en el grupo que cada archivo aparezca una vez, se abra y tenga su nombre original.
5. Cortá la red entre dos pruebas y volvé a activarla. Comprobá la reconexión. Si aparece «Sin confirmar», abrí el chat y anotá el resultado en la revisión antes de intentar otra vez.
6. Volvé a Configuración, seleccioná WhatsApp Web (compatibilidad) y guardá. Verificá el botón Vincular WhatsApp. Si probás archivar y desarchivar, usá una cuenta desechable con chats de prueba, porque la acción desarchiva todos los chats archivados.
7. Informá si el texto, los dos adjuntos y los estados coincidieron con lo que viste en WhatsApp. El «OK» autoriza los pasos posteriores del plan.

Usá la carpeta empaquetada para esta revisión local. Reservá SmartPost_Instalador.exe para una VM de pruebas. Comparte el identificador de la instalación habitual.
