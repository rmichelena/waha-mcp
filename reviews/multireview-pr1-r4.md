# Multireview r4 — rmichelena/waha-mcp PR #1 (head dbb87ab46f vs 9cac4a345d)
Panel 3/3: glm (7), deepseek (9), glm-flash (8; slot terra — terra volvió a fallar con salida vacía 4ª vez, Opus sin auth, Grok timeout; glm-flash finisher). 24 findings crudos.

## Veredicto: 0 High · 6 Medium · ~13 Low — GO (criterio de merge: sólo bloquean Critical/High)

## Fix verification r3 (verificado en código sobre dbb87ab46f)
- **H1-r3 (4xx dispara breaker 503) FIXED** — ahora sólo TransportError, 429 y status ≥500 arman `issuer_retry_at`; 4xx ⇒ log + `claims=None` (token rechazado) sin breaker (bridge.py:694-703).
- **M1-r3 (metadata_changed inline sin cota) FIXED** — `metadata_changed()` ya no espera la snapshot in-flight: invalida, limpia `unknown_retry_at` y hace `wakeup.set()`; el webhook no bloquea (inventory.py:126-132).
- **M4-r3 (jobs sin cap) FIXED** — cap `jobs_per_subscription` por sub antes de encolar, con 503 Retry-When lleno (bridge.py:540-547). Residual nuevo: ver M1.
- **M2-r3 (unknown-chat snapshot storm) PARCIAL** — `unknown_retry_at` acorta a 5s y hay cap por sub, pero el webhook de chat permanentemente ausente sigue disparando una snapshot completa cada ~5s indefinidamente (re-flaggeado M5 abajo).
- **M3-r3 (crash-restart escapa presupuesto) PARCIAL** — `attempt <= 3` verifica antes del POST; sigue sin lease timestamp, y una excepción fuera del handler httpx deja el job permanentemente due (ver M2).

## Medium
- **M1 (2/3 glm+deepseek): queue-full 503 revierte jobs ya encolados de otras subs del mismo mensaje** (bridge.py:543) — el cap se chequea dentro del loop de subs; al agotarse una, el raise 503 descarta los jobs ya insertados para subs previas y el evento completo se pierde del primer intento (se re-entrega por retry de WAHA, pero mezcla éxito/fracaso). Fix: pre-contar por sub antes del loop o encolar en transacción y recortar.
- **M2 (deepseek): excepción fuera del handler httpx deja el job permanentemente due y starva la cola de entrega** (bridge.py:628) — errores no-httpx (db corrupta, bug) no incrementan attempts ni fijan due ⇒ loop infinito del worker sobre el mismo job. Fix: catch-all que marque attempts/due.
- **M3 (deepseek): primer arranque post-upgrade backfill de todas las filas de `seen` + índice construido dentro del constructor** (bridge.py:171) — migración bloqueante en startup con tabla grande ⇒ downtime. Fix: construir índice en background o por lotes.
- **M4 (glm): sin cota de concurrencia en introspección; cada principal() crea un nuevo AsyncClient** (bridge.py:689) — escaneo paralelo de tokens sigue sin single-flight ni pool compartido (regresión de M1-r2 sin fix, ahora con cache la ventana es menor).
- **M5 (glmflash): chat permanentemente desconocido sostiene snapshot completa cada ~5s indefinidamente** (bridge.py:527) — WAHA reintenta, cada intento corre refresh con `unknown=True`; con chats muertos persistentes es load perpetuo contra WAHA. Fix: backoff exponencial por sesión o neg-cache por chat con TTL.
- **M6 (glmflash): introspección sin credenciales del recurso ⇒ 401 del issuer se clasifica como token inválido sin breaker** (bridge.py:700) — tras el fix H1, un 4xx auténtico del issuer (auth de la app, no del token) se silencia como rechazo. Fix: distinguir 401 del issuer con autenticación de recurso, o log warning con cuerpo.

## Low (~13, a issues)
- Header checks 403/415/406 antes de 401+WWW-Authenticate (re-flag 3ª vez, bridge.py:755).
- Backoff de retry ignora Retry-After del receiver en 429 (glm).
- metadata_changed no limpia el backoff de fallos `retry_at`, recuperarse de un blip WAHA puede esperar hasta 64s pese a señal viva (glm+glmflash 2/3, inventory.py:127 — distinto de unknown_retry_at).
- fake_waha cap de páginas a 2 filas; path full-page-then-empty sin test (glm, lab.py:227).
- Worker poll 20Hz con UDF no determinista en el hot query (re-flag, glm).
- Unknown-chat webhook mantiene la request abierta hasta 30s por snapshot (deepseek).
- 3xx o introspección no-JSON devuelve 503 sin armar ventana de reintento (deepseek).
- Deadlines del token cache medidos antes de la llamada; misses concurrentes no compartidos (deepseek).
- read() sigue tratando página corta como fin de lista (re-flag r1, deepseek).
- Test del cache OAuth depende de entrada de 5s sobreviviendo al loop de probes (deepseek).
- 400 de eventos no reconocidos puede volverse retry-loop infinito con la config documentada (deepseek).
- Worker puede livelock en job que lanza determinísticamente antes del update attempts/due (glmflash, relacionado M2).
- Esquema de auth case-sensitive: "bearer" RFC 6750 rechazado (glmflash).
- Webhooks firmados sin timestamp/nonce: replays re-suspenden sesiones (glmflash).
- Escritura de invalidación fallida deja fila stale en fresh_sessions; un restart puede servir snapshot vieja como fresca (glmflash).
- Cleanup corre 4 DELETE transacciones por segundo sin nada que borrar (glmflash).

## Orden de fix sugerido
M1 (rollback de jobs) → M2 (catch-all attempts/due) → M5 (backoff unknown-chat) → M3 (migración background) → M4 (single-flight/pool) → M6 → Lows. Ninguno bloquea merge por el criterio C/H, pero M1/M2 afectan entrega de eventos.
