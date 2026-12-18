<p align="center">
  <img src="docs/screenshots/logo.png" width="76" alt="SmartPost">
</p>

<h1 align="center">SmartPost</h1>

<p align="center">
  Plataforma de operaciones para logística de última milla.<br>
  Gestión de envíos, reportes y comunicación con distribuidores desde un único lugar.
</p>

<p align="center">
  <a href="https://github.com/vguardiafontana/smartpost-web/releases/latest"><img src="https://img.shields.io/github/v/release/vguardiafontana/smartpost-web?label=Desktop&color=7457d9" alt="Última versión"></a>
  <a href="https://github.com/vguardiafontana/smartpost-web/actions/workflows/build-installer.yml"><img src="https://github.com/vguardiafontana/smartpost-web/actions/workflows/build-installer.yml/badge.svg" alt="Compilación de Windows"></a>
  <a href="https://github.com/vguardiafontana/smartpost-web/actions/workflows/verify-web-container.yml"><img src="https://github.com/vguardiafontana/smartpost-web/actions/workflows/verify-web-container.yml/badge.svg" alt="Contenedor web"></a>
</p>

<p align="center">
  <a href="https://github.com/vguardiafontana/smartpost-web/releases/latest"><strong>Descargar para Windows</strong></a>
  &nbsp;·&nbsp;
  <a href="https://smartpost-web.onrender.com/"><strong>Abrir SmartPost Web</strong></a>
  &nbsp;·&nbsp;
  <a href="CHANGELOG.md">Historial de versiones</a>
</p>

![SmartPost Desktop: pantalla de inicio](docs/screenshots/desktop.png)

## Acerca del proyecto

SmartPost reúne las tareas diarias de una operación de distribución. Se integra con Epresis para consultar guías y gestionar estados, convierte las exportaciones en planillas listas para distribuir y centraliza la comunicación operativa por WhatsApp. Dispone de un cliente nativo para Windows y una interfaz web adaptable a celulares.

## Funcionalidades

| Módulo | Desktop | Web |
| :--- | :---: | :---: |
| Búsqueda por guía, remito o guía agente | ✓ | ✓ |
| Cambio de estado masivo | V1 y V2 | V2 |
| Reportes por cliente, visitas y reportes por filtros | ✓ | ✓ |
| Same day en ruta | Independiente | ✓ |
| Verificación de evidencia fotográfica por visita | ✓ | ✓ |
| Creación de guías y etiquetas | ✓ | ✓ |
| Mensajes a choferes con plantillas y números editables | Envío integrado | Abrir WhatsApp |
| Consulta y mensajes directos a distribuidores | ✓ | — |
| Preparación de denuncias y mensajes por cliente | Datos, PDF y mensajes | Datos para copiar |
| Administración de la sesión de WhatsApp y chats | ✓ | — |

### Windows

- Instalador autónomo: no requiere Python, Node.js, Google Chrome ni Microsoft Excel.
- Generación local de archivos XLSX, con fórmulas, formatos, validaciones y valores disponibles sin Excel.
- Archivos organizados por fecha y tanda; se conserva el resultado de cada ejecución, incluida la modalidad de prueba.
- Envíos mediante Baileys, con WhatsApp Web como alternativa seleccionable.
- Actualizaciones desde el cliente y versión visible en el panel de navegación.

### Web

Acceso adaptable a escritorio y celular, protegido por autenticación. Las operaciones de Epresis y la generación de archivos se ejecutan en el servidor; los mensajes pueden abrirse en el WhatsApp del usuario. El servicio usa almacenamiento persistente para el estado de los trabajos cuando está configurada una base de datos.

## Instalación

1. Abrí la [página de la última versión de Desktop](https://github.com/vguardiafontana/smartpost-web/releases/latest).
2. En **Assets**, descargá `SmartPost_Instalador.exe` y ejecutalo en Windows 10/11 de 64 bits.
3. Configurá el acceso autorizado a Epresis y verificá los grupos de destino. Si vas a enviar por WhatsApp, vinculá tu cuenta desde la aplicación.

Cuando SmartPost te avise que hay una versión nueva, elegí **Descargar e instalar**. También podés usar **Buscar actualizaciones**. Mientras la aplicación descarga, instala y comprueba la nueva versión, podés seguir trabajando. Al llegar al 100 %, elegí **Reiniciar ahora** o **Más tarde** para usarla en la próxima apertura. Se conservan la configuración y las sesiones.

La conversión de planillas funciona localmente, sin conexión. Consultar Epresis, enviar mensajes y obtener actualizaciones requiere internet.

## Arquitectura

| Componente | Tecnología |
| :--- | :--- |
| Cliente de escritorio | Python, PySide6 y workers en segundo plano |
| Servidor e interfaz web | FastAPI, JavaScript y CSS |
| Integración con Epresis | Playwright y solicitudes HTTP autenticadas |
| Generación y lectura de archivos | openpyxl, xlrd y formatos CSV |
| Comunicación operativa | Baileys sobre Node.js; alternativa basada en Playwright |
| Persistencia | SQLite, YAML y PostgreSQL en despliegues web configurados |
| Distribución | PyInstaller, Inno Setup, Docker y GitHub Actions |

La lógica de negocio se mantiene en módulos de Python compartidos. La interfaz de escritorio delega operaciones de red y procesamiento a workers para no bloquear la ventana principal. La capa de mensajería separa los destinos y contenidos del motor de transporte, y registra las confirmaciones para evitar reenvíos automáticos inciertos.

## Desarrollo

El repositorio está organizado por dominio funcional:

```text
app/
  core/                 Configuración, persistencia y utilidades
  gui/                  Interfaz de escritorio
  descarga/             Sesión y consultas a Epresis
  procesamiento/        Validación y normalización
  reportes/             Generación de planillas
  delivery/             Servicio de mensajería
  web/                  API e interfaz adaptable
whatsapp_bridge/        Integración de Baileys
assets/                 Plantilla, reglas y recursos gráficos
packaging/              Construcción del instalador
tests/                  Pruebas de regresión e integración simulada
```

- [Compilar el instalador de Windows](packaging/README_BUILD.md)
- [Desplegar la versión web](deploy/SMARTPOST_WEB_RENDER.md)
- [Validar una versión](docs/PLAN_PRUEBAS_WINDOWS.md)
- [Convenciones de mantenimiento](CONTRIBUTING.md)

## Seguridad y alcance

Proyecto de herramientas operativas para uso autorizado. Las credenciales, cookies, perfiles de WhatsApp y configuraciones personales se mantienen fuera del repositorio y del instalador. Las verificaciones CAPTCHA se completan manualmente. Las integraciones dependen de servicios de terceros y no garantizan disponibilidad continua ni compatibilidad indefinida.

Cada release de Windows incluye el instalador, su SHA-256 y el resultado de la prueba de instalación. Las pruebas automatizadas de mensajería no realizan envíos a contactos reales.