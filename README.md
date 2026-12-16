# Sazón Abroad

Sazón Abroad helps international students cook familiar dishes abroad. Save a recipe, review local ingredient names and substitutes, adjust servings, and turn several recipes into shopping lists organized by store. The interface supports English, Spanish and Italian.

**Web & Data Science 2026/27 · Team 24**

In a Milan trial with six saved Mexican recipes, the planner found product listings for **64 of 81 shopping-list items (79.0%)**. This measures listing coverage. Product suitability and stock still need to be checked.

## Probar la aplicación

1. En **Settings**, elige el idioma de la interfaz, el país de origen y el destino. Para seguir el ejemplo del proyecto, elige México, Italia y Milán.
2. En **Explore**, busca `chilaquiles rojos` o elige una cocina para descubrir un plato. Pulsa **Save and adapt** en una receta con ingredientes y pasos escritos. También puedes importar un enlace o escribir tu propia receta en **My cookbook**.
3. Abre la receta, revisa los ingredientes locales y ajusta las porciones. Puedes volver a consultar las adaptaciones guardadas desde el mismo navegador.
4. Añade los ingredientes a **Shopping list** y marca los que ya tienes. Si cambias las porciones después, vuelve a añadir la receta para actualizar las cantidades.
5. Elige las tiendas, inicia la búsqueda y revisa **Lists by store**. Abre **Shop** para marcar las compras en el teléfono.

El recetario y la lista se vinculan a la sesión del navegador. Una instalación nueva empieza vacía. Borrar las cookies puede impedir el acceso a la colección guardada.

## Ejecutar la aplicación

Usa Python 3.12. Desde la raíz del proyecto en PowerShell, crea el entorno e instala las dependencias.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m flask --app app run
```

En macOS y Linux, usa `python3.12` para crear el entorno y `.venv/bin/python` en los dos últimos comandos. Abre <http://127.0.0.1:5000>. El servidor y las pruebas funcionan sin claves. Para probar el recorrido completo, configura los servicios siguientes y reinicia Flask.

### Búsqueda web y modelo local

- **Tavily** busca recetas, ingredientes y productos. Crea un archivo `.env` en la raíz siguiendo [la plantilla](.env.example). Sustituye el valor de `TAVILY_API_KEY` por tu clave. Si ya tienes un archivo, edítalo sin sobrescribir las demás variables. La aplicación comparte la caché y el límite diario `SAZON_SEARCH_DAILY_LIMIT` entre búsquedas. Una lista puede requerir varias consultas. Consulta la [guía de Tavily](docs/comercios.md).
- **Ollama** ejecuta el modelo local. Con el servicio en marcha, ejecuta `ollama pull gemma3:4b`. Si el servicio está detenido, abre otra terminal y ejecuta `ollama serve`. La aplicación usa por defecto `http://127.0.0.1:11434`. Consulta la [guía de instalación y pruebas](docs/ia-local.md).
- **Precios locales de Esselunga**. Para consultar estas ofertas, la aplicación intenta abrir Chrome, Edge o Chromium con Playwright. Si no tienes un navegador compatible, ejecuta `.\.venv\Scripts\python -m playwright install chromium`.

Mantén la clave en tu entorno local. El repositorio excluye `.env`, las bases de datos de `.runtime/` y las carpetas de trabajo `tmp/` y `output/`.

## Adaptación con IA local

En **Explore → Ingredients**, escribe el ingrediente y pulsa **Find ingredients**. La app consulta fuentes web y Ollama propone nombres locales o sustitutos. **Advanced search** permite añadir el uso, la presentación y las restricciones. Puedes cambiar de país y ciudad desde el selector de ubicación. Las propuestas distinguen el nombre del original de una sustitución por uso y se muestran pendientes de verificación culinaria.

Con México como origen e Italia como destino, busca `queso Oaxaca` y elige **Quesadillas** o **Salad**. Para quesadillas, el catálogo propone mozzarella y scamorza bianca. Para una ensalada fría, propone primo sale di latte vaccino. También puedes escribir `quesillo para quesadillas` u `Oaxaca cheese for a salad`.

En la prueba inicial, el modelo solo tradujo el nombre del queso. Ahora estas sugerencias proceden del catálogo culinario local, incluyen referencias y siguen pendientes de revisión culinaria. Si indicas restricciones, una presentación específica u otro uso, la aplicación recurre a la búsqueda web y a Ollama.

## Evaluación de la lista de compra

El 16 de diciembre de 2026 se evaluaron seis recetas mexicanas ya adaptadas para Milán. Para cada receta se empezó con una lista vacía y se ejecutó el planificador sin sustituciones manuales. La búsqueda combinó consultas reales a Tavily, caché y fichas de productos guardadas. Se contó una coincidencia cuando el planificador asignó una ficha de producto a una entrada de la lista.

| Receta | Entradas con ficha | Total |
| --- | ---: | ---: |
| Chilaquiles rojos | 13 | 16 |
| Enchiladas suizas | 4 | 13 |
| Mole poblano | 22 | 25 |
| Tostadas de tinga de pollo | 9 | 9 |
| Sopa azteca | 9 | 11 |
| Guacamole con jitomate | 7 | 7 |
| **Total** | **64** | **81** |

La cobertura global fue del **79,0 %**. Si cada receta recibe el mismo peso, la media es del **80,3 %**. El ejemplo de chilaquiles con 14 de 16 entradas corresponde a otra lista guardada en la que se eligió primo sale para el queso.

La cobertura cuenta incluso una ficha incorrecta. Por ejemplo, el planificador asignó salsa Tabasco al chile jalapeño del guacamole. La prueba empieza después de adaptar la receta y deja pendientes la revisión culinaria, la comprobación de precios y la disponibilidad en cada tienda. Se usaron recetas conocidas durante el desarrollo. Los resultados pueden variar con otras recetas o al cambiar el catálogo de las tiendas.

## Pruebas

Ejecuta la suite desde la raíz del proyecto con el entorno virtual instalado.

```powershell
.\.venv\Scripts\python -X utf8 -m unittest discover -s tests
```

Consulta la [validación de las fases anteriores](docs/validacion-final.md) y el [archivo de evaluación](docs/evaluation-archive.md) para ver las mediciones del catálogo y los modelos locales.

## Editar la interfaz

Las fichas muestran nombres, ajustes y advertencias esenciales. Los motivos, propiedades, alias y fuentes se abren desde **Ver detalles** o **Detalles y fuentes**. La vista inicial ofrece hasta dos alternativas; los usos del mismo producto se agrupan en una tarjeta. Consulta el [registro de la fase de presentación](docs/fase-2-presentacion.md).

- `templates/base.html` define la estructura general y la navegación. Las otras plantillas en `templates/` contienen el HTML de cada página. `templates/components.html` contiene el buscador, las tarjetas y las listas de fuentes que comparten varias páginas.
- `assets/app.css` define la paleta en `@theme` y los estilos compartidos. Puedes usar clases de Tailwind directamente en las plantillas.
- `app.py` define las rutas y prepara los datos que recibe cada plantilla.

El CSS compilado se distribuye en `static/app.css`. Para regenerarlo después de cambiar estilos o clases de Tailwind, instala Node.js en tu entorno de desarrollo y ejecuta:

```sh
npm ci
npm run build:css
```

Durante el desarrollo puedes ejecutar `npm run watch:css` en otra terminal. Incluye el CSS regenerado al guardar los cambios en Git.

## Regenerar los datos de la evaluación histórica

```powershell
python scripts/fetch_data.py
```

Ese comando usa `data/wikidata_snapshot.json` y se puede ejecutar sin conexión. `data/ingredients.csv` contiene los ingredientes y alias seleccionados y `data/annotations.json` contiene las notas con fuentes y las relaciones culinarias. El script comprueba los nombres italianos elegidos contra las etiquetas y alias, elimina alias repetidos dentro de cada idioma de una ficha y detecta conceptos duplicados.

Para descargar revisiones vigentes y regenerar ambos archivos:

```powershell
python scripts/fetch_data.py --refresh
```

Cada ficha basada en Wikidata enlaza al concepto y a la revisión consultada. Wikidata ofrece sus datos estructurados bajo CC0. [Acceso a los datos de Wikidata](https://www.wikidata.org/wiki/Wikidata:Data_access/en)

## Ejemplos del catálogo histórico

Estos casos documentan el buscador de fichas de Wikidata. La búsqueda actual combina fuentes web y Ollama, por lo que puede devolver respuestas distintas.

| Consulta | Qué debe mostrar |
| --- | --- |
| `jitomate` o `pomodoro` | Jitomate → pomodoro, con el enlace al concepto en Wikidata. |
| `jitomtae` | Jitomate como coincidencia aproximada. |
| `cilantro fresco` | Coriandolo, con una nota que distingue las hojas frescas de las semillas. |
| `dolce patata` | Camote → patata dolce mediante búsqueda por palabras con BM25. |
| `cuaresmeno` | Chile jalapeño mediante un alias sin tilde. |
| `leche condensada sin azúcar` | Sin coincidencia para esa presentación. |
| `chile poblano` | Peperone verde como propuesta de sustitución para rellenar, con sus limitaciones y el estado de revisión. |
| `chile poblano para rajas` | Solo la propuesta para rajas, con sus límites de sabor. |
| `amido di mais per addensare` | Alternativas para espesar, con una advertencia de gluten para la harina de trigo. |
| `masa harina` | Qué término buscar en el envase y por qué la polenta no sirve como reemplazo directo en tortillas. |
| `quesillo para quesadillas` | Scamorza y mozzarella con sus diferencias, ajustes y estado de revisión. |
| `tomatillo para salsa verde` | Sin sustituto registrado y una advertencia para no confundirlo con jitomate. |
| `zzzz` | Mensaje de búsqueda sin resultados. |

## Datos de ubicación

Los selectores comparten las 249 entradas de [data/countries.json](data/countries.json), con códigos [ISO 3166-1](https://www.iso.org/iso-3166-country-codes.html) y etiquetas de [Unicode CLDR](https://cldr.unicode.org/). Puedes elegir comercios del catálogo italiano o introducir dominios de otros países.

## Publicar la aplicación Flask

Usa un alojamiento que pueda ejecutar una aplicación web Python. Instala `requirements.txt` y configura este comando de arranque desde la raíz del repositorio:

```sh
waitress-serve --host=0.0.0.0 --port=8080 app:app
```

Si el proveedor asigna un puerto, usa ese valor en lugar de `8080`. El CSS ya está compilado en `static/`. Para conservar las recetas entre reinicios, configura almacenamiento persistente para `.runtime/` y un valor estable y secreto de `SAZON_SESSION_SECRET`. Configura también Tavily y Ollama en el entorno donde se ejecuta Flask para habilitar las búsquedas y adaptaciones. Consulta la [guía de despliegue de Flask](https://flask.palletsprojects.com/en/stable/deploying/).
