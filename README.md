# Sazón Abroad

Buscador de ingredientes y recetas de cualquier cocina. La app ayuda a encontrar ingredientes en Italia, adaptar las cantidades y buscar los productos en tiendas.

## Ejecutar la aplicación

Requiere Python 3.12. En PowerShell, desde la carpeta del proyecto:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m flask --app app run --debug
```

En macOS y Linux, usa `.venv/bin/python` en los dos últimos comandos. Abre <http://127.0.0.1:5000>. La app lee `data/catalog.json`, con 78 ingredientes del catálogo mexicano y 15 referencias italianas. En **Catálogo** puedes filtrar por categoría y estado, abrir la ficha o consultar la fuente.

## Adaptación con IA local

En **Search**, abre **Advanced search** para adaptar ingredientes con Ollama. Puedes hacer preguntas libres y añadir el uso, la presentación y las restricciones del ingrediente. El trayecto y los idiomas se configuran en **Settings**. Las propuestas distinguen el nombre del original de una sustitución por uso y se muestran pendientes de verificación culinaria.

Consulta la [guía de instalación, configuración y pruebas](docs/ia-local.md) y el [plan por fases](docs/plan-adaptacion-ia-local.md). El buscador documental y la evaluación histórica siguen disponibles.

## Recetas propias y tiendas

En **Recipes** puedes abrir las recetas web que guardaste en este navegador. Revisa cantidades, consulta nombres locales y sustituciones con IA, y prepara una lista que agrupa cantidades compatibles. Consulta [cómo adaptar una receta guardada](docs/recetas-libres.md).

Abre **Settings** al final de la navegación para elegir el idioma de la interfaz, el país de origen, el país de compra y la ciudad. La interfaz empieza en inglés y también está disponible en español e italiano. La búsqueda web acepta consultas en su idioma original. Los títulos y los nombres de los ingredientes se conservan. Ollama traduce los pasos al idioma de la interfaz y el editor permite consultar los originales. En el carrito puedes elegir comercios del catálogo italiano o introducir dominios de comercios de otros países.

La búsqueda web de comercios está preparada para **Tavily**, con caché y límites de uso. Para activarla solo hace falta añadir `TAVILY_API_KEY` a `.env` y reiniciar. La [guía de activación gratuita y opción para estudiantes](docs/comercios.md) explica cómo obtenerla. Los resultados son enlaces candidatos, con stock y envío por comprobar; todavía no hay una consulta real validada con una clave de este proyecto.

La [validación de la entrega](docs/validacion-final.md) separa las pruebas de software, la evaluación local y la revisión culinaria humana pendiente. No se afirma calidad universal ni disponibilidad comercial a partir de una salida generada.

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

## Regenerar el catálogo

```powershell
python scripts/fetch_data.py
```

Ese comando usa `data/wikidata_snapshot.json` y se puede ejecutar sin conexión. `data/ingredients.csv` contiene los ingredientes y alias seleccionados y `data/annotations.json` contiene las notas con fuentes y las relaciones culinarias. El script comprueba los nombres italianos elegidos contra las etiquetas y alias, elimina alias repetidos dentro de cada idioma de una ficha y detecta conceptos duplicados.

Para descargar revisiones vigentes y regenerar ambos archivos:

```powershell
python scripts/fetch_data.py --refresh
```

Cada ficha basada en Wikidata enlaza al concepto y a la revisión consultada. Wikidata ofrece sus datos estructurados bajo CC0. [Acceso a los datos de Wikidata](https://www.wikidata.org/wiki/Wikidata:Data_access/en)

## Demo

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

## Buscar y guardar recetas

El buscador de **Inicio** consulta tus recetas guardadas y el catálogo de ingredientes. Si no encuentra una receta guardada que coincida, busca recetas en internet automáticamente. Los resultados incluyen la foto de su fuente cuando está disponible. Quien ya tiene una coincidencia guardada puede pulsar **Buscar más en internet**. Tavily usa la misma `TAVILY_API_KEY`, caché de 24 horas y límite diario que la búsqueda de comercios. Consulta la [guía de configuración de Tavily](docs/comercios.md).

En un resultado web, pulsa **Guardar y adaptar** para importar el nombre del plato, los ingredientes, las cantidades y los pasos publicados que se puedan leer. El editor enlaza la fuente de la preparación. La IA local busca en segundo plano un equivalente o un sustituto para los ingredientes pendientes. Puedes revisar las propuestas, ajustar cantidades y añadir los productos al carrito para buscar tiendas. Si el sitio no publica los ingredientes en un formato compatible, puedes pegarlos en el editor. Las tarjetas de **Recetas** y de la barra **Recetas guardadas** de Inicio abren la copia editable.

## Fotos de los ingredientes

Las tarjetas cargan miniaturas desde Wikimedia Commons. El repositorio solo guarda las URL y los créditos en `data/photos.json`. Para incorporar las fotos de ingredientes nuevos o actualizar las referencias, ejecuta este comando después de regenerar el catálogo:

```powershell
python scripts/fetch_photos.py
```

El script consulta la propiedad P18 de Wikidata y guarda las miniaturas con una licencia compatible. Se pueden elegir archivos de Commons específicos cuando la foto de Wikidata muestra otra variedad o presentación, como un morrón rojo en la ficha donde se sugiere el verde. Las fichas sin foto conservan sus etiquetas, descripciones y fuentes culinarias.

## Evaluación

La sección **Evaluación** compara el catálogo base con el ampliado sobre 36 consultas finales. En **Desarrollo** están las 40 consultas de regresión. Puedes filtrar por dificultad e inspeccionar los resultados por consulta.

```powershell
.\.venv\Scripts\python evaluation.py --final
```

Las comprobaciones de regresión se ejecutan con `python -m unittest discover -s tests` en el entorno del proyecto.

Consulta las definiciones de las métricas, los límites del conjunto de desarrollo y cómo registrar la revisión culinaria en la [metodología](docs/methodology.md). El [plan del catálogo semántico](docs/semantic-catalog.md) explica cómo ampliar y revisar las fichas.

## Publicar la aplicación Flask

Usa un alojamiento que pueda ejecutar una aplicación web Python. Instala `requirements.txt` y configura este comando de arranque desde la raíz del repositorio:

```sh
waitress-serve --host=0.0.0.0 --port=8080 app:app
```

Si el proveedor asigna un puerto, usa ese valor en lugar de `8080`. El servidor entrega el CSS compilado desde `static/`, así que el alojamiento solo requiere Python. [Guía de despliegue de Flask](https://flask.palletsprojects.com/en/stable/deploying/)
