# IA local: instalación y configuración

En **Search** (`/busqueda`), **Find ingredients** consulta fuentes web y usa Ollama para interpretar nombres locales y sugerir sustituciones. El país de compra y los idiomas se toman de **Settings**.

## Ejecutar

Desde la raíz del proyecto, con Python 3.12:

```powershell
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Instala [Ollama para Windows](https://docs.ollama.com/windows) o utiliza su distribución portátil oficial. Inicia el servicio local en otra terminal si todavía no está activo:

```powershell
$env:OLLAMA_NO_CLOUD = "1"
ollama serve
```

Descarga el modelo una sola vez y arranca Flask:

```powershell
ollama pull gemma3:4b
.\.venv\Scripts\python -m flask --app app run
```

Abre <http://127.0.0.1:5000/busqueda?advanced=1>. La primera consulta carga el modelo; las siguientes pueden ser más rápidas. La descarga del modelo necesita conexión; la inferencia posterior se ejecuta localmente. Las fotografías externas del resto de la aplicación conservan sus URL habituales.

### Distribución portátil en este checkout

La fase 1 dejó Qwen en `.runtime/models`. Gemma se descargó usando el servicio Ollama ya activo y está en el almacén habitual de usuario (`.ollama/models`). Puedes usar ese servicio directamente. Si prefieres el almacén portátil, detén primero el servicio habitual para liberar el puerto y descarga Gemma con el nuevo servicio como se indica abajo. Son almacenes distintos; no hace falta mantener ambos para ejecutar la aplicación.

Si la preparación de esta fase dejó Ollama en `.runtime/ollama/`, no hace falta instalarlo globalmente. En una primera terminal:

```powershell
$env:OLLAMA_MODELS = Join-Path $PWD ".runtime/models"
$env:OLLAMA_NO_CLOUD = "1"
& .\.runtime\ollama\ollama.exe serve
```

En otra terminal, descarga el modelo si aún no existe:

```powershell
& .\.runtime\ollama\ollama.exe pull gemma3:4b
```

Arranca Flask como se indica arriba. `.runtime/` contiene binarios, modelos y resultados locales de prueba; está excluido de Git. No forma parte de la aplicación distribuida. Ollama puede crear sus claves y registros de usuario en sus directorios habituales; el modelo portátil se guarda en la ruta definida por `OLLAMA_MODELS`.

## Configuración

`.env.example` documenta las variables. La aplicación carga **`.env`** de la raíz mediante `python-dotenv`, sin sobrescribir variables de la terminal. El archivo `.env.example` no se carga; copia solo las variables necesarias y conserva cualquier `.env` existente. También puedes configurar el entorno del alojamiento.

| Variable | Valor inicial | Función |
| --- | --- | --- |
| `SAZON_OLLAMA_URL` | `http://127.0.0.1:11434` | Servicio Ollama; solo HTTP de loopback, sin rutas ni credenciales. |
| `SAZON_OLLAMA_MODEL` | `gemma3:4b` | Modelo instalado; se rechazan identificadores que contengan `cloud`. |
| `SAZON_OLLAMA_TIMEOUT` | `120` | Espera de transporte, entre 1 y 180 segundos. |
| `SAZON_OLLAMA_CONTEXT` | `4096` | Límite de contexto, entre 2048 y 32768 tokens. |
| `SAZON_OLLAMA_OUTPUT_TOKENS` | `1200` | Límite de salida, entre 256 y 4096 tokens. |

La configuración actual usa `gemma3:4b`. El modelo inicial `qwen2.5:3b` falló en traducciones nuevas durante la integración de recetas. Las pruebas de desarrollo de Gemma con texto breve corrigieron pepino, eneldo, yogur natural y hojas de curry; no acreditan cobertura universal. La [ficha oficial](https://ollama.com/library/gemma3:4b) publica unos 3,4 GB de descarga; Ollama informó unos 2,89 GB residentes para texto con contexto de 4096, por CPU en esta máquina. La evaluación y los límites se documentan por separado.

Las variantes Qwen3 probadas en la fase 1 introdujeron problemas de configuración de razonamiento, latencia o salidas incorrectas al forzar su desactivación. No se adopta una plantilla personalizada. El cliente consulta `/api/show`, respeta los modos anunciados y lee únicamente el contenido final. Puedes cambiar el modelo con `SAZON_OLLAMA_MODEL`, repitiendo las pruebas de calidad y latencia. Si tu `.env` o terminal fijaba `qwen2.5:3b`, actualiza esa variable para usar la nueva configuración.

Para ampliar el tiempo de espera en equipos con CPU lenta:

```powershell
$env:SAZON_OLLAMA_TIMEOUT = "180"
.\.venv\Scripts\python -m flask --app app run
```

El endpoint se configura en el servidor, nunca desde el formulario. No se usan proxies del sistema ni redirecciones para inferencia, y no hay fallback a una API remota. Mantén `OLLAMA_NO_CLOUD=1` en el servicio y usa modelos descargados localmente. La aplicación web y Ollama deben ejecutarse en el mismo equipo; el navegador puede estar en otro, pero «este equipo» se refiere al servidor de la aplicación.

## Consultas y contrato

- Consulta libre hasta 500 caracteres.
- En **Settings**, los valores iniciales son México como origen, Italia como destino e inglés para la interfaz.
- En **Advanced search** puedes añadir el uso, la presentación y las restricciones. El servicio web recibe el ingrediente, el país de compra, el plato y la presentación. El campo separado de restricciones se procesa en Ollama.

`local_name` siempre describe el ingrediente original. Los productos distintos van en `alternatives`, con uso, motivo, ajuste y limitación. El resultado distingue identidad, descripción, sustitución y abstención. La validación rechaza URLs generadas, referencias desconocidas, alternativas duplicadas y sustituciones sin uso declarado.

La aplicación pasa extractos web a Ollama con IDs de referencia. Se muestran enlaces cuando el modelo cita esos IDs. Cada propuesta sigue pendiente de revisión culinaria. Si faltan fuentes o Tavily falla, la app puede mostrar una sugerencia de Ollama sin referencias. Los enlaces de productos y precios se consultan desde el carrito.

## Caché y fallos

Los extractos de ingredientes se guardan por 24 horas según el ingrediente, el uso, la presentación y el país e idioma de compra. Las respuestas de Ollama se guardan en memoria durante una hora para un máximo de 128 consultas por proceso. Su clave incluye el contexto completo, el modelo y las referencias consultadas.

**Find ingredients** inicia la inferencia. **Find recipes** consulta las recetas guardadas y el buscador web. Si falta Ollama o el modelo devuelve un resultado inválido, el formulario conserva la consulta y sus opciones.

## Comprobar

Pruebas automáticas sin descargar un modelo:

```powershell
.\.venv\Scripts\python -m unittest discover -s tests
```

Prueba real del servidor y modelo instalados:

```powershell
.\.venv\Scripts\python scripts/check_local_ai.py --output .runtime/local-ai-smoke.json
.\.venv\Scripts\python scripts/check_local_ai.py --query "hojas de curry" --destination Alemania --target-language de --output .runtime/local-ai-germany.json
```

El script devuelve código 1 si falla alguna consulta y guarda las respuestas, el modelo, la versión de prompt y el tiempo de servicio. El tiempo incluye carga cuando corresponda; no es una medición p95. No usa la caché de Flask ni acredita aceptación culinaria. Revisar manualmente las respuestas guardadas antes de mostrarlas como ejemplos correctos.

Para depurar una salida rechazada, añade `--diagnostics --output .runtime/diagnostico.json`. Ese archivo local incluirá la respuesta rechazada y el motivo técnico; no se muestran en la interfaz ni se incorporan al catálogo.

## Alcance y siguientes fases

La fase de IA local introduce contratos neutrales, transporte Ollama, contexto documental sencillo, validación, caché y una pantalla funcional. No incluye fine-tuning, embeddings ni base vectorial. La [fase de presentación](fase-2-presentacion.md) compacta las fichas heredadas. Ya hay [recetas propias y listas adaptadas](recetas-libres.md) e [integración de comercios preparada para la clave](comercios.md). La [validación final](validacion-final.md) separa mediciones técnicas de la aceptación culinaria humana pendiente.

El [registro de validación de la fase 1](fase-1-validacion.md) contiene las pruebas reales y los errores de conocimiento observados. La validez de JSON no garantiza una traducción correcta. Los destinos adicionales son experimentales.

Referencias: [API de chat de Ollama](https://docs.ollama.com/api/chat), [salidas estructuradas](https://docs.ollama.com/capabilities/structured-outputs), [distribución Windows](https://docs.ollama.com/windows), [Qwen2.5 3B y sus capacidades de instrucciones y JSON](https://ollama.com/library/qwen2.5:3b).
