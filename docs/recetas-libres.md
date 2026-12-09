# Recetas propias y lista adaptada

**Recetas** es tu colección de recetas web guardadas. Abre una tarjeta para volver a editar sus ingredientes y cantidades o utiliza el buscador para encontrar otro plato.

## Recorrido de demostración

1. Busca un plato, por ejemplo «ensalada de pepino», y pulsa **Guardar y adaptar**. Si la página no permite importar sus ingredientes, puedes pegarlos. Usa este formato:

```text
Ensalada de pepino
Ingredientes
200 g de pepino
1 taza de yogur natural
Eneldo al gusto
Preparación
Corta el pepino y mezcla con el yogur.
Añade el eneldo.
```

2. Revisa la tabla **Producto / original · Cantidad**: la propuesta de compra aparece como texto principal y el ingrediente original debajo, sin repetir cantidades. Cuando aún no hay propuesta, se muestra el original y «Propuesta pendiente». El engranaje **Settings**, arriba a la derecha, abre el modal de título, países, idiomas, ciudad y restricciones. Milán (`Milano`) es el ejemplo inicial.
3. Usa **+** para añadir un ingrediente o el **lápiz** de una fila para editarlo. El mismo modal permite guardar nombre, cantidad, término local, platillo/función y presentación. **×** quita la fila; se conserva al menos un ingrediente. Los pasos se traducen con Ollama al idioma de la interfaz. Usa **Ver pasos originales** para consultar el texto de origen y el lápiz para corregirlo.
4. Al guardar la receta por primera vez, la IA local busca propuestas para los ingredientes que quedaron pendientes. Puedes usar **Enviar** junto al **+** para generarlas para toda la receta o **↻** para una sola fila. La primera alternativa se selecciona cuando hay una sustitución y en el modal puedes cambiarla o conservar el original. Para un ingrediente nuevo también existe **Añadir y generar**. El progreso se muestra sin ocultar la tabla. La cantidad de un sustituto distinto queda **Por confirmar** hasta que la indiques. Si vuelve a proponerse el mismo sustituto, se conserva su cantidad. Si falla el modelo, puedes reintentar desde la receta guardada.
5. Los pasos se muestran a la derecha en escritorio y debajo en pantallas pequeñas. El icono **?** de los productos con notas muestra ajustes, limitaciones, presentación y advertencias al pasar el ratón, enfocar con el teclado o pulsarlo. **Escape** cierra la nota; también se cierra al pulsar fuera. Al pulsar el nombre del producto se abre su búsqueda manual en otra pestaña, sin consumir créditos de Tavily. Se eliminaron las secciones separadas **Tu lista de compra** y **Búsqueda manual de apoyo**.
6. Añade lo que necesitas con el icono de carrito de una fila o **Añadir todos al carrito**. Puedes continuar con otras recetas: las aportaciones compatibles se suman. Abre **Mi carrito** para seleccionar cadenas, buscar dónde comprar todo junto y distribuirlo por negocio. Volver a añadir la misma fila actualiza su copia sin duplicarla. Consulta [Mi carrito](mi-carrito.md), [compra por tienda](compras-por-tienda.md) y [activación del buscador](comercios.md).

La búsqueda web y Ollama permiten consultar ingredientes como pepino, yogur o eneldo. Revisa los términos generados y sus referencias en el editor. No se declara seguridad para alergias a partir del nombre o del resultado del modelo.

## Extracción y cantidades

La extracción al pegar una receta es determinista y editable. Usa **una línea por ingrediente** y los títulos **Ingredientes** y **Preparación/Instrucciones/Pasos/Elaboración**. Separa manualmente los ingredientes si vienen en un solo párrafo. La IA local se usa para traducir y proponer adaptaciones culinarias.

**Guardar y adaptar** lee los ingredientes, el rendimiento, la cocina y la foto de las páginas que los publican como datos Recipe en JSON-LD. También lee ingredientes marcados en HTML y listas reconocibles bajo el encabezado de ingredientes. Al abrir un enlace guardado antes de la importación, la app intenta importarlo en ese momento. El editor admite hasta 64 ingredientes por receta web y enlaza la preparación original. Si la importación falla, puedes reintentar, buscar otra versión o pegar los ingredientes. Volver a guardar la misma receta reabre el borrador y conserva tus cambios. [Formato Recipe de Schema.org](https://schema.org/Recipe)

El borrador conserva el texto pegado. Se reconocen cantidades iniciales, fracciones simples y mixtas y los calificadores explícitos «al gusto» y «cantidad necesaria». Las líneas ambiguas se conservan como texto editable. No se adivinan porciones, densidad, pesos por pieza ni cantidades ausentes. Límites: 6000 caracteres y 16 ingredientes; pasos editables hasta 6000 caracteres.

La consolidación suma fracciones exactas cuando producto, presentación y unidad coinciden. Convierte kg a g y l a ml; normaliza unidades de cucharas, tazas y piezas. No convierte tazas a gramos, cucharadas a mililitros ni números sin unidad a piezas. Cantidades con calificadores o desconocidas permanecen separadas. Cada compra conserva los ID de las filas que la originaron; esos ID pertenecen al documento, no al catálogo de alimentos.

## Pasos y sustituciones

El editor muestra los pasos publicados en los datos de la receta o en una sección de preparación que pueda identificar en la página. Incluye un enlace a la fuente. Al abrir una receta guardada antes de esta función, la app intenta recuperar el nombre del plato y completar los pasos vacíos. Conserva los títulos y los pasos que ya editaste. La tabla muestra el producto elegido, la cantidad y el ingrediente original. El icono **?** conserva los ajustes y limitaciones de cada propuesta. El carrito suma cantidades compatibles al distribuir la compra entre tiendas.

Cambiar país, idiomas, restricciones, nombre, uso o presentación invalida las propuestas afectadas y la búsqueda de comercios. Editar solo una cantidad conserva las opciones. Cambiar solo la ciudad conserva las traducciones y descarta las búsquedas anteriores. La selección de un sustituto es independiente del término local del original. Al regenerar, se actualiza la selección principal; solo se conserva una cantidad de sustituto ya introducida si sigue siendo exactamente el mismo producto.

## Persistencia y ejecución

Los borradores se guardan en `.runtime/recipes.sqlite`, fuera de Git, ligados a una sesión del navegador. Se pueden reabrir desde **Pegar mi receta → Tus borradores**. Otra sesión no puede abrirlos conociendo su URL. El secreto de sesión se crea localmente en `.runtime/session-secret` o se configura mediante `SAZON_SESSION_SECRET`. Borrar las cookies elimina el acceso; no es un sistema de cuentas, copia de seguridad o sincronización. La interfaz permite borrar un borrador cuando no tiene una tarea en curso.

Los formularios del espacio de recetas usan token CSRF y revisión de versión. Una edición antigua se rechaza en vez de sobrescribir cambios de otra pestaña. La cola admite una tarea activa y dos en espera por proceso. Las traducciones se hacen por ingrediente, con la caché existente; no se lanza una inferencia simultánea por cada alimento. Los errores preservan el borrador y las traducciones parciales ya guardadas. Reiniciar el servidor interrumpe la tarea y habilita reintentar.

Usar **un proceso** Flask/Waitress para esta entrega: la cola es local al proceso. No ejecutar múltiples workers sin trasladar la cola y su registro a un servicio compartido. La SQLite es almacenamiento de documentos/caché, no una base de equivalencias culinarias hardcoded.
