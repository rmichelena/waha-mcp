# Multireview r1 — rmichelena/waha-mcp PR #1 (head 5605792dc5 vs 9cac4a345d)
Panel 3/3: glm (glm-5.3), deepseek (v4.1-flash-1017), glm-flash (z-ai/glm-5.3-flash, reemplazo del slot terra tras tres intentos fallidos). 23 findings crudos.

## Veredicto: 0 Critical / 0 High · 3 Medium · ~14 Low — CASI LISTO
El PR es una mejora real de robustez: el lock global reemplazado por locks por suscripción (weakref) con re-selección del job bajo lock cierra el TOCTOU; `seen` retention con migración e índice consistentes; remapeo de errores JSON-RPC corrige la clasificación -32602/-32603; backoff exponencial y sharing de refresh in-flight con `asyncio.shield` son coherentes y documentados; README alineado. Sin vulnerabilidades de seguridad (fail-closed y re-validación de acceso preservados).

## Medium
- **M1 (2/3 glm+glm-flash, verificado en código): pérdida permanente del primer mensaje de un chat nuevo** — `hook()` (bridge.py:505) hace `refresh(session, unknown=True)`; con el sharing in-flight (inventory.py:117) se une a un snapshot cuyo fetch arrancó ANTES de crear el chat ⇒ termina sin el chat, `refresh` devuelve True, el hook igualmente inserta `seen` (bridge.py:512) y responde 204 ⇒ el mensaje se consume y la retención de 7 días bloquea redelivery. La base siempre arrancaba fetch fresco en el momento del mensaje. Fix: tras `refresh→True` re-chequear membresía en `inventory_chats`; si sigue ausente, NO insertar `seen` y devolver 503 (retryable) — el orden seen-antes-de-confirmar es lo que hace la pérdida permanente.
- **M2 (deepseek): `Inventory.run()` sin guarda de fallos** — bare `while True: gather(...)` (inventory.py:180+); si `replace()` falla dentro de su propio `except` (el DELETE de fresh_sessions, :161-163), la task muere sin log, las sesiones expiran (~121s), todo `hook()` → 503 y `tools/call` falla para siempre sin señal; el fallo sólo emerge en shutdown donde `await sync` re-raisea y salta los close(). Fix: try/except por iteración + `gather(..., return_exceptions=True)` + guardar el DELETE del failure-branch.
- **M3 (deepseek): cooldown 1s de chat nuevo devuelve 503 y el camino es in-testeado** — `refresh(unknown=True)` devuelve False si `now - updated < unknown_grace` (inventory.py:121-124) ⇒ el primer mensaje tras cada refresh (60s o webhook-triggered) se descarta con 503 sin `seen` ni job; si WAHA no reintenta non-2xx, se pierde. `lab.py` pone `unknown_grace=0` en tests, así que la suite pasa por diseño y el branch está en 0% de cobertura. Fix: en cooldown, registrar `seen` + encolar optimista y filtrar en delivery, o añadir test con el valor de producción que aserte el 503 y el reintento; documentar la suposición de retry de WAHA.

## Low (~14, a issues)
- **Token cache flushable (3/3)** — FIFO sobre inserción, sin purge de expirados, cachea también tokens inválidos: 4096 tokens basura delata la caché y expulsa principals legítimos (DoS barato de latencia); además la evicción dispara incluso al re-insertar clave existente (bridge.py:664). Y sólo se negative-cachea `200 active:false` — un 5xx/429 del IdP no se cachea, contradice el README y amplifica la carga en outage (bridge.py:639).
- **fromMe estrecho e invisible (3/3)** — acepta sólo `False` e `int 0`; `0.0`/`"false"` caen a 204 silencioso; y payload sin clave `fromMe` ahora es 204 (antes 400 ruidoso). Unrated y sin fixtures. Normalizar y distinguir ausencia de valor explícito.
- **Logging sin traceback (2/3)** — catch-all de rpc() usa `.error` sin `exc_info` (bridge.py:733) igual que `replace()` (inventory.py:161); operador ve -32603 sin causa. Usar `.exception(...)`.
- **Deliveries descartados sin log (glm)** — jobs borrados por 401/403/400/410 o intentos agotados no dejan rastro; pérdida de mensajes con observabilidad cero (bridge.py:606).
- **Job envenenado se reintenta para siempre** — `json.loads(body)` fuera de try; corrupto ⇒ escapa al catch-all del worker, nunca se borra, `attempts` crece sin cota y bloquea la cabeza de la cola (bridge.py:598).
- **`default_session()` ignora freshness** — tras fallo de refresh, `tools/list` anuncia enum vacío con session "opcional" pero `target()` falla con -32602: outage parece bug de cliente (bridge.py:193 vs 180).
- **Subscripciones inertas** — `sessions()` admite sesiones con inventario vacío; `authorized_selection` nunca dispara, silencio total para el cliente (bridge.py:391).
- **Orden de validación** — introspección OAuth (hasta 2s de red) corre antes de los checks baratos de Origin/Content-Type/Accept (bridge.py:672).
- **Paging `while-else` frágil** — el límite de 10k chats depende de la semántica del `else`; acepta 10,100 vs los 10,000 documentados (inventory.py:68-92).
- **Test gaps** — retention test no detecta sobre-borrado (no aserte que fila reciente sobrevive, checks.py:534); test de sharing restaura el monkeypatch fuera del `finally` (checks.py:512) y puede flakear si la suite pasa de 60s (checks.py:507); sin cobertura del cache de introspección (checks.py:466).

## Orden de fix sugerido
M1 → M2 → M3 → token cache (expirados + negative-cache + LRU) → logging → resto/Lows.

