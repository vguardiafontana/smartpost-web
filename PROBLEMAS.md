# Problemas

- npm informó `install-scripts ... not yet covered by allowScripts` para Baileys y protobufjs. `npm ci`, las importaciones y las pruebas Node se ejecutaron correctamente. Los scripts quedaron bajo la política de npm.
- Primera compilación detenida por tres tests: `KeyError: 'base_url'` en `test_linux_does_not_download_excel_requiring_windows_com`, y dos `AssertionError` porque las pruebas buscaban `final_visitas_close_delay_ms` y `pending_retry` en el archivo anterior. Se corrigieron las expectativas y se reinició la compilación.
- La vinculación real, la aceptación de mensajes por WhatsApp y el despliegue en una VM limpia quedan pendientes. La instalación de uso diario conserva su AppId. El piloto se abre desde la copia empaquetada en un directorio distinto.
- La revisión de redistribución de `libsignal` queda para después de la prueba local y antes de cualquier publicación.
