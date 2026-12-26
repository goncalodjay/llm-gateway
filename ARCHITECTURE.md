# Arquitectura

## Qué hace
Un gateway HTTP local entre los agentes de código y los proveedores de modelos. Flujo de una llamada:

1. El agente llama a `http://127.0.0.1:8377/<agente>/<ruta>`.
2. `proxy` la reenvía al proveedor y devuelve cada fragmento de la respuesta en cuanto llega, mientras guarda una copia en memoria. Codex usa una conexión WebSocket con muchas respuestas: cada una es una llamada.
3. Al terminar, la copia pasa a la cola de `recording`. Un hilo propio la interpreta, oculta los secretos, extrae modelo, tokens, tiempos y herramientas pedidas, calcula su coste, la escribe en SQLite y la asigna a su sesión y su consulta.

La API de lectura (`/api/v1`) sirve esos datos a la TUI (`tui/`, en TypeScript con OpenTUI sobre Bun), que `llm-gateway tui` abre. `llm-gateway show` lee esa base directamente, en solo lectura y aunque el gateway esté parado.

## Carpetas
- `src/llm_gateway/cli.py`: comandos. Sin reglas propias.
- `src/llm_gateway/server.py`: une proxy y registro, y gestiona arranque y parada.
- `src/llm_gateway/show.py`: busca una sesión, consulta o llamada por su hash.
- `src/llm_gateway/views.py`: forma en que se entregan una sesión, una consulta y una llamada, común a `show` y a la API.
- `src/llm_gateway/api/`: API local de lectura. `app.py` tiene las rutas, el token y los errores; `reports.py`, el contenido de cada respuesta; `events.py`, los avisos en vivo.
- `src/llm_gateway/local_days.py`: límites de cada día en la zona horaria del sistema.
- `src/llm_gateway/commands.py`: comandos `connect`, `disconnect`, `status` y `service`: textos, confirmación y códigos de salida.
- `src/llm_gateway/agents/`: conexión reversible de cada agente. `adapter.py` define lo que necesita cada agente, `adapters.py` los reúne, `claude_code.py`, `codex.py`, `opencode.py`, `hermes.py` y `pi.py` saben dónde está su configuración y cómo cambiarla (`json_settings.py` es común a los que usan JSON y `json_text.py` lo edita), `connection.py` conecta y desconecta y `registry.py` guarda las conexiones y el destino de cada agente.
- `src/llm_gateway/service/`: unidad de systemd y comprobación de que el gateway responde.
- `src/llm_gateway/tui.py`: abre la TUI con Bun y le pasa la dirección, el archivo del token y el de configuración.
- `tui/src/`: proyecto Bun aparte. `main.tsx` abre y cierra el terminal; `app.tsx` tiene el periodo, la pila de pantallas abiertas y las teclas comunes; `views.ts`, el estado de cada pantalla y qué pide a la API; `screens/`, cada pantalla; `api/`, el cliente HTTP, los tipos de las respuestas y la comprobación del puerto; `use-live.ts`, `use-part.ts` y `refresher.ts`, cuándo se cargan los datos; `content.ts` convierte el contenido de una llamada en texto y `responses-items.ts` adapta antes los elementos de OpenAI Responses; `session-rows.ts`, `token-costs.ts`, `format.ts`, `text.ts`, `chart.ts` y `list-position.ts`, lógica pura de presentación.
- `tui/tests/`: dibuja la TUI en memoria contra el gateway real. `tests/support/seed.py` llena su base.
- `src/llm_gateway/files.py`: sustitución atómica de archivos.
- `src/llm_gateway/config.py`: rutas de archivos y `config.toml`.
- `src/llm_gateway/context.py`: reconstruye el contexto de una llamada que solo envió lo nuevo, a partir de las anteriores.
- `src/llm_gateway/proxy/`: servidor y cliente HTTP, y las cabeceras que se reenvían. `routes.py` compone la dirección del proveedor, `websocket.py` une las dos conexiones WebSocket y `response_calls.py` separa sus mensajes en llamadas.
- `src/llm_gateway/recording/`: cola y hilo escritor, interpretación de cada llamada, ocultación de secretos y división del contenido. `cleanup.py` decide cuándo y qué contenido caduca.
- `src/llm_gateway/formats/`: lectura de los protocolos (SSE, Anthropic Messages, OpenAI Responses, Chat Completions, compresión). `protocols.py` elige el de cada ruta; `anthropic.py`, `responses.py`, `chat.py` y `unknown.py` (el resto) ofrecen las mismas funciones. `breakdown.py` y `conversation.py` definen el resultado común a todos los protocolos.
- `src/llm_gateway/pricing/`: tarifas (`rates.toml` es la copia inicial), coste de cada llamada y gasto real del mes.
- `src/llm_gateway/reprice.py`: pone precio a las llamadas que no tenían tarifa.
- `src/llm_gateway/sessions/`: reglas para agrupar llamadas en sesiones y consultas, y sus totales. `context.py` elige las reglas de cada agente (`RULES`) y `claude_code.py`, `codex.py` y `opencode_go.py` (OpenCode, Hermes y Pi) contienen las de cada uno.
- `src/llm_gateway/storage/`: esquema, migraciones y acceso a SQLite. `sessions.py` aplica las reglas de agrupación sobre la base, `search.py` mantiene y consulta el índice de texto, `expiry.py` borra el contenido caducado y `reading.py` hace las consultas de la API.
- `tests/`: refleja `src/llm_gateway/`. `tests/support/` tiene el proveedor local y el arranque del gateway real.

## Dependencias
- `cli` -> `server` -> `proxy`, `recording` y `api`. `cli` -> `show` y `reprice` -> `storage`, `sessions`, `formats` y `pricing`.
- `api` y `show` -> `views` -> `storage`, `sessions`, `formats` y `pricing`. `api` no escribe en la base; de `recording` solo usa los nombres de los avisos.
- `cli` -> `commands` -> `agents`, `service` y `storage`. `agents` -> `config` y `files`; `service` -> `files`. Desconectar no usa la base: debe funcionar aunque esté dañada.
- `cli` -> `tui.py` -> `config`. `tui/` solo conoce la API HTTP: no lee la base ni busca por su cuenta los archivos del gateway.
- `proxy` -> `api/errors.py` (forma de los errores bajo `/api/v1`), `agents/registry.py` (a qué dirección reenvía), `recording` (le entrega las llamadas) y `formats` (qué rutas son de inferencia, qué compresiones se saben leer y qué evento cierra una respuesta).
- `recording` y `views` -> `context.py` -> `storage` y `formats`.
- `recording` -> `formats`, `sessions` y `storage`. `storage` -> `sessions` -> `formats`. `storage` usa los tipos de `recording` (`call`, `content`) y de `formats` (`breakdown`).
- `recording`, `storage` y `config` -> `pricing` -> `formats`.
- `formats`, `sessions`, `pricing` (salvo `rates_file.py`, que lee el archivo), `recording/secrets.py` y `recording/content.py` son lógica pura: no importan aiohttp ni sqlite3.
- Sistemas externos: los proveedores (`https://api.anthropic.com`, `https://api.openai.com`, `https://chatgpt.com` y `https://opencode.ai`, desde `proxy/`) y el archivo SQLite (desde `storage/database.py`).

## Convenciones
- Un fallo de registro nunca llega al agente: se anota en `recording_gaps` con su motivo (`storage_error`, `interpretation_error`, `queue_full`, `grouping_error`).
- Lo desconocido es `NULL`, nunca 0.
- Las categorías de tokens no se solapan, salvo `thinking_tokens`, que ya está dentro de `output_tokens` y no se suma.
- El coste equivalente de API (`cost_picousd`) y el gasto real (`pricing/spend.py`) nunca se suman. Un coste desconocido es `NULL` con su motivo en `cost_missing`; 0 solo significa gratis.
- Los decimales de los TOML del usuario se leen con `exact_decimal`: `Decimal` a secas lanza un error que `tomllib` no convierte en `ValueError`.
- Una categoría de caché que el proveedor no informa no impide calcular el coste; la entrada o la salida, sí.
- `interpreted = 0` significa que no se reconoció el formato de la petición o de la respuesta.
- `UnredactedExchange` contiene los datos originales, con secretos, y solo vive en memoria. `Call` y `StoredBody` ya no los tienen y son lo único que recibe `storage`.
- El log no incluye mensajes de excepciones no controladas, porque pueden citar cabeceras o contenido.
- `show` escapa los caracteres de control: el contenido guardado no es de confianza y podría manipular la terminal.
- Fechas en milisegundos UTC; `show` y la API las entregan en ISO 8601. Los días y meses de los informes son los de la zona horaria del sistema. Mensajes para el usuario en español; código en inglés.
- Archivos con permisos 0600 y directorios 0700.
- El esquema solo cambia añadiendo una migración al final de `MIGRATIONS`.
- `uv run pytest` arranca el gateway como proceso real contra un proveedor local, con archivos temporales. `uv run pytest -m property` ejecuta aparte las propiedades críticas con entradas generadas.
- En `tui/`, `bun test` y `bunx tsc --noEmit`. `@opentui/core` y `@opentui/react` van fijados en la misma versión exacta: cambian a menudo de forma incompatible.
- La TUI neutraliza los caracteres de control de todo texto al recibirlo (`api/client.ts`), no al dibujarlo. Solo el contenido de las llamadas conserva sus saltos de línea. Cada línea se compone con `text.ts`, que mide el ancho real de los caracteres.
- Las expresiones de `recording/secrets.py` y `sessions/` retienen el GIL: deben tardar un tiempo lineal con cualquier texto, o frenan también el reenvío.

## Decisiones
- **A1. aiohttp como servidor y cliente.** Cubre HTTP, streaming y WebSocket con una sola biblioteca, y permite reenviar los bytes sin interpretarlos.
- **A2. Registro en un hilo con cola limitada a 256 MiB.** SQLite, la compresión y las expresiones regulares no bloquean la transmisión. Si la cola se llena, se pierde el contenido de la llamada, no la llamada.
- **A3. Se guarda el mensaje recompuesto, no los eventos.** Un secreto partido entre dos eventos solo se detecta con el texto unido.
- **A4. Contenido en bloques por hash.** Cada llamada repite todo el historial; guardar por separado cada mensaje, herramienta y bloque de sistema evita copias. El hash se calcula después de ocultar los secretos.
- **A5. `accept-encoding` se limita a gzip, deflate y zstd.** Son las que la biblioteca estándar sabe leer para la copia; el agente recibe los bytes originales.
- **A6. Solo se atienden peticiones con `Host` local y que no vengan de una web.** El `Host` evita el DNS rebinding; rechazar `Origin` y `Sec-Fetch-Site` evita que una página abierta en el navegador llame directamente a 127.0.0.1. Una futura web necesitará una excepción explícita.
- **A7. No se reintenta ni se siguen redirecciones.** Los agentes ya lo hacen; duplicarlo multiplicaría las llamadas. aiohttp repite por su cuenta los GET y solo se puede impedir con el atributo privado `_retry_connection`; una prueba avisa si deja de funcionar.
- **A8. `Expect` no se reenvía.** El gateway ya tiene el cuerpo completo; esperar el permiso del proveedor podría dejar la llamada bloqueada.
- **A9. La parada reparte los 10 s en dos.** aiohttp espera su `shutdown_timeout` dos veces, antes y después de avisar a la llamada.
- **A10. El desglose parte del contenido guardado, sin secretos.** Así las llamadas nuevas y las de versiones anteriores usan el mismo código. Los tiempos y si el recuento de salida es definitivo solo se conocen al recibir la llamada.
- **A11. Las partes no se guardan, se derivan al leer.** Guardarlas duplicaría el contenido.
- **A12. Las llamadas de versiones anteriores se desglosan en el hilo de registro cuando no hay nada nuevo que guardar.** `calls.breakdown_pending` marca las que faltan, de modo que una interrupción continúa donde quedó: 1 si nunca se desglosaron y 2 si solo hay que completarlas. En las segundas, una salida desconocida sigue siéndolo; en las primeras se da por definitiva si el mensaje tiene `stop_reason`.
- **A13. El primer token se busca después, con la hora de llegada de cada fragmento.** Interpretar los eventos mientras se reenvían retrasaría al agente.
- **A14. Los recuentos de salida de un stream solo se toman de `message_delta`.** Los de `message_start` son provisionales y se descartan en cuanto llega el uso final, para que un 0 provisional no parezca un dato definitivo.
- **A15. El dinero se guarda en picodólares enteros.** Las sumas son exactas. La tarifa se convierte a picodólares por token una sola vez, ya con el modo rápido y el recargo de EE. UU. aplicados, y se guarda con la llamada; el coste es exactamente la suma de sus categorías por esa tarifa.
- **A16. Un coste calculado no se vuelve a escribir.** Cambiar las tarifas solo afecta a llamadas nuevas, y `reprice` solo toca las que tienen `cost_missing = 'no_rate'`.
- **A17. Las tarifas se leen del archivo del usuario en el hilo de registro.** Si no son válidas, el gateway sigue con las últimas buenas o con las del paquete y lo anota en el log. Una suscripción mal escrita en `config.toml` sí impide arrancar, como el resto de esa configuración.
- **A18. Las llamadas se agrupan al terminar, con las reglas en `sessions` y la base en `storage/sessions.py`.** `calls.grouping_pending` marca las que faltan. Mientras queden llamadas anteriores sin agrupar, las nuevas esperan: agruparlas fuera de orden duplicaría sesiones inferidas. Al agruparlas se avisa otra vez con `call.finished`, para que una pantalla abierta las muestre.
- **A19. Una consulta se identifica por el texto y la posición del último mensaje escrito por el usuario.** No cuentan los resultados de herramientas ni el texto que añade el agente (`<system-reminder>`, avisos automáticos, resúmenes). Si el historial se compacta a mitad, la posición cambia; se reconoce porque la llamada anterior terminó pidiendo herramientas y el historial nuevo no la continúa.
- **A20. Un subagente se queda en la consulta donde apareció**, aunque el usuario escriba otra cosa mientras trabaja. Si terminó su primera llamada antes que la que abre la consulta, pasa a ella al abrirse.
- **A21. Una sesión sin identificador se reconoce por el hash de su historial.** Cada llamada calcula el hash de todos los prefijos de sus mensajes y busca el más largo ya guardado, en sesiones con actividad en las últimas 24 h. Se ignora `cache_control`, que cambia entre llamadas.
- **A22. Las sumas de sesiones y consultas se calculan al leer.** Guardarlas obligaría a corregirlas al agrupar o poner precio después.
- **A23. Las llamadas que Claude Code hace por su cuenta son secundarias.** Las sugerencias, los resúmenes y las preguntas de `/btw` llevan las herramientas y el historial del hilo principal, así que se reconocen por su texto (`claude_code.py`). La búsqueda web solo lleva herramientas que ejecuta el proveedor, y esas no cuentan como herramientas del agente.
- **A24. Tras interrumpir una herramienta, lo que escribe el usuario cuenta como mensaje suyo**, aunque Claude Code lo envíe en el mismo mensaje que el `tool_result`. Se toma solo el texto posterior a la marca de interrupción.
- **A25. La configuración del agente se edita cambiando solo su fragmento del texto.** Volver a escribir el JSON alteraría números, escapes y formato; así, desconectar devuelve el archivo byte a byte.
- **A26. Se anota la conexión antes de escribir la configuración.** Tras una interrupción, repetir `connect` o `disconnect` llega al estado correcto. Las conexiones se identifican por el archivo real, para que dos perfiles enlazados al mismo no se pisen.
- **A27. El destino de un agente conectado se lee de `connections.json` en cuanto cambia, y se conserva al desconectar.** Las sesiones abiertas siguen usando el gateway hasta que se reinician; borrar el destino enviaría sus credenciales a otro proveedor. Por lo mismo, si al arrancar no se puede leer el archivo, responde 502 en lugar de usar el destino de `config.toml`; si se daña después, sigue con el último leído.
- **A28. Un perfil que apunta al gateway cuenta como conectado aunque no esté anotado.** `status`, `disconnect --all` y `service uninstall` lo tratan igual; al desconectarlo solo se quita la dirección, porque no se conoce la anterior.
- **A29. El servicio guarda las variables `XDG_*` con las que se instaló.** systemd no hereda las de la terminal, y sin ellas usaría otra base y otras conexiones que los comandos.
- **A30. La API lee en hilos propios, con una conexión de solo lectura por petición.** Una consulta lenta no retrasa a los agentes, y todas las lecturas de una respuesta ven el mismo estado de la base.
- **A31. La API exige un token guardado con permisos 0600.** Cualquier usuario de la máquina puede llegar al puerto. El token se comprueba antes de buscar la ruta, así que sin él ni siquiera se sabe si existe.
- **A32. El índice de texto no guarda el texto.** Guarda solo las palabras (FTS5 sin contenido); el fragmento se obtiene del bloque original. Cada texto se indexa una vez, aunque esté en varios bloques (`search_sources`): el mismo mensaje cambia de bloque al mover `cache_control` o al reenviarse una respuesta. `search_places` anota la primera llamada de cada conversación que lo contiene; sin esto, un mensaje aparecería en todas las posteriores.
- **A33. Una llamada se indexa después de guardarse y agruparse.** `calls.search_pending` marca las que faltan; un fallo del índice no afecta al registro y lo anterior se indexa cuando no hay nada nuevo.
- **A34. Las sesiones se listan por su inicio, no por su última actividad.** El inicio no cambia, y así las páginas no repiten ni saltan sesiones mientras entran nuevas.
- **A35. Los totales por periodo salen del índice `calls_usage`, impuesto con `INDEXED BY`.** Contiene todas las columnas que se suman; sin imponerlo, SQLite elegía otro índice y tardaba 8 s con 100.000 llamadas.
- **A36. La latencia mediana solo cuenta las llamadas correctas.** Los errores y las cancelaciones terminan antes o después de lo habitual.
- **A37. La conexión de `/events` usa un búfer de envío pequeño.** Con el normal, el sistema retiene megabytes de avisos y un cliente parado no se desconectaría hasta mucho después de acumular 1000.
- **A38. La TUI se abre desde su propia carpeta y sin proxy.** Bun ejecuta lo que indique el `bunfig.toml` de la carpeta actual, que puede ser de cualquier proyecto, y enviaría el token al proxy de `HTTP_PROXY` aunque la dirección sea local.
- **A39. Un aviso de `/events` solo indica que hay que recargar.** La TUI pide de nuevo la pantalla entera, como mucho una vez por segundo y nunca dos a la vez. Así, perder avisos o la conexión no deja cifras erróneas: al volver a conectar, recarga.
- **A40. La selección de una lista sigue al elemento, no a su posición.** El orden cambia con cada llamada; por posición, Enter abriría otro agente. También el primero, seleccionado al abrir, se fija al recibir los datos. Una lista sin desplazar sigue mostrando los elementos nuevos.
- **A41. La TUI comprueba de quién es el puerto antes de enviar el token.** Con el gateway parado, otro usuario de la máquina podría ocuparlo. `api/listener.ts` lo consulta en `/proc/net/tcp`; donde no existe, como en macOS, no se comprueba.
- **A42. Las pantallas abiertas forman una pila y cada una guarda su propio estado.** Esc quita la última, y la anterior reaparece con su selección y su desplazamiento, también al volver de la búsqueda.
- **A43. Las llamadas en curso de una sesión se reconocen por la cabecera de sesión del agente.** No se agrupan hasta terminar (A18), así que se buscan al leer y se muestran al final, sin consulta. En una sesión deducida no se ven hasta que terminan.
- **A44. Una sesión se lee por páginas numeradas por el orden de sus consultas.** Las nuevas se añaden al final, así que las páginas anteriores no cambian. La TUI pide más al acercarse al final, y todas si está siguiéndolo; las ya cargadas se conservan al dejar de seguirlo.
- **A45. El contenido de una llamada se pide al abrir su pestaña y se guarda por llamada y parte.** Una respuesta que llega tarde no puede aparecer en otra pestaña.
- **A46. El coste de cada categoría se calcula en la TUI con la tarifa guardada, en picodólares enteros.** El total es el de la API, y coincide con la suma.
- **A47. Cada `response.create` de un WebSocket es una llamada.** Va desde ese mensaje hasta el que cierra su respuesta. Los eventos se asignan por el identificador de la respuesta y, si no lo traen, por `stream_id` y orden de llegada. Los mensajes se anotan, se reenvían y solo después se interpretan. La conexión solo se registra si el proveedor la rechaza.
- **A48. El gateway conecta con el proveedor antes de aceptar el WebSocket del agente.** Así el agente recibe el rechazo tal cual, con su estado y su cuerpo, y puede pasar a HTTP. aiohttp descarta ese cuerpo; se lee desde un `TraceConfig`.
- **A49. El contexto incremental se reconstruye al leer, no se guarda.** `calls.response_id` y `calls.previous_response_id` enlazan las llamadas. Guardar el contexto entero multiplicaría los datos. También se reconstruye para agrupar.
- **A50. Un stream se reconoce por su texto aunque falte `Content-Type`.** El de ChatGPT no lo envía en el modo HTTP. Un evento de Responses sin `type` se ignora, sin perder el resto de la llamada.
- **A51. En OpenAI Responses el total de entrada incluye la caché.** Se guarda la entrada menos lo leído y lo escrito. Si la resta es negativa, las categorías quedan desconocidas. El detalle por duración se ignora si falta el total escrito, para que las categorías sumen siempre el total informado. La escritura de 30 min ocupa la columna de 5 min y la de 12 h la de 1 h: son la corta y la larga de cada proveedor.
- **A52. `openai_base_url` se escribe como primera línea de `config.toml`.** Ahí siempre es una clave de primer nivel, y quitarla devuelve el archivo idéntico. tomlkit valida y cambia una clave que ya existía.
- **A53. El protocolo lo decide la ruta, no el agente.** OpenCode, Hermes y Pi usan tres según el modelo. Una ruta de inferencia sin protocolo conocido (la de Google) se reenvía y se guarda sin desglosar.
- **A54. OpenCode Go recibe todo en `https://opencode.ai/zen/go/v1`, salvo Gemini.** Es la única base que acepta los tres protocolos; las del catálogo de OpenCode (`/inference/go/...`) solo aceptan el suyo. Gemini solo existe en `/inference/go/google/v1beta`. `/v1` se quita del principio de la ruta si la base ya termina en él, porque cada biblioteca lo añade o no.
- **A55. Chat Completions se guarda como lo envió el proveedor y se convierte al leerlo.** `content_parts` entrega los mensajes en bloques como los de Anthropic, y así la TUI y `show` no necesitan conocer otro formato.
- **A56. Los subagentes de OpenCode cuelgan de su sesión; los de Hermes forman otra.** OpenCode envía `x-opencode-parent-session-id`. Hermes les da otro identificador, sin nada que los enlace.
- **A57. `config.yaml` de Hermes se lee con ruamel.yaml, pero se cambia solo el texto de la dirección.** Volver a escribir el documento cambiaría comillas, sangrías y saltos de línea.
- **A58. Un JSON con comentarios se lee, pero no se modifica.** OpenCode y Pi los admiten. `connect` muestra el fragmento que hay que añadir y `status` reconoce la conexión hecha a mano.
- **A59. El precio rápido por encima de un tramo es el del tramo por la proporción entre el rápido y el normal.** OpenAI multiplica ambos recargos. Sin tarifa rápida o con un precio normal de 0 no hay proporción, y la llamada queda sin precio.
- **A60. La limpieza avanza en pasos cortos del hilo de registro, solo cuando no hay llamadas esperando.** Cada paso es una transacción completa: una interrupción nunca deja una llamada vigente sin contenido, y el único que escribe contenido es también el que lo borra. `calls.content_expired_at` marca lo ya borrado.
- **A61. Borrar las filas no basta: `cleanup.erasure_pending` obliga a terminar el borrado físico.** El índice FTS5 conserva las palabras de lo borrado hasta fusionarse entero, y SQLite, las páginas libres y el WAL. La fusión también va por pasos y termina cuando no quedan lápidas en `search_index_data`: esperar a que no haya nada que fusionar no acabaría nunca mientras entran llamadas. Con `secure_delete`, SQLite sobrescribe lo que libera.
- **A62. Una base anterior a la versión 7 se reescribe una vez con `VACUUM`.** Hasta entonces no se sobrescribía lo borrado, y activar `auto_vacuum` también lo exige. Si no hay sitio para dos copias, se avisa, se sigue sin compactar y `cleanup.rewrite_pending` hace que se intente al volver a abrirla.
- **A63. Al caducar la primera llamada que contenía un texto, la búsqueda señala la siguiente de la misma conversación.** Si no, un texto que sigue guardado dejaría de encontrarse.
- **A64. El texto de una consulta caduca con su última llamada.** Las demás todavía lo contienen. Se conserva su hash, que permite reconocer la consulta si la sesión continúa.
- **A65. La limpieza se detiene si el último uso fue hace más de un día y borraría llamadas de las 24 h anteriores a él.** Es lo que se ve con el reloj adelantado. Tras más tiempo parado que el plazo ocurre lo mismo, y se resuelve con la siguiente llamada.
