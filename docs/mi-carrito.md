# Mi carrito de compras

Implementado el 25 de noviembre de 2026. La página `/mi-carrito`, accesible desde la navegación, reúne la compra de varias recetas. La selección de tiendas, búsqueda web, distribución automática y listas por negocio se trasladaron allí; ya no se muestran en la receta.

## Uso

1. En una receta, completa las propuestas y las cantidades. El icono de carrito de cada fila añade solo ese ingrediente; **Añadir todos al carrito** añade todas las filas con propuesta. Se informa de las que aún están pendientes y no se añadieron.
2. Continúa buscando o creando otras recetas y añade sus ingredientes. **Ver mi carrito** y la navegación llevan a la compra conjunta.
3. El carrito muestra una lista compacta de checkout: una fila por nombre de producto normalizado, con recetas como subtítulo, cantidad alineada a la derecha y botón para quitar. En escritorio la lista ocupa la izquierda y el buscador la derecha; en móvil se apilan. El nombre usa menos ancho que la cantidad (proporción 40/60 del espacio de ambas columnas en escritorio). No utiliza tarjetas separadas. Suma las cantidades compatibles aunque las recetas describan presentaciones distintas: 100 g + 0,2 kg = 300 g. Reconoce también `gr.`, `gramo`, `gramos` y `grammi`. Las unidades incompatibles se conservan dentro de esa misma fila, por ejemplo **100 g + 1 taza**; las cantidades desconocidas se indican pendientes, con el número de aportaciones. No adivina equivalencias entre nombres, densidades ni pesos por pieza.
4. Las recetas de origen aparecen siempre como subtítulo con enlaces, sin «Ver recetas» desplegable y sin repetir una receta que aporte varias filas. El icono **?**, solo en productos con notas, muestra los ajustes y presentaciones al pasar el ratón, enfocar con teclado o pulsarlo. **Escape** o pulsar fuera lo cierra. Se reutiliza el mismo popover accesible de los ingredientes; las notas no ocupan espacio en las filas. Puedes quitar un producto con todas sus aportaciones, vaciar la compra o cambiar la ciudad.
5. Elige tus cadenas preferidas u otros comercios y pulsa **Buscar dónde comprar todo**. Se incluyen todos los productos del carrito. Cada nombre se busca primero en las tiendas preferidas. Con la opción de otros comercios, los ingredientes mexicanos de especialidad pendientes pueden buscarse en Kathay y MexSabores. La distribución conjunta minimiza las tiendas entre los resultados encontrados y respeta las preferencias.
6. Si un ingrediente tiene una alternativa de receta, el botón **Usar … en el carrito** aplica el cambio a la compra. Abre sus notas para ver los ajustes de preparación y vuelve a buscar. La cantidad documentada se aplica cuando coincide la cantidad de la receta base. Una cantidad editada queda por confirmar.
7. Con las tiendas asignadas, pulsa **Consultar precios** para leer el importe publicado en las fichas compatibles. El subtotal orientativo suma envases completos cuando se puede comparar la cantidad de la receta con el formato de venta. Los productos con cantidad pendiente y los gastos de envío quedan fuera del subtotal. En **Ver fuentes y fecha de consulta** puedes abrir la ficha y ver cuándo se consultó su precio.
6. Al terminar, **la misma lista** se reordena bajo encabezados con logo y nombre de tienda. Cada producto aparece una sola vez, conserva su cantidad, recetas y notas, y convierte el nombre del producto en enlace a su ficha o catálogo, sin un «Ver producto» adicional. Los pendientes siguen en **Sin tienda asignada**. Se eliminaron la tabla separada de asignaciones y las listas adicionales por negocio. **Cambiar tienda** solo aparece si la fila tiene más de una tienda candidata. **Guardar distribución** y **Optimizar de nuevo** permiten modificar la asignación sin más búsquedas. Las casillas que aparecen tras la búsqueda son para marcar lo comprado y persisten en este navegador.

## Actualización y persistencia

Añadir una fila guarda una copia de su propuesta, cantidad y notas. La identidad es receta + fila: volver a añadirla actualiza su aportación sin duplicar cantidades. Una fila igual desde otra receta sí aporta otra cantidad. Los cambios posteriores en la receta no alteran silenciosamente una compra ya preparada: vuelve a añadir esa fila para actualizarla. Añadir una fila idéntica conserva la búsqueda existente; cambiar el contenido invalida la distribución anterior y las marcas de comprado. Vaciar inicia una compra nueva.

El carrito se guarda en la tabla `carts` de la misma SQLite local que los borradores, separado de la lista de recetas. Cada sesión de navegador tiene su propio carrito; las cookies determinan el acceso. No hay sincronización de cuentas. Borrar una receta conserva las copias de sus productos en el carrito, aunque el enlace a esa receta dejará de estar disponible.

Un carrito reúne un país e idioma de destino. La primera receta añadida establece ese contexto; las siguientes deben coincidir para evitar mezclar términos de distintos destinos. La ciudad se puede cambiar en el carrito. Para cambiar de país o idioma, termina o vacía la compra anterior y añade una receta del nuevo destino.

Los formularios conservan CSRF y revisión de versión. Las escrituras desde pestañas antiguas se rechazan; una búsqueda activa impide modificar sus ingredientes. Reiniciar el servidor conserva el carrito y permite reintentar una tarea interrumpida. La cola sigue siendo de un proceso, compartida con las tareas locales de IA.

## Límites y búsquedas

- Hasta 128 aportaciones de ingredientes de recetas; la búsqueda admite todos sus productos únicos. La enumeración del optimizador depende de las cadenas configuradas (hasta ocho), no de las combinaciones de ingredientes.
- Se mantiene el tope de 25 intentos nuevos al día UTC y la caché de 24 horas. Un carrito grande puede producir resultados parciales al agotarlo; el resto queda indicado. El traslado no aumenta el límite ni activa pagos.
- Las búsquedas de productos y las consultas de precios son independientes. Una ficha puede requerir un código postal para publicar el precio y mostrar disponibilidad. Las consultas de precios reutilizan durante una hora los importes obtenidos y durante cinco minutos las fichas sin importe legible.

## Comprobación

112 pruebas de regresión y comportamiento. Las del carrito incluyen aislamiento de sesiones, CSRF, revisiones antiguas, suma entre recetas y presentaciones, incorporación individual, actualización sin duplicados, unidades incompatibles en un solo producto, cantidades pendientes, límites, búsqueda de todo el carrito sin casillas, más de ocho productos, asignaciones, eliminación, cambio de ciudad, destinos incompatibles y recuperación tras reiniciar. La regresión del agrupado verifica una sola aparición de cada producto, encabezados de tiendas y pendientes, ausencia de listas duplicadas y movimiento entre grupos al fijar otra tienda, sin consultas externas. Las respuestas de búsqueda se simulan en estas pruebas.

En navegador se añadieron 5 g de coriandolo de «Quesadillas de prueba» y 10 g de otra receta de prueba: apareció una compra de 15 g con enlaces a ambas. Se comprobó añadir primero una fila y luego toda la receta sin duplicarla. Revisión visual en escritorio y 390 × 844, sin desbordamiento horizontal en receta ni carrito. No se realizó una nueva consulta real a Tavily en esta fase; su cupo diario ya estaba agotado.

![Lista única agrupada por tienda y buscador a la derecha](images/carrito-tiendas-integradas-desktop.jpg)
![Agrupado en móvil](images/carrito-tiendas-integradas-mobile.jpg)

Actualización visual del 26 de noviembre de 2026: lista continua sin tarjetas, notas en «?» y comprobación en escritorio y 390 × 844. Se verificaron clic, cierre con Escape y márgenes del popover en móvil, sin desbordamientos. Las 111 pruebas existentes siguen pasando.

Comprobación posterior del 26 de noviembre: una búsqueda real del carrito de demostración encontró fichas de coriandolo, mozzarella y tortilla en Esselunga; sale da cucina quedó sin ficha pertinente. Se verificaron 4 filas únicas, dos encabezados (Esselunga y pendientes), guardar asignación, optimizar y persistir una marca de comprado al recargar (se desmarcó tras probar). En escritorio el nombre medía aproximadamente 173 px y la cantidad 260 px; en móvil no hubo desbordamiento horizontal. La evidencia web no confirma presentación exacta, stock ni sucursal. No se aumentó el tope diario ni se activaron pagos.

Ajuste del 26 de noviembre de 2026: el nombre enlaza a la evidencia de la tienda asignada; los pendientes siguen como texto. Se oculta «Cambiar tienda» cuando solo existe una candidata y se conserva el control cuando hay alternativas. La regresión comprueba ambos casos y que el enlace cambie al asignar otra tienda. Suite: 112 pruebas aprobadas.
