# LLM Gateway

Gateway HTTP local por el que pasan las llamadas a modelos de tus agentes de código. Las reenvía sin alterarlas y guarda qué se envió, qué respondió el modelo y cuánto tardó. Por ahora admite Claude Code.

## Uso

Necesita [uv](https://docs.astral.sh/uv/) y Python 3.14.

```sh
uv run llm-gateway serve
ANTHROPIC_BASE_URL=http://127.0.0.1:8377/claude claude
```

Claude Code conserva su inicio de sesión habitual. Mientras use el gateway, desactiva Remote Control.

## Ver una llamada

```sh
uv run llm-gateway show 3fa9c1d2
uv run llm-gateway show 3fa9c1d2 --part tools
```

Basta con los primeros 4 caracteres del hash. Sin `--part` muestra modelo, tokens, tiempos, herramientas pedidas y el tamaño de cada parte. Las partes son `system`, `messages`, `tools`, `response`, `thinking` y `params`. Un dato que el proveedor no informó aparece como `null`.

## Configuración

Es opcional, en `~/.config/llm-gateway/config.toml`:

```toml
port = 8377

[agents.claude]
upstream = "https://api.anthropic.com"
```

## Datos

- Las llamadas se guardan en `~/.local/share/llm-gateway/gateway.db` y el log en `~/.local/state/llm-gateway/gateway.log`, legibles solo por tu usuario.
- Las credenciales de autenticación no se guardan. Los secretos con formato reconocible (claves de API, JWT, claves privadas, contraseñas en asignaciones) se sustituyen por `[REDACTED]` en la copia guardada; el proveedor recibe el texto original. La detección no es infalible: trata la base como información sensible.
- Si no se puede registrar una llamada, el agente sigue trabajando y la pérdida queda anotada en la tabla `recording_gaps`.

## Desarrollo

```sh
uv run pytest
uv run pytest -m property
```

La estructura y las decisiones están en [ARCHITECTURE.md](ARCHITECTURE.md).
