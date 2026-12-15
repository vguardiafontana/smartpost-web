# Mantenimiento y contribuciones

## Desarrollo

- Mantener la lógica operativa compartida entre Desktop y Web. Los cambios exclusivos de una interfaz no deben sustituir la implementación de la otra.
- Conservar las reglas documentadas en [REGLAS_REPORTES.md](assets/REGLAS_REPORTES.md), incluyendo los tipos de datos, reglas especiales y validaciones de la plantilla. Si se modifica un recurso verificado por SHA-256, actualizar su hash de forma explícita.
- Cambio de estado V1 (arribos) y V2 (rendición de chofer) permanecen disponibles en Desktop; V2 también está en Web.
- Verificar la cantidad de fotos requerida por número de visita. Una consulta fallida no equivale a falta de evidencia.
- Mantener separadas las acciones para consultar mensajes de una denuncia y abrir la carpeta de PDFs. Los CAPTCHA son manuales.
- Conservar la confirmación del destino, el registro de envíos y la recuperación sin reenvíos inciertos. El motor alternativo de WhatsApp Web debe seguir disponible.
- No versionar credenciales, sesiones, datos de usuarios ni exportaciones operativas. Las pruebas usan datos sintéticos, servicios simulados y perfiles temporales.

## Validación

Ejecutar las pruebas con las dependencias indicadas en [README_BUILD.md](packaging/README_BUILD.md). Los tests de interfaz se aíslan en procesos independientes; los del puente de WhatsApp se ejecutan con Node.js, sin utilizar cuentas reales.

Antes de publicar un cambio de Desktop, revisar la [lista de comprobaciones](docs/PLAN_PRUEBAS_WINDOWS.md). La aplicación instalada no requiere dependencias adicionales.

## Entregas

Cada cambio de Desktop publicado en main activa el flujo de construcción, pruebas del ejecutable, instalación limpia y creación de un release. La versión combina la versión base de Inno Setup y el número de build. Los assets mantienen nombres estables:

- SmartPost_Instalador.exe
- SHA256SUMS.txt
- installed-self-test.json

Actualizar [CHANGELOG.md](CHANGELOG.md) con cambios verificables, agrupados en Novedades, Mejoras y Correcciones. Las notas de cada entrega se extraen de la sección más reciente. No modificar el historial de entregas publicadas.

El enlace de descarga estable apunta a [Releases](https://github.com/vguardiafontana/smartpost-web/releases/latest), para que la descarga sea una acción explícita. Una compilación fallida no reemplaza la última versión válida.