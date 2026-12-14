# Multireview r1 — rmichelena/waha-mcp @ main (acabcb57, repo mode)
Panel 3/3: terra (gpt-5.6-terra), glm (glm-5.3), deepseek (v4.1-flash-1017). Sin sustituciones.

## Veredicto: 3 High · ~6 Medium adicionales · ~12 Low — NO listo para producción sin fixes
Dominante: modelo de concurrencia inventario/delivery. El código es sano en authz (fail-closed, HMAC compare_digest, re-chequeo de permisos en queue y delivery), pero los tres reviewers convergen en que un receiver lento o un burst de webhooks durante un refresh pueden tirar abajo la ingesta completa.

## High
- **H1 (3/3): lock global sostenido sobre red** — `self.lock` (bridge.py:511) se retiene durante `post_signed` (entregas :548 y challenge :383, timeout 2s); `hook()` (:473) necesita el mismo lock para dedupe+queue ⇒ un receiver lento bloquea TODA la ingesta de webhooks y subscribe/unsubscribe; con N jobs en cola la latencia crece lineal y dispara retries de WAHA que se encolan detrás del mismo lock. Fix: snapshot del job bajo lock, POST fuera del lock, re-adquirir para aplicar resultado (con chequeo de versión/attempt); locks por suscripción/sesión; sección crítica de hook() sólo trabajo síncrono de DB.
- **H2 (1/3 deepseek, fuerte): blackout periódico de fresh_sessions** — refresh() hace `DELETE FROM fresh_sessions` ANTES del fetch (inventory.py:113) y re-inserta después del snapshot (hasta 30s) ⇒ cada ciclo de 60s, toda lectura (messages_page), events/list y matching de eventos del session falla durante el fetch; se ve como bug de permisos intermitente. Fix: reemplazar snapshots + upsert de fresh en una sola transacción al final; servir snapshot previo y marcar stale sólo tras fallo real.
- **H3 (2/3 deepseek+glm): refresh sin coalescing ni throttle** — cada webhook que llega con chat no-fresh/inexistente dispara su propio snapshot completo (bridge.py:471): N webhooks durante un refresh = N snapshots extra serializados, cada uno sosteniendo el lock hasta 30s y borrando fresh otra vez (amplifica H2). Además retry cada ~2s sin backoff durante outage del upstream. Fix: single-flight por sesión (Event/future, reusar resultado en vuelo), gracia mínima post-refresh, backoff exponencial.

## Medium
- **M1 (3/3): tabla `seen` crece sin límite** — INSERT OR IGNORE por mensaje entrante (bridge.py:482/147), ningún DELETE jamás (worker sólo poda subs/rotating_keys/jobs). Retención configurable por timestamp en el cleanup del worker.
- **M2 (1/3 deepseek): worker sin aislamiento de excepciones** — el loop de delivery no tiene try/except de borde: un KeyError/TypeError/OperationalError mata la task para siempre, /health sigue 200, los jobs se acumulan y nada entrega. Fix: try/except por iteración + log + supervisor/reinicio.
- **M3 (1/3 deepseek): paginación asume short-page = fin** (inventory.py:84) — si el upstream clampa el page size (100 pedido, 50 servidos), el inventario queda truncado y marcado fresh ⇒ chats invisibles: allowed() falla, webhooks de esos chats se descartan con 204, para siempre y sin log. Fix: parar sólo en página vacía o verificar límite efectivo del upstream.
- **M4 (1/3 deepseek): fallos del upstream reportados como -32602** (bridge.py:291) — status≠200 del upstream y revocación mid-read llegan al cliente MCP como "Parámetros no válidos"; los clientes no reintentan un -32602. Distinguir -32603/dependencia y permiso.
- **M5 (1/3 deepseek): 413 tragado por el catch-all** (bridge.py:615) — POST /mcp >256KB responde HTTP 200 con -32603 en vez de 413 (hook() sí responde 413). Re-raise HTTPException antes del handler genérico + test.
- **M6 (1/3 deepseek): respuestas a notifications** (bridge.py:621) — toda notificación sin id distinta de initialized recibe error JSON-RPC; el spec MCP dice que NO se debe responder; además notifications/cancelled no funciona. Fix: rid is None + notifications/* → 202/sin body.
- **M7 (1/3 deepseek): inputSchema dice session opcional en grants multi-sesión** (bridge.py:246) pero target() lo exige ⇒ cliente válido recibe -32602 en loop. Marcar required cuando default_session sea None y haya >1 sesión.
- **M8 (1/3 glm): introspección OAuth por request sin caché** (bridge.py:578) — hasta 2s extra por cada RPC, issuer down = bridge 401/stall, y 1 introspección por lectura paginada. Cachear por hash de token hasta exp + negative-cache corta.

## Low (~12, a issues)
glm: catch-all except Exception → todo es "Dependencia no disponible" sin log (:652) · label_ids validados con strip() pero almacenados sin strip ⇒ suscripciones que nunca disparan (:236) · carrera de nonce en el consent del fixture (lab.py:236) · worker idle: 4 DELETEs + lock cada 50ms (~20 tx/s de churn) (:513) · sin test del camino 410-Gone (checks.py:380).
deepseek: unsubscribe inexistente/no-propio responde {} sin señal (:356) · challenge firmado se envía ANTES de chequear autorización del session (:377) · introspección malformada (scope null, exp string) → 500 en vez de 401 con WWW-Authenticate (:588) · `contains` busca sobre body completo pero el texto se trunca a 8000 ⇒ matches invisibles (:301) · `fromMe is not False` dropea 0-numérico y 400 en ausencia (:459).
terra: sesiones autorizadas pero con 0 chats son inutilizables — no se puede crear la suscripción future-chat antes del primer chat (:166).

## Orden de fix sugerido
H1 → H2+H3 (mismo subsystem) → M1 → M2 → M3..M8 → Lows.

## Test gaps señalados
Ningún test lee/webhookea DURANTE una ventana de refresh; sin test de concurrencia delivery vs ingesta; sin test 413; sin test de notifications; sin test 410; suite depende de asserts (desactivados con python -O).
