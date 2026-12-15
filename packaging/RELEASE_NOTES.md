## Actualización de SmartPost Desktop

- Los reportes y VISITAS se generan localmente sin Microsoft Excel ni internet para la conversión. Las exportaciones se organizan por fecha y tanda, incluidas las pruebas, etiquetas y denuncias.

- La barra lateral muestra la versión instalada e incluye un botón para buscar actualizaciones.

- SAMEDAY EN RUTA se genera y envía desde su propio botón, separado de los demás reportes.

- SmartPost busca y descarga actualizaciones automáticamente y las instala al cerrar la aplicación, conservando la configuración del usuario.

- Los sellers, sus grupos y días de reporte se cargan como configuración inicial, incluidos Megaten y Farmanoi.
- SAMEDAY EN RUTA usa la fecha elegida para el lote y reconoce el servicio 8, SM y Same day.
- Se evita que los mensajes internos de Baileys interfieran con la confirmación de los reportes de WhatsApp.

- Se recupera Cambio de estado v1 mediante Arribo de paquetes, junto a la versión v2.
- Baileys conserva la confirmación positiva del servidor aunque falle después la respuesta local. Si se interrumpe la conexión, muestra el código correspondiente.

- Se corrige la creación de etiquetas en Desktop y web, con datos del destinatario, cálculo y guardado de Epresis.
- Si el remito ya existe, se recupera su etiqueta. El aviso interno de Mercado Flex se excluye de las etiquetas nuevas.

- Baileys 7.0.0 mejora la vinculación por QR y la recuperación de la conexión.
- Los reportes reconocen las confirmaciones del servidor y reintentan los fallos anteriores al envío sin repetir los envíos inciertos.

- Se mejora la recuperación de Baileys para permitir envíos consecutivos sin reiniciar la aplicación, evitando repetir automáticamente los envíos sin confirmar.
- Al buscar teléfonos de distribuidores, se revisan perfiles relacionados por DNI o nombre compatible; si hay varios números, se permite elegir.
- La configuración de reportes de la web espera a cargar los datos antes de permitir modificarlos.

- En Administrar sellers podés activar VISITAS y SAMEDAY EN RUTA por separado y crear reportes globales por estados y servicio, con su grupo de WhatsApp.
- La web permite configurar los mismos filtros y descargar los reportes generados. La configuración de la web y la de escritorio se guardan por separado.

- Se mejora la comprobación de remitos antes de crear etiquetas, con una segunda búsqueda cuando la grilla de Epresis no trae todos los datos.
- Si una guía se creó pero falla la imagen, se conserva su enlace para abrir la etiqueta; los lotes interrumpidos informan las guías ya creadas.
- La web incorpora creación de etiquetas, descarga de PNG y enlaces individuales y conjuntos. La creación real en Epresis debe comprobarse con una operación controlada.

- Cambio de estado v2 admite varios estados con sus pedidos en una misma ejecución. Los procesos no se ejecutan simultáneamente.
- Denuncias tiene un acceso directo a la página oficial; sus mensajes por seller se preparan al buscar los pedidos.
- Los paneles de los módulos se pueden ajustar arrastrando sus separadores. Los celulares argentinos admiten el formato local con código de área.
- Baileys recupera conexiones temporales y reduce las consultas repetidas a grupos; los envíos sin confirmar siguen protegidos contra duplicados.
- Mejoras en la preparación de etiquetas y el cálculo de importes. Se recomienda probar el flujo completo con Epresis antes de usarlo en producción.

- Reportes, Visitas y Denuncias pueden usar Baileys; la vinculación consulta la versión actual de WhatsApp Web. WhatsApp Web sigue disponible como alternativa y se usa para archivar o desarchivar.
- Se corrige el envío de reportes y se incluyen como configuración inicial los sellers y grupos habituales, incluido Megaten. Las configuraciones existentes se conservan.
- Los mensajes por seller de Denuncias se preparan al buscar los pedidos, sin esperar a generar el PDF.
- Se incorpora la preparación de etiquetas PNG con respaldo FLEX para CP de origen 1010. El flujo completo de creación aún requiere validación con Epresis real.

## Piloto de WhatsApp en escritorio

- Motor Baileys seleccionable y vinculación por QR dentro de SmartPost.
- Mensajes, Planillas y PDF pueden enviarse por el motor elegido. WhatsApp Web sigue disponible en Configuración y para archivar chats.
- Los adjuntos y textos sin confirmación quedan para revisión.

SmartPost Desktop — mensajes a choferes

- Se incorpora la preparación de mensajes con plantillas editables, búsqueda de pedidos, agrupación por chofer y revisión antes de confirmar.
- WhatsApp permite trabajar en segundo plano desde Configuración. Los envíos con resultado incierto quedan pendientes de revisión para evitar reintentos automáticos.

SmartPost Desktop — navegador para Denuncias

- Denuncias abre Google Chrome instalado con un perfil dedicado que conserva su sesión entre ejecuciones. Si Chrome no está instalado, usa el Chromium incluido.
- Las verificaciones siguen siendo manuales y su duración depende de Google.

SmartPost Desktop — administración de sellers

- Reportes y Visitas permite agregar, editar y eliminar sellers, configurar su cliente exacto en Precis, grupo de WhatsApp y días habilitados. Se conserva el flujo manual y la generación de Excel existente.
- La configuración Desktop se guarda localmente; la administración Web se mantiene separada.

SmartPost Desktop — fecha actual

- Las fechas de Reportes, Cambio de estado v2 y Denuncias toman el día actual de Uruguay y se actualizan al cambiar de día si siguen en la fecha predeterminada.
- La web aplica la misma regla a los campos de fecha, conservando las fechas elegidas manualmente.

SmartPost Desktop — corrección del reporte SAMEDAY en ruta

- Se descarga el reporte de hoy en estado en ruta con todos los servicios y luego se filtra por la columna Servicio del archivo, evitando depender del selector de Epresis.
- Si no hay registros SAMEDAY, no se genera ni envía un archivo vacío.

SmartPost Desktop — actualización de reportes

- Al iniciar Reportes y Visitas a cualquier hora, genera un Excel adicional de los envíos SAMEDAY del día en estado EN RUTA PARA SU ENTREGA y lo envía al grupo configurado para VISITAS.
- Se mantiene el reporte de Visitas habitual. La web incorpora el archivo adicional en la descarga individual y en el ZIP; su envío es manual.

SmartPost Desktop 3.0.1

- Se recupera Cambio de estado v2 en el inicio y en la navegación lateral del escritorio, con Rendición de Chofer y fecha seleccionable. Sólo se mantiene fuera el Cambio de estado normal/v1.
- Ver mensajes muestra los mensajes por seller de la última denuncia finalizada, listos para copiar. Los mensajes de esa denuncia siguen disponibles si falla después el envío de WhatsApp.
- Ver denuncias descargadas abre directamente la carpeta con todos los PDF en el Explorador de Windows.
- Se eliminan los archivos CAMBIOS_*.md antiguos del repositorio.
- Instalador con empaquetado más rápido; conserva Python, bibliotecas, Chromium, tipografía y el icono de SmartPost. Abre sin consola.

Descargá SmartPost_Instalador.exe en Assets y ejecutalo sobre tu instalación actual. No necesitás desinstalar ni instalar requisitos. La configuración y los perfiles de sesión se conservan para el mismo usuario de Windows. No se necesita Microsoft Excel para generar reportes.

Página pública de descarga, sin iniciar sesión ni descarga automática al abrirla:
https://github.com/vguardiafontana/smartpost-web/releases/latest

El instalador y una instalación limpia se prueban antes de publicar.
