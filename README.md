# Refactorly API

Backend para una aplicación de **code review asistida por LLM**. El usuario envía código fuente, el backend
lo remite a un modelo de lenguaje (Gemini, DeepSeek, OpenAI u OpenRouter) con un system prompt especializado en revisión y refactoring,
y retorna una explicación detallada de cada problema junto al código original anotado
(por qué, cuándo y cómo corregir cada issue).

El LLM actúa como **copiloto** — sugiere y hace pensar — **no** reescribe código automáticamente.

---

## Stack

| Capa | Tecnología |
|------|-----------|
| Framework | FastAPI + Uvicorn |
| LLM | LangChain (Gemini, DeepSeek, OpenAI, OpenRouter, extensible) |
| Persistencia | SQLite (`aiosqlite`) o Postgres (`asyncpg`) |
| Autenticación | Supabase Auth (JWT) o API key |
| Rate Limiting | slowapi (in-memory) |
| Validación | Pydantic v2 + pydantic-settings |
| Streaming | Server-Sent Events (`sse-starlette`) |
| Logging | structlog (estructurado) |

---

## Arquitectura: Clean Architecture

Las dependencias apuntan hacia el dominio: `domain` no importa nada del resto, y `application` e `infrastructure` solo conocen `domain`. La capa `api` es la única que junta todo: `dependencies.py` crea las implementaciones concretas y se las entrega al servicio.

```mermaid
graph TB
    MID["🛡️ Middlewares<br/>Request ID · Security · Size Limit"]
    API["🎯 API<br/>Routers · Schemas · Dependencies"]
    SRV["⚙️ Application<br/>ReviewService · ReviewJob · ResponseParser"]
    DOM["🧠 Domain<br/>Modelos · Interfaces · Excepciones · Prompt"]
    INF["🔧 Infrastructure<br/>LLM · SQLite/Postgres · Supabase · Cache"]
    CFG["⚙️ Config<br/>Settings (.env)"]

    MID --> API
    API --> SRV
    API -->|crea| INF
    API --> CFG
    SRV --> DOM
    INF -.->|implementa| DOM
```

### Principios SOLID aplicados

| Principio | Cómo se cumple |
|-----------|---------------|
| **S** — Single Responsibility | `ReviewService` orquesta, `ResponseParser` parsea, `MemoryCache` cachea, `SQLiteReviewRepository` persiste. Una razón para cambiar cada clase. |
| **O** — Open/Closed | Un provider nuevo es una clase más su alta en el factory y en la configuración. `ReviewService` no cambia. |
| **L** — Liskov Substitution | Los providers son intercambiables vía `LLMProvider`, y los repositorios SQLite y Postgres vía `ReviewRepository`. |
| **I** — Interface Segregation | Interfaces pequeñas y separadas: `LLMProvider`, `ReviewRepository`, `CacheProvider`, `TokenVerifier` y `AuthProvider`. |
| **D** — Dependency Inversion | `ReviewService` depende de interfaces, no de implementaciones concretas. La inyección ocurre en `dependencies.py`. |

---

## Flujo de una Review

```mermaid
sequenceDiagram
    actor U as Usuario
    participant API as API
    participant SRV as ReviewService
    participant CACHE as CacheProvider
    participant LLM as LLMProvider
    participant DB as ReviewRepository

    U->>API: POST /api/review<br/>{code, language?, provider?, model?}
    API->>API: autentica y aplica el rate limit
    API->>SRV: review_stream(request, user_id)
    SRV->>SRV: resuelve provider y modelo

    alt Hay una petición idéntica en curso
        SRV-->>U: chunks ya generados y los que sigan
    else Está en caché
        SRV->>CACHE: get(key)
        CACHE-->>SRV: CodeReview
        SRV-->>U: chunks
    else Review nueva
        SRV->>LLM: stream(system_prompt, código + idioma)
        loop mientras el modelo responde
            LLM-->>SRV: fragmento
            SRV-->>U: event: chunk
        end
        SRV->>SRV: ResponseParser.parse()
        SRV->>DB: save(review)
        SRV->>CACHE: set(key, review)
    end

    SRV-->>U: event: done
```

### Streaming (Server-Sent Events)

El endpoint `POST /api/review` responde con un stream SSE:

| Evento | `data` |
|--------|--------|
| `chunk` | Fragmento de la explicación en markdown, a medida que el LLM la genera |
| `done` | JSON de la review guardada (mismos campos que `GET /api/review/{id}`, incluido `annotated_code`) |
| `error` | Mensaje de error. No se guarda nada |

Una respuesta cortada por `MAX_TOKENS` o vacía termina en `error`: no se guarda ni se cachea.

La generación no depende de la conexión: si el cliente se va a mitad, la review se completa igual y aparece en su historial. Las peticiones idénticas del mismo usuario que coinciden en el tiempo comparten una sola llamada al LLM.

### Formato de la review

El LLM **no reproduce el código**. Devuelve un encabezado por issue con su número de línea, y el servidor arma `annotated_code` sobre el código original:

```
### [ISSUE-1] L2 · blocking · Resta en vez de suma
```

- `explanation`: la respuesta completa del modelo.
- `annotated_code`: el código original con un comentario en cada línea señalada. Sin issues, queda igual al original.
- Si no se envía `language`, el modelo lo indica en una primera línea `<!-- language: x -->`. Llega en los `chunk`, pero no en `explanation`.

---

## Funcionalidades de Seguridad

| Funcionalidad | Implementación |
|--------------|----------------|
| **Autenticación** | API key o JWT de Supabase. Cada usuario ve solo sus reviews. |
| **Rate Limiting** | `slowapi`, con un límite declarado en cada ruta. Se cuenta por usuario, o por IP sin sesión. En memoria. |
| **Response Caching** | `MemoryCache` (TTL configurable, máximo 500 entradas). No se comparte entre usuarios. La respuesta cacheada se reemite como chunks. |
| **Security Headers** | `SecurityHeadersMiddleware`: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `X-Permitted-Cross-Domain-Policies` y `Cache-Control: no-store`. |
| **Request Size Limit** | `RequestSizeLimitMiddleware`: cuenta los bytes recibidos y responde HTTP 413 si superan el máximo. |
| **Errores genéricos** | El detalle de los fallos del provider o de la base queda en el log, no llega al cliente. |
| **Logging** | `structlog`: cada línea lleva fecha y hora, y las de una request, su `request_id`. |

### Orden de ejecución de middlewares

```mermaid
graph LR
    A[Request] --> B["CORS"]
    B --> C["Request ID"]
    C --> D["Security Headers"]
    D --> E["Size Limit"]
    E --> F["Router<br/>autenticación y rate limit"]
```

La respuesta recorre el mismo camino a la inversa. Las respuestas 200, 401, 413 y 429 pasan por `SecurityHeadersMiddleware` y CORS.

---

## Estructura del Proyecto

```
app/
├── main.py                      # App FastAPI, lifespan y middlewares
├── config/
│   ├── settings.py              # Pydantic Settings (.env)
│   └── logging.py               # Configuración de structlog
├── domain/                      # Capa interna, sin dependencias del proyecto
│   ├── models.py                # CodeReview · ReviewRequest · AuthUser · AuthSession
│   ├── interfaces.py            # Contratos (ABCs)
│   ├── exceptions.py            # RefactorlyError y derivadas
│   └── prompts.py               # System prompt del copiloto
├── application/services/        # Lógica de negocio
│   ├── review.py                # ReviewService (orquestador)
│   ├── job.py                   # ReviewJob (una generación, varios clientes)
│   ├── errors.py                # Mensajes de error seguros para el cliente
│   └── parser.py                # ResponseParser (anota el código original)
├── infrastructure/              # Implementaciones concretas
│   ├── llm/                     # base_provider, openai, gemini, deepseek, openrouter, fallback y factory
│   ├── database/                # sqlite.py · postgres.py
│   ├── auth/supabase.py         # Registro, login y verificación de JWT
│   └── cache/memory.py          # MemoryCache (dict + TTL)
├── api/                         # Capa de presentación
│   ├── router.py                # /api/review
│   ├── auth.py                  # /api/auth
│   ├── providers.py             # /api/providers
│   ├── schemas.py               # Cuerpos del contrato HTTP
│   ├── security.py              # Resuelve el usuario de cada request
│   ├── dependencies.py          # Crea y entrega los recursos de la app
│   ├── streaming.py             # Presentador SSE
│   └── limiter.py               # Limiter de slowapi
└── middleware/
    ├── security.py              # SecurityHeaders + RequestSizeLimit
    └── logging.py               # RequestIdMiddleware
docs/API.md                      # Contrato para el frontend
tests/                           # Tests con un LLM falso
run.py                           # Entry point de desarrollo
requirements.txt                 # Dependencias directas
requirements.lock                # Versiones exactas
requirements-dev.txt             # pytest, ruff, mypy
.env.example                     # Plantilla de variables de entorno
```

---

## Instalación y Ejecución

Probado con Python 3.14.

```bash
# 1. Clonar y crear entorno virtual
python3 -m venv venv
source venv/bin/activate

# 2. Instalar dependencias (versiones fijadas)
pip install -r requirements.txt -c requirements.lock

# 3. Configurar variables de entorno
cp .env.example .env
# Agregar la API key del provider que uses

# 4. Ejecutar en desarrollo
python run.py
# o directamente:
fastapi dev app/main.py
```

El servidor estará disponible en `http://localhost:8000`.

Documentación interactiva (Swagger): `http://localhost:8000/docs`

> Si actualizas la versión de Python del sistema, el `venv` deja de funcionar: recréalo con `python3 -m venv --clear venv` y reinstala.

### DeepSeek local con Ollama (gratis)

```bash
ollama pull deepseek-coder-v2:16b
```

Ollama usa por defecto un contexto corto (4096 tokens) y **recorta en silencio** el código largo. Súbelo en el servidor de Ollama con la variable `OLLAMA_CONTEXT_LENGTH=16384`.

Para usar la API oficial (de pago, requiere saldo) cambia en `.env`:

```env
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODELS=deepseek-flash
DEEPSEEK_API_KEY=tu_key
```

### OpenRouter y respaldo automático

[OpenRouter](https://openrouter.ai) da acceso a modelos de varios fabricantes, algunos gratuitos (terminan en `:free`). Con `OPENROUTER_API_KEY` se puede pedir `"provider": "openrouter"`.

Como los modelos gratuitos cambian, se saturan o desaparecen, `REVIEW_FALLBACKS` define una cadena que se prueba en orden:

```env
REVIEW_FALLBACKS=gemini:gemini-3.5-flash-lite,openrouter:nvidia/nemotron-3.5-lightning:free,openrouter:google/gemma-4-26b-a4b-it:free
```

- Solo se usa si la petición **no** indica `provider` ni `model`; en ese caso reemplaza a `DEFAULT_PROVIDER`.
- Se pasa al siguiente si el modelo falla, responde vacío o no empieza a responder en `FALLBACK_FIRST_CHUNK_SECONDS` (el último no tiene ese límite). Los eslabones no se reintentan.
- Nunca se cambia de modelo después del primer fragmento, para no mezclar dos respuestas.
- La review guarda el modelo que respondió de verdad y cada salto queda en el log (`llm_fallback`). Los eslabones sin API key se saltan (`llm_fallback_skipped`).
- La caché se consulta antes que la cadena.

Los modelos de la cadena no necesitan estar en `<PROVIDER>_MODELS`, así que revisa que sean gratuitos. El plan gratuito de OpenRouter permite 20 peticiones por minuto y 50 por día (1000 con al menos 10 USD comprados), compartidas por todos tus usuarios. Si cae Gemini, el código enviado pasa a OpenRouter y a proveedores que pueden guardarlo.

### Tests y chequeos

```bash
pip install -r requirements-dev.txt -c requirements.lock
ruff check .
mypy
pytest
```

Los tests usan un LLM falso: no hacen llamadas de red ni leen tus API keys.

---

## Variables de Entorno (`.env`)

Las variables de entorno ya exportadas en la shell tienen prioridad sobre `.env`.

| Variable | Default | Descripción |
|----------|---------|-------------|
| `GEMINI_API_KEY` | vacío | Solo si usas Gemini |
| `OPENAI_API_KEY` | vacío | Solo si usas OpenAI |
| `DEEPSEEK_API_KEY` | vacío | Solo si usas la API oficial de DeepSeek |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | API oficial o servidor local compatible (Ollama) |
| `OPENROUTER_API_KEY` | vacío | Solo si usas OpenRouter |
| `DEFAULT_PROVIDER` | `gemini` | `gemini`, `deepseek`, `openai` u `openrouter` |
| `GEMINI_MODELS` | `gemini-3.5-flash-lite` | Modelos permitidos; el primero es el default |
| `DEEPSEEK_MODELS` | `deepseek-flash` | Modelos permitidos; el primero es el default |
| `OPENAI_MODELS` | `gpt-4o,gpt-4o-mini` | Modelos permitidos; el primero es el default |
| `OPENROUTER_MODELS` | `nvidia/nemotron-3.5-lightning:free,google/gemma-4-26b-a4b-it:free` | Modelos permitidos; el primero es el default |
| `REVIEW_FALLBACKS` | vacío | Cadena `provider:model` de respaldo |
| `FALLBACK_FIRST_CHUNK_SECONDS` | `30` | Espera a que un eslabón empiece a responder |
| `LLM_TEMPERATURE` | `0.3` | Temperatura (no se envía a Gemini 3 o superior) |
| `DATABASE_PATH` | `reviews.db` | Ruta del archivo SQLite |
| `HOST` | `127.0.0.1` | Host del servidor |
| `PORT` | `8000` | Puerto del servidor |
| `CORS_ORIGINS` | `http://localhost:3000` | Orígenes CORS (separados por coma o JSON) |
| `API_KEY` | vacío | Clave para scripts (mínimo 32 caracteres) |
| `SUPABASE_URL` / `SUPABASE_PUBLISHABLE_KEY` | vacío | Login de usuarios |
| `DATABASE_URL` | vacío | Postgres; vacío usa SQLite |
| `AUTH_RATE_LIMIT` | `5/minute` | Rate limit de registro y login |
| `DOCS_ENABLED` | `true` | Sirve `/docs` |
| `RELOAD` | `false` | Recarga automática en `run.py` |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `REVIEW_RATE_LIMIT` | `5/minute` | Rate limit para POST /api/review |
| `HISTORY_RATE_LIMIT` | `30/minute` | Rate limit para GET/DELETE |
| `CACHE_TTL_SECONDS` | `900` | TTL del caché en segundos (0 = deshabilitado) |
| `MAX_BODY_SIZE` | `100000` | Tamaño máximo del body en bytes |
| `MAX_TOKENS` | `4096` | Máximo de tokens de salida por review |
| `LLM_TIMEOUT_SECONDS` | `120` | Gemini: límite de la petición entera. OpenAI y DeepSeek: de cada espera |
| `LLM_MAX_RETRIES` | `1` | Reintentos tras el primer intento (0 = ninguno) |

---

## Autenticación y base de datos

Todas las rutas de reviews requieren autenticación y cada usuario ve solo las suyas. Contrato completo para el frontend en [docs/API.md](docs/API.md).

| Modo | Cómo se envía | Dueño de las reviews |
|------|---------------|----------------------|
| API key (tus scripts y pruebas) | `X-API-Key: <API_KEY>` | usuario `local` |
| Usuarios (frontend) | `Authorization: Bearer <access_token>` | el usuario de Supabase |

Las reviews guardadas antes de la autenticación pertenecen a `local`.

### Configurar Supabase

1. Crear un proyecto en [supabase.com](https://supabase.com).
2. En las claves JWT del proyecto, comprobar que firma con una clave asimétrica (ES256 o RS256). Con el secreto compartido HS256 los tokens se rechazan.
3. Copiar la URL y la *publishable key* a `SUPABASE_URL` y `SUPABASE_PUBLISHABLE_KEY`.
4. Copiar a `DATABASE_URL` la cadena del **session pooler** (botón *Connect*), con `?sslmode=require` al final. La conexión directa del plan gratuito es solo IPv6.
5. Email: el servidor de correo incluido solo envía a miembros de tu organización y muy pocos mensajes por hora. Para probar, desactivar la confirmación de email; para usuarios reales, configurar un SMTP propio.

La tabla `reviews` se crea sola, con *row level security* activado para que la API pública de Supabase no pueda leerla. El plan gratuito pausa el proyecto tras una semana sin uso.

### Antes de producción

- `DOCS_ENABLED=false`, `RELOAD=false`, `CORS_ORIGINS` con el dominio real y HTTPS por delante.
- Dejar `API_KEY` vacía si no la necesitas.
- El caché y el rate limit viven en memoria: con varios procesos, cada uno lleva los suyos.
- Detrás de un proxy, configurar `--forwarded-allow-ips` para que el rate limit vea la IP real.

---

## Endpoints de la API

| Método | Ruta | Descripción | Rate Limit |
|--------|------|-------------|:---:|
| `POST` | `/api/review` | Envía código para revisión. Responde con **SSE stream** en tiempo real. | 5/min |
| `GET` | `/api/review/history` | Reviews del usuario, paginadas (`limit`, `offset`). | 30/min |
| `GET` | `/api/review/{id}` | Obtiene una review por ID. | 30/min |
| `DELETE` | `/api/review/{id}` | Elimina una review por ID. | 30/min |
| `GET` | `/api/providers` | Providers configurados y sus modelos permitidos. | 30/min |

### Ejemplo de request

```bash
# Los ejemplos usan la API key; el frontend envía Authorization: Bearer
curl -X POST http://localhost:8000/api/review \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"code": "def add(a, b):\n    return a + b", "language": "python", "response_language": "es"}'
```

### Ejemplo de response (SSE)

```
event: chunk
data: ### [ISSUE-1] L2 · blocking · Resta en vez de suma

event: chunk
data: **POR QUÉ:** la función devuelve un resultado incorrecto...

event: done
data: {"id":"…","annotated_code":"def add(a, b):\n    return a - b  # [ISSUE-1] Resta en vez de suma","explanation":"### [ISSUE-1] …", …}
```

### Idioma de respuesta

El campo `response_language` del request controla el idioma en que el copiloto responde:

| Valor | Idioma |
|-------|--------|
| `"es"` | Español (default) |
| `"en"` | Inglés |

El idioma se incluye como instrucción en el mensaje enviado al LLM y forma parte de la clave del caché — una review en español y una en inglés del mismo código se cachean por separado.

```bash
# Review en inglés (opcional)
curl -X POST http://localhost:8000/api/review \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"code": "def add(a, b):\n    return a + b", "language": "python", "response_language": "en"}'
```

Cualquier otro valor distinto a `"es"` o `"en"` genera un error de validación 422.

### Selección de provider y modelo (por request)

El backend soporta que el frontend elija el provider y el modelo en cada request mediante los campos opcionales `provider` y `model`. Si se omiten, se usa la cadena `REVIEW_FALLBACKS`; si está vacía, `DEFAULT_PROVIDER` y el primer modelo de `<PROVIDER>_MODELS`. Un modelo que no esté en esa lista devuelve un evento SSE `error`.

```bash
# Selección explícita de provider + modelo
curl -N -X POST http://localhost:8000/api/review \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"code": "def suma(a, b):\n    return a + b", "provider": "gemini", "model": "gemini-3.5-flash-lite"}'

# Sin provider ni model: cadena de respaldo o provider por defecto
curl -N -X POST http://localhost:8000/api/review \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"code": "def suma(a, b):\n    return a + b"}'
```

`provider` y `model` forman parte de la clave del caché — una review del mismo código con modelos distintos se cachea por separado.

### Optimización de tokens

| Mecanismo | Ahorro | Transparente al frontend |
|-----------|--------|:---:|
| `MemoryCache` | 0 tokens para código idéntico dentro del TTL | ✅ |
| Llamada compartida | Peticiones idénticas simultáneas pagan una sola vez | ✅ |
| Review en segundo plano | Lo ya pagado no se pierde si el cliente se desconecta | ✅ |
| `MAX_TOKENS` | Tope de salida que corta respuestas desbocadas | ✅ |
| Issues por número de línea | El modelo no repite el código en la salida | ✅ |

El consumo de tokens por request se loguea (`llm_tokens`) con su `request_id` para poder monitorear el uso del tier gratuito. Los reintentos del SDK no aparecen en ese log.

El prompt caching de OpenAI no aplica: requiere un prefijo de 1.024 tokens y el system prompt es bastante más corto.

---

## Decisiones de Diseño

### ¿Por qué Clean Architecture y no MVC?

MVC mezcla lógica de negocio con infraestructura en el controller. Clean Architecture fuerza a que el dominio no dependa de nada externo. Si mañana OpenAI cambia su SDK, solo cambiás `openai_provider.py`. El resto del sistema ni se entera.

### ¿Por qué ABC y no Protocol para las interfaces?

`ABC` con `@abstractmethod` requiere herencia explícita. El IDE te avisa si no implementaste todos los métodos. `Protocol` usa duck typing estructural y falla en runtime. Para contratos de arquitectura, ABC es más seguro y explícito.

### ¿Por qué SSE y no WebSocket?

SSE es unidireccional (servidor → cliente) y suficiente para este caso, donde el cliente solo escucha. Como la ruta es `POST` y requiere un header de autenticación, el cliente lee el stream con `fetch`, no con `EventSource`. WebSocket sería innecesario.

### ¿Por qué caché en memoria y no Redis?

Un `dict` con TTL cubre el 100% de los casos para una app single-worker. Redis agrega infraestructura, latencia de red, y complejidad operativa que no se justifica en este etapa. Si se escala a múltiples workers, la interfaz `CacheProvider` permite migrar a Redis sin tocar el service.

### ¿Por qué `ReviewResponse` separado de `CodeReview`?

`CodeReview` es la entidad de dominio y persistencia; `ReviewResponse`, en `api/schemas.py`, es el contrato HTTP. La entidad tiene `user_id` y la respuesta no lo expone. `ReviewRequest` sigue en el dominio porque es la entrada del caso de uso.

---

## Extensibilidad

### Agregar un nuevo provider LLM (Anthropic, etc.)

1. Instalar su integración de LangChain (`langchain-anthropic`) y añadirla a `requirements.txt`.
2. Crear `app/infrastructure/llm/anthropic_provider.py`:

```python
class AnthropicProvider(BaseLLMProvider):
    _MODEL = "<id-del-modelo>"
    _PROVIDER = "anthropic"

    def _build_chat_model(self) -> ChatAnthropic:
        return ChatAnthropic(
            api_key=SecretStr(self._api_key),
            model=self.model_name,
            temperature=self._temperature,
            max_tokens=self._max_tokens,
            timeout=self._timeout,
            max_retries=self._max_retries,
        )
```

3. Agregarlo a `LLMProviderFactory.PROVIDER_MAP`, la fuente de verdad de los providers soportados. Pedir otro nombre devuelve un evento SSE `error`.
4. Agregar `<PROVIDER>_API_KEY` y `<PROVIDER>_MODELS` en `settings.py` y su rama en `get_provider_config` (`dependencies.py`).
5. Comprobar cómo informa el corte por límite de tokens: `base_provider.py` lee `finish_reason`, y no todos los proveedores usan ese campo (Anthropic usa `stop_reason`).

`ReviewService` y los middlewares no se tocan.

---

## Licencia

[MIT](LICENSE)
