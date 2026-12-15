# Validación de una entrega de Windows

## Entorno

Windows 10/11 de 64 bits, sin Python, Node.js, Chrome ni Microsoft Excel instalados. Utilizar un perfil y grupos de prueba; nunca datos de producción en pruebas automatizadas.

## Lista de comprobaciones

- [ ] Instalar o actualizar desde el ejecutable publicado. Verificar el inicio sin consola, el icono y la versión.
- [ ] Reiniciar y confirmar que la configuración, los grupos de destino, el historial y los perfiles se conservan.
- [ ] Vincular WhatsApp por QR en Baileys; cerrar y abrir nuevamente. Confirmar que la sesión permanece vinculada.
- [ ] Probar varios textos y adjuntos consecutivos a un chat de prueba; comprobar su recepción y que no se duplican.
- [ ] Interrumpir y restablecer la red entre envíos. Confirmar la reconexión y que sólo se solicita un QR si corresponde.
- [ ] Cambiar al motor WhatsApp Web y verificar sus funciones. Volver a Baileys.
- [ ] Archivar y desarchivar con el mismo botón, verificando que la operación no invierte su sentido tras una interrupción.
- [ ] Ejecutar Reportes y Visitas en modo de prueba. Comprobar los clientes configurados, las visitas y Same day en ruta separado.
- [ ] Comparar el contenido de un XLSX con la plantilla: encabezados, identificadores de texto, fechas, fórmulas, valores guardados, tablas y estilos. Verificar que la conversión no requiere Excel ni internet.
- [ ] Confirmar los filtros por cliente, las reglas de sábado y el rango especial de APOLLO.
- [ ] Generar varias tandas en una fecha y comprobar que los archivos antiguos no se pisan.
- [ ] Verificar Cambio de estado V1 y V2, búsqueda de guías, mensajes a choferes, distribuidores, preparación de denuncias y etiquetas. Utilizar registros autorizados de prueba.
- [ ] Verificar segunda y tercera visita con evidencias insuficientes y consultas que fallan.
- [ ] Comprobar que una actualización aplica sólo después del cierre de SmartPost y que no quedan navegadores antiguos ni copias redundantes del runtime Node.js.
- [ ] Desinstalar una instalación de prueba; confirmar que los datos personales no se eliminan.

## Evidencia automática

Los flujos de GitHub ejecutan las pruebas del código y del puente, compilan el instalador y verifican una instalación limpia. Cada release incluye un informe de la prueba instalada y la suma SHA-256. Las pruebas de envío real y de una cuenta Epresis requieren validación autorizada y no se sustituyen por simulaciones.