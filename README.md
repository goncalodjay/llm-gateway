# LLM Gateway

Gateway local por el que pasan las llamadas a modelos de tus agentes de código. Las reenvía sin alterarlas y guarda qué se envió, qué respondió el modelo y cuánto tardó. Admite Claude Code, Codex y, con OpenCode Go, también OpenCode, Hermes y Pi.

## Uso

Necesita [uv](https://docs.astral.sh/uv/) y Python 3.14.

```sh
uv tool install --editable .
llm-gateway service install
llm-gateway connect claude
llm-gateway connect codex
llm-gateway connect opencode
llm-gateway connect hermes
llm-gateway connect pi
```

`service install` deja el gateway funcionando como servicio de usuario de systemd: arranca solo y se recupera si falla. Tras actualizar el código, reinícialo con `systemctl --user restart llm-gateway`. Sin systemd, arráncalo a mano con `llm-gateway serve`.

`connect claude` muestra el cambio, pide confirmación y dirige Claude Code al gateway. Conecta un solo perfil: el de `--config-dir`, el de `CLAUDE_CONFIG_DIR` o `~/.claude`. Claude Code conserva su inicio de sesión habitual, pero desactiva Remote Control mientras esté conectado. Reinicia las sesiones que ya estuvieran abiertas.

`connect codex` hace lo mismo con `openai_base_url` en `config.toml` del perfil de `--config-dir`, de `CODEX_HOME` o de `~/.codex`. Sirve con el inicio de sesión de ChatGPT y con clave de API; el gateway distingue cada caso y usa el destino que corresponde. No conecta un perfil cuyo `model_provider` no sea `openai`, porque ese proveedor ignora la dirección.

OpenCode, Hermes y Pi se conectan solo para el proveedor OpenCode Go (`opencode-go`); los demás proveedores que uses en ellos no pasan por el gateway. Cada agente sigue usando su propia clave.

| Agente | Archivo | Clave |
| --- | --- | --- |
| `opencode` | `opencode.json` u `opencode.jsonc` en `$OPENCODE_CONFIG_DIR` o `~/.config/opencode` | `provider.opencode-go.options.baseURL` |
| `hermes` | `config.yaml` en `$HERMES_HOME` o `~/.hermes` | `model.base_url` |
| `pi` | `models.json` en `$PI_CODING_AGENT_DIR` o `~/.pi/agent` | `providers.opencode-go.baseUrl` |

- Hermes debe tener `opencode-go` como proveedor principal. Reinícialo después de conectar o desconectar, también si funciona como servicio. Si luego cambias de proveedor, `status` lo indica.
- Un archivo de OpenCode o de Pi con comentarios no se modifica: `connect` muestra lo que debes añadir a mano.
- Los subagentes de Hermes aparecen como sesiones aparte.

```sh
llm-gateway status              # servicio, base de datos, limpieza y perfiles conectados
llm-gateway disconnect claude   # vuelve a la conexión anterior
llm-gateway disconnect --all
llm-gateway service uninstall   # conserva los datos
```

`disconnect` solo revierte la dirección; el resto de tus cambios se conserva, y si la cambiaste a mano después de conectar no la toca. Si un perfil ya usaba otra dirección, el gateway le reenvía las llamadas a ella, con prioridad sobre `upstream` de `config.toml`, hasta que conectes un perfil sin dirección propia.

## Interfaz de terminal

Necesita [Bun](https://bun.sh). Instala sus dependencias una vez, y otra si cambian al actualizar:

```sh
bun install --frozen-lockfile --cwd tui
llm-gateway tui
```

Muestra el coste equivalente de API de todos los agentes, el gasto real del mes y, al entrar en un agente, su coste por día, modelos, latencia y sesiones recientes. De ahí se entra en una sesión, con sus consultas y las llamadas de cada una, y en una llamada, con todo lo que se envió y se recibió. Se actualiza sola al empezar y al terminar cada llamada. Pide un terminal de al menos 80x24.

La última línea indica las teclas principales:

- Flechas, RePág, AvPág, Inicio y Fin se mueven; Enter abre y Esc vuelve. En una sesión, Fin sigue lo nuevo según llega.
- `/` busca por hash o por texto desde cualquier pantalla.
- En una llamada, izquierda y derecha o `1` a `7` cambian de pestaña, y `[` y `]` van a la llamada anterior o siguiente de la consulta.
- `y` copia el hash completo de lo seleccionado, salvo en la búsqueda. Si el terminal no admite copiar, lo muestra.
- `p` cambia el periodo, `r` recarga y `q` sale.

## Ver una sesión, una consulta o una llamada

```sh
llm-gateway show 3fa9c1d2
llm-gateway show 3fa9c1d2 --part tools
```

El hash puede ser de una sesión, de una consulta (un mensaje tuyo y todas las llamadas que causó, incluidas las de los subagentes) o de una llamada, y basta con sus 4 primeros caracteres. Una sesión muestra sus consultas y una consulta sus llamadas, con el coste y los tokens sumados; `partial` indica que a alguna llamada le falta ese dato.

De una llamada, sin `--part`, muestra modelo, tokens, coste, tiempos, herramientas pedidas y el tamaño de cada parte. Las partes son `system`, `messages`, `tools`, `response`, `thinking` y `params`. Un dato que el proveedor no informó aparece como `null`.

Codex envía en cada llamada solo lo nuevo y se refiere a la anterior. El gateway reconstruye el contexto completo: `messages` lo trae entero y `context` indica cuántos de sus elementos vienen de llamadas anteriores (`inherited_messages`), cuál es la anterior y si está completo. `complete: false` significa que alguna no se registró o ya no conserva su contenido.

## API local

El gateway sirve los datos en `http://127.0.0.1:8377/api/v1`, solo para leer y solo desde tu ordenador. El token se crea en el primer arranque; si lo borras, el siguiente arranque crea otro.

```sh
curl -H "Authorization: Bearer $(cat ~/.local/state/llm-gateway/api-token)" \
  "http://127.0.0.1:8377/api/v1/summary?period=today"
```

| Ruta | Devuelve |
| --- | --- |
| `/summary?period=` | coste, tokens, llamadas y errores en total y por agente; gasto real del mes, aparte |
| `/agents/{agente}?period=` | coste por día, modelos, latencia mediana y 20 últimas sesiones |
| `/sessions?agent=&cursor=&limit=` | sesiones, primero las que empezaron más tarde |
| `/sessions/{id}?after=&limit=` | una sesión, sus llamadas en curso y sus consultas; `after` es el número de la última ya leída |
| `/turns/{id}`, `/calls/{id}` | una consulta o una llamada |
| `/calls/{id}/parts/{parte}` | el contenido de una parte, o 410 `content_expired` si ya caducó |
| `/search?q=&agent=&cursor=&limit=` | busca por hash y por texto |
| `/events` | avisos en vivo (SSE) |

`period` es `today`, `7d`, `30d` o `month`. La búsqueda trata lo que escribas como palabras literales y no incluye las definiciones de herramientas.

## Configuración

Es opcional, en `~/.config/llm-gateway/config.toml`:

```toml
port = 8377

[agents.claude]
upstream = "https://api.anthropic.com"
```

Codex usa `https://chatgpt.com/backend-api/codex` o `https://api.openai.com/v1` según el inicio de sesión. Un `upstream` distinto en `[agents.codex]` sustituye a los dos. OpenCode, Hermes y Pi usan `https://opencode.ai/zen/go/v1`.

### Caducidad del contenido

A los 60 días de cada llamada se borran sus mensajes, respuestas, herramientas, cabeceras y texto de búsqueda. Los tokens, el coste, los tiempos, el modelo y su sesión se conservan siempre. Para cambiar el plazo:

```toml
[retention]
content_days = 30   # 0: no caduca
```

La limpieza se hace un minuto después de arrancar y luego cada 6 horas, con el valor que haya en ese momento. Alargar el plazo no recupera lo ya borrado. No se borra nada si el valor no es válido, o si una fecha del sistema adelantada haría caducar llamadas del último día de uso; `status` lo indica. Las copias de configuración que hace `connect` no caducan.

### Tarifas

El primer arranque crea `~/.config/llm-gateway/rates.toml` con los precios públicos en USD por millón de tokens. Puedes editarlo: se relee al cambiar y solo afecta a las llamadas nuevas. Si un modelo no tenía tarifa, añádela y ejecuta:

```sh
llm-gateway reprice
```

### Gasto real

Las suscripciones y los agentes que pagas por uso se indican en `config.toml`:

```toml
[[subscriptions]]
name = "Claude Max"
agents = ["claude"]
amount = "100.00"
currency = "EUR"
since = "2026-01-01"

[agents.codex]
billing = "api"
```

`until` es opcional. `billing` vale `subscription` si no se indica. El gasto del mes aparece en `real_spend` de `/summary`. Reinicia el gateway si cambias estos datos.

## Datos

- Las llamadas se guardan en `~/.local/share/llm-gateway/gateway.db` y el log en `~/.local/state/llm-gateway/gateway.log`, legibles solo por tu usuario.
- Las credenciales de autenticación no se guardan. Los secretos con formato reconocible (claves de API, JWT, claves privadas, contraseñas en asignaciones) se sustituyen por `[REDACTED]` en la copia guardada; el proveedor recibe el texto original. La detección no es infalible: trata la base como información sensible.
- Si no se puede registrar una llamada, el agente sigue trabajando y la pérdida queda anotada en la tabla `recording_gaps`.

## Desarrollo

```sh
uv run pytest
uv run pytest -m property
cd tui && bunx tsc --noEmit && bun test
```

Las pruebas de `tui/` arrancan el gateway real con el Python de `.venv`, así que necesitan `uv sync` antes.

La estructura y las decisiones están en [ARCHITECTURE.md](ARCHITECTURE.md).
