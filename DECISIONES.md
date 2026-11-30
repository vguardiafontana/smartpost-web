# Decisiones

- El trabajo parte del commit indicado en el plan y usa un directorio separado.
- La primera instalación se ejecutó con `--ignore-scripts`; después se verificó `npm ci --omit=dev` y la importación de Baileys.
- El gateway conserva el método de envío con Playwright y su registro histórico detrás del adaptador. La lógica de lotes de Reportes pasó a `report_delivery.py`.
- Con Baileys, Búsqueda de guías abre un enlace sin texto. Archivar y desarchivar pide confirmación para usar WhatsApp Web, como establece el plan.
- El modo piloto permite envíos de prueba desde Configuración y requiere un destino elegido explícitamente. Se puede configurar WhatsApp en una copia sin credenciales de Epresis.
- Las dos pruebas antiguas que miraban el archivo de Reportes se ajustaron al destino del código. La prueba Web anterior esperaba que Linux omitiera la descarga de XLS. Eso cambió antes de esta migración. La prueba ahora verifica que Linux descarte una respuesta que no es XLS.
