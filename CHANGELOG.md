# Historial de versiones

Los cambios relevantes de SmartPost se documentan aquí. Desktop utiliza una versión base de tres componentes y un número de compilación adicional. El detalle de las versiones anteriores se conserva en [GitHub Releases](https://github.com/vguardiafontana/smartpost-web/releases).

## 3.1.0 — 2026-12-30

### Últimas mejoras

- Domicilio incorrecto y Devoluciones comparten estadísticas entre la web y los equipos vinculados. Cada guía queda reservada mientras se gestiona el aviso.
- SmartPost Web incorpora Distribuidor, Arribo de paquetes, Reportes nocturnos y el Asistente. Los mensajes se preparan para abrirlos en WhatsApp y los reportes se pueden descargar o compartir.

- Devoluciones conserva los avisos confirmados por guía entre días, incluye seller y dirección en cada pedido y deja de contar las guías que pasan a otros estados.
- Al consultar pedidos, podés ver el mensaje original, el chofer y la fecha de los avisos anteriores sincronizados con el equipo.

- Las tablas de escritorio permiten copiar celdas sueltas con Ctrl, rangos con Shift y todos los datos visibles con Ctrl+A y Ctrl+C.
- El cierre de Devoluciones cuenta cada guía una vez por período y separa los avisos confirmados, los paquetes pendientes y las devoluciones registradas en Epresis. Cada cifra abre sus guías y el resumen se puede copiar directamente.

- Domicilio incorrecto consulta las incidencias del día, prepara avisos para clientes y muestra el QR Flex cuando falta el teléfono.
- Devoluciones agrupa los avisos por distribuidor y permite seguir en Epresis las cancelaciones, los rechazos y las segundas visitas. Ambos módulos incluyen mensajes editables e historial por fecha.
- Reportes nocturnos permite combinar filtros por columna. El visor de QR, la copia de guías y los cambios masivos respetan la selección visible.

- La web permite verificar y guardar el acceso a Epresis desde Configuración. La contraseña queda cifrada y se usa en los próximos inicios de sesión del servidor.
- El reporte de las 21 se envía como foto. Se evita repetir el mismo cierre al regenerarlo en los dos minutos siguientes.
- Las capturas en ruta muestran la zona y llevan el mensaje «En ruta» en la primera imagen.
- El asistente conserva el contexto de las consultas, presenta los pedidos en tablas y permite pedir otros formatos sin repetir la búsqueda.

### Novedades

- Asistente IA con dictado, lectura de fotos y un resumen para confirmar cada tarea. Permite preparar denuncias y mensajes por seller desde una instrucción.
- Reportes nocturnos de Clover BI con visor de QR, cambios por lote y exportación de efectividad por zona para FLEX.
- Búsqueda de códigos de cuatro dígitos por guía agente o remito.

- Generación de reportes y visitas sin Microsoft Excel ni conexión durante la conversión.
- Exportaciones organizadas por fecha y tanda, con resultados de prueba conservados.
- Actualizaciones en segundo plano con aviso, barra de progreso y opción de reiniciar ahora o más tarde.

### Mejoras

- Una sola sesión autenticada de Epresis durante la preparación del lote de reportes y visitas.
- Menor procesamiento de planillas y configuración; preservación de sus formatos y datos.
- Distribución de Windows con un único navegador Chromium y un runtime Node.js compartido.
- Retiro de componentes obsoletos de la instalación sin afectar perfiles, configuración ni archivos de trabajo.
- Actualización de Baileys a 7.2.3, con almacenamiento persistente de claves y reconexión del mismo socket.

### Correcciones

- La actualización de Desktop muestra el progreso de instalación y vuelve a abrir la aplicación al finalizar.
- Denuncias limpia los datos anteriores al buscar otra tanda y muestra un año de nacimiento estimado a partir del DNI.
- Recuperación ante desconexiones temporales de WhatsApp sin solicitar una vinculación innecesaria.
- Inicio y vinculación más robustos en equipos nuevos.
- Validación de confirmaciones de envío y recuperación de consultas previas sin duplicar mensajes.
- Conservación de las funciones de búsqueda, cambio de estado, generación de etiquetas, reportes y mensajería.
