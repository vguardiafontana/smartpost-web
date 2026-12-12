// El protocolo ocupa stdout. Algunas dependencias imprimen sesiones mediante
// console.info, por lo que tampoco se deben redirigir esos datos a los logs.
for (const method of ['log', 'info', 'debug', 'warn', 'error', 'trace', 'dir']) {
  console[method] = () => {};
}
