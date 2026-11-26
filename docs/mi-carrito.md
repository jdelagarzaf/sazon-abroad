# Mi carrito de compras

Implementado el 25 de noviembre de 2026. La página `/mi-carrito`, accesible desde la navegación, reúne la compra de varias recetas. La selección de tiendas, búsqueda web, distribución automática y listas por negocio se trasladaron allí; ya no se muestran en la receta.

## Uso

1. En una receta, completa las propuestas y las cantidades. El icono de carrito de cada fila añade solo ese ingrediente; **Añadir todos al carrito** añade todas las filas con propuesta. Se informa de las que aún están pendientes y no se añadieron.
2. Continúa buscando o creando otras recetas y añade sus ingredientes. **Ver mi carrito** y la navegación llevan a la compra conjunta.
3. El carrito muestra una sola tarjeta por nombre de producto normalizado, en tres columnas en escritorio y dos en pantallas pequeñas. Suma las cantidades compatibles aunque las recetas describan presentaciones distintas: 100 g + 0,2 kg = 300 g. Reconoce también `gr.`, `gramo`, `gramos` y `grammi`. Las unidades incompatibles se conservan dentro de esa misma tarjeta, por ejemplo **100 g + 1 taza**; las cantidades desconocidas se indican pendientes, con el número de aportaciones. No adivina equivalencias entre nombres, densidades ni pesos por pieza.
4. Las recetas de origen aparecen siempre como subtítulo con enlaces, sin «Ver recetas» desplegable y sin repetir una receta que aporte varias filas. **Notas de cocina** conserva los ajustes y las presentaciones originales. Puedes quitar un producto con todas sus aportaciones, vaciar la compra o cambiar la ciudad.
5. Elige tus cadenas preferidas u otros comercios y pulsa **Buscar dónde comprar todo**. Ya no hay casillas de ingredientes: se incluyen todos los productos del carrito, también si un formulario antiguo envía una selección parcial. Para excluir uno, quítalo del carrito. Se consulta cada nombre de producto una vez. La distribución conjunta minimiza las cadenas entre los resultados encontrados, respetando las preferencias. Puedes cambiar la asignación sin consumir más búsquedas y usar las listas por negocio.

## Actualización y persistencia

Añadir una fila guarda una copia de su propuesta, cantidad y notas. La identidad es receta + fila: volver a añadirla actualiza su aportación sin duplicar cantidades. Una fila igual desde otra receta sí aporta otra cantidad. Los cambios posteriores en la receta no alteran silenciosamente una compra ya preparada: vuelve a añadir esa fila para actualizarla. Añadir una fila idéntica conserva la búsqueda existente; cambiar el contenido invalida la distribución anterior y las marcas de comprado. Vaciar inicia una compra nueva.

El carrito se guarda en la tabla `carts` de la misma SQLite local que los borradores, separado de la lista de recetas. Cada sesión de navegador tiene su propio carrito; las cookies determinan el acceso. No hay sincronización de cuentas. Borrar una receta conserva las copias de sus productos en el carrito, aunque el enlace a esa receta dejará de estar disponible.

Un carrito reúne un país e idioma de destino. La primera receta añadida establece ese contexto; las siguientes deben coincidir para evitar mezclar términos de distintos destinos. La ciudad se puede cambiar en el carrito. Para cambiar de país o idioma, termina o vacía la compra anterior y añade una receta del nuevo destino.

Los formularios conservan CSRF y revisión de versión. Las escrituras desde pestañas antiguas se rechazan; una búsqueda activa impide modificar sus ingredientes. Reiniciar el servidor conserva el carrito y permite reintentar una tarea interrumpida. La cola sigue siendo de un proceso, compartida con las tareas locales de IA.

## Límites y búsquedas

- Hasta 128 aportaciones de ingredientes de recetas; la búsqueda admite todos sus productos únicos. La enumeración del optimizador depende de las cadenas configuradas (hasta ocho), no de las combinaciones de ingredientes.
- Se mantiene el tope de 25 intentos nuevos al día UTC y la caché de 24 horas. Un carrito grande puede producir resultados parciales al agotarlo; el resto queda indicado. El traslado no aumenta el límite ni activa pagos.
- Se conserva el filtro de dominios y pertinencia y la búsqueda de respaldo cuando está habilitada. Producto, formato, stock y sucursal/envío siguen por confirmar. No se inventan precios.

## Comprobación

111 pruebas de regresión y comportamiento. Las del carrito incluyen aislamiento de sesiones, CSRF, revisiones antiguas, suma entre recetas y presentaciones, incorporación individual, actualización sin duplicados, unidades incompatibles en una sola tarjeta, cantidades pendientes, límites, búsqueda de todo el carrito sin casillas, más de ocho productos, asignaciones, eliminación, cambio de ciudad, destinos incompatibles y recuperación tras reiniciar. Las respuestas de búsqueda se simulan en estas pruebas.

En navegador se añadieron 5 g de coriandolo de «Quesadillas de prueba» y 10 g de otra receta de prueba: apareció una compra de 15 g con enlaces a ambas. Se comprobó añadir primero una fila y luego toda la receta sin duplicarla. Revisión visual en escritorio y 390 × 844, sin desbordamiento horizontal en receta ni carrito. No se realizó una nueva consulta real a Tavily en esta fase; su cupo diario ya estaba agotado.

![Carrito compacto con recetas visibles y cantidades sumadas](images/carrito-compacto-desktop.jpg)
![Búsqueda de todo el carrito](images/carrito-buscar-todo.jpg)
![Dos columnas en móvil](images/carrito-compacto-mobile.jpg)
