# Multireview r2 — rmichelena/waha-mcp PR #1 (head b164498496 vs 9cac4a345d)
Panel 3/3: glm (glm-5.3), deepseek (v4.1-flash-1017), glm-flash (reemplazo del slot terra — falló 3.5 min con salida mínima; Opus falló por token expirado; Grok por timeout; glm-flash cubrió con análisis completo). 26 findings crudos.

## Veredicto: 0 Critical / 0 High · 5 Medium (1 nuevo fuerte + convergencia) · ~16 Low — CASI LISTO

## Fix verification r1 (verificado en código sobre b164498496)
- **M1 r1 FIXED** — `hook()` ahora re-chequea la membresía tras `refresh(unknown=True)` y devuelve 503 **sin insertar `seen`** si el chat sigue ausente (bridge.py:543-550). La pérdida permanente del primer mensaje de un chat nuevo está cerrada.
- **M2 r1 FIXED** — `Inventory.run()` ahora itera con `try/except Exception` + sleep y `gather(..., return_exceptions=True)` (inventory.py:195-211); el bucle ya no puede morir en silencio.
- **M3 r1 parcialmente FIXED** — el camino de cooldown 503 ahora está ejercitado por tests (checks.py:521+), pero sigue sin log/métrica al devolver 503 post-refresh y sin documentar el requisito de retry de WAHA (re-flaggeado como Low por glm-flash).

## Medium r2
- **M1 (2/3 glm+deepseek): outage del issuer se reporta como 401 "invalid token" en vez de 503 retryable** (bridge.py:728) — `principal()` devuelve None tanto para token inactivo como para fallo de transport/5xx/429, y `rpc()` responde 401+WWW-Authenticate en ambos casos. El cliente OAuth descarta el token y reinicia todo el authorization flow ⇒ tormenta de re-auth exactamente cuando el IdP está degradado. Fix: distinguir "issuer unavailable" (503 + Retry-After, sin WWW-Authenticate) de "token rejected" (401 sólo con introspección negativa definitiva).
- **M2 (glm): token-spray sin single-flight ni rate-limit** (bridge.py:656) — cada token único no cacheado dispara una introspección HTTP real (2s timeout, AsyncClient nuevo); un atacante no autenticado puede pulverizar tokens aleatorios sostenidamente y los 429 resultantes deniegan tokens legítimos. Fix: single-flight por digest + tope de concurrencia por principal/IP (converge con el Low de stampede de deepseek).
- **M3 (deepseek, nuevo): metadata webhooks se satisfacen con snapshot in-flight previo al cambio** (inventory.py:124) — `refresh()` se une a cualquier task in-flight; un `label.chat.deleted` llega durante el fetch del run() de 60s ⇒ el 204 se responde con un snapshot que aún tiene el label ⇒ la revocación de acceso (que resuelve por label) se retrasa hasta ~60-80s en vez de ~1s. Fix: registrar `started[session]`; si la task in-flight arrancó antes del webhook, esperarla y correr un `replace()` adicional. (Nótese: es el reverso del M1 r1 — el sharing que arregla unknown-chat lo rompe para metadata.)
- **M4 (deepseek): poll de delivery escanea toda la tabla jobs con callback Python por fila cada 50ms** (bridge.py:584) — sin índice `jobs(due)`, `EXPLAIN` muestra SCAN + temp B-tree + `inventory_fresh` por fila; con backlog de 10k son ~200k callbacks/s durante un outage. Fix: índices `jobs(due)`/`jobs(sub)` + cachear freshness por poll.
- **M5 (glm-flash, pre-existente pero el PR reestructura el bloque): presupuesto de retry da ~3-4s antes de descartar para siempre** (bridge.py:618) — 3 intentos con backoff 1s/2s; un receiver caído >4s pierde todos los eventos de la ventana, y `seen` (7 días) suprime el replay del webhook. Fix: presupuesto mayor para fallos de transporte, o documentar explícitamente la semántica at-most-3.

## Low (~16, a issues)
- **Header checks antes de auth (2/3 glm+glm-flash)** — 403/415/406 en vez de 401+WWW-Authenticate para llamadas no autenticadas; rompe discovery OAuth (bridge.py:717).
- **Token cache** — positive TTL 5s hard-coded mantiene token revocado hasta 5s (hacerlo configurable, deepseek); 1s pause global ignora Retry-After y bloquea todos los principals (glm-flash); evicción de inválidos y parsing de WAHA_SEEN_RETENTION_SECONDS sin cobertura de test (deepseek).
- **Empty-but-successful snapshot borra el inventario y descarta jobs encolados permanentemente** (inventory.py:143, deepseek) — un 200 con `[]` durante restart de WAHA ⇒ jobs → 403 → DELETE.
- **`sessions()`/`describe()` colapsan a enum vacío cuando el inventario es inválido** con `required` decidido de fuente freshness-agnóstica (bridge.py:276, deepseek).
- **Sin readiness gate** — entre arranque y primer snapshot todo se ve vacío; el lab lo enmascara esperando (inventory.py:40, deepseek).
- **Crash entre pre-update y POST borra el job al reiniciar** (bridge.py:597, glm) — attempts=3 persistido antes del POST ⇒ reintento computa attempt=4 > 3 ⇒ DELETE sin entregar.
- **Paging sin validar `limit` del upstream** (inventory.py:88, glm) + boundary 10,000 exacto contradice README "fewer than" (deepseek).
- **Worker busy-poll 20 q/s con UDF Python por fila** (glm+deepseek convergen con M4); dos queries de jobs casi idénticas que deben mantenerse en lockstep (bridge.py:584/591, deepseek).
- **Lock por suscripción sostenido a través del POST de red** (bridge.py:391/589, glm) — correcto pero bloquea unsubscribe/delivery ~2s con receiver lento.
- **Logs/observabilidad** — deliveries descartados por 401/403/410 sin rastro (glm-flash flaggea la ausencia de warning en el path 503 de chat nuevo); `logging.disable(INFO)` también en modo lab no-test (lab.py:366); test fuga `unknown_grace=1` sin restore (checks.py:521).
- **Test gaps** — progresión de backoff, 415/406, `fromMe` 0/1, cierre con refresh in-flight, capacidad LRU real, nunca ejercitados (checks.py:585, deepseek).

## Orden de fix sugerido
M1 (401 vs 503) → M3 (snapshot stale en metadata) → M5 (decisión explícita sobre retry budget) → M2 (single-flight + rate limit) → M4 (índices) → Lows.
