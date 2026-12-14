# Multireview r3 — rmichelena/waha-mcp PR #1 (head e4779dd831 vs 9cac4a345d)
Panel 3/3: glm (8), deepseek (8), glm-flash (8; reemplazo del slot terra — terra volvió a fallar con salida vacía, Opus sin auth, Grok timeout). 24 findings crudos.

## Veredicto: 1 High · 4 Medium · ~14 Low — NO-GO

## Fix verification r2 (verificado en código sobre e4779dd831)
- **M2-r2 (401 vs 503) FIXED** — `principal()` ahora distingue: outage del issuer ⇒ `HTTPException 503` con `Retry-After`; 401 sólo para rechazo definitivo (bridge.py:663-683). Residual nuevo: ver H1.
- **M3-r2 (snapshot stale en metadata webhooks) FIXED** — `metadata_changed()` invalida y descarta la snapshot in-flight, luego refresca (inventory.py:124-131). Residual: ver M1/M2.
- **M4-r2 (índices del poll) FIXED** — `jobs_due` y `jobs_sub` creados en la migración (bridge.py:174-175). El busy-poll 20Hz con UDF persiste como Low.
- **M1-r2 (single-flight token-spray) sin fix** — sigue sin single-flight ni tope de concurrencia (re-flaggeado Low; el breaker 503 mitiga parcialmente).
- **M5-r2 (retry budget 3-4s) sin fix** — y el crash-restart lo agrava (ver M4).

## High
- **H1 (deepseek): cualquier respuesta no-2xx de introspección —incluidos 4xx— dispara el breaker global silencioso de 503** (bridge.py:681) — `raise_for_status()` lanza para 4xx y 5xx por igual; un 400/404 del endpoint (config wrong, issuer migrado) arma `issuer_retry_at` y devuelve 503 a TODOS los principals, sin log ni distinción. Fix: sólo 5xx/429/transport arman el breaker; 4xx ⇒ 401 definitive (token rejected) + log del status.

## Medium
- **M1 (2/3 glm+deepseek): metadata_changed espera inline la snapshot in-flight sin cota ⇒ hold del webhook ~60s+ y posible livelock** (inventory.py:125) — el fix r2 corre el refresh inline dentro del handler; el webhook queda bloqueado hasta que la snapshot del run() termine (~20s) y luego corre OTRA snapshot completa. Con metadata events en ráfaga se encola en cadena. Fix: await con timeout + refresh diferido (schedule, no inline), o responder 202/503 y refrescar en background.
- **M2 (glmflash): path unknown-chat 503 sin cota: cada reintento de webhook de un chat permanentemente ausente dispara snapshot completa** (bridge.py:527) — WAHA reintentando cada N s sobre un chat borrado produce snapshot storm; el grace de unknown sólo acota dentro de la ventana. Fix: cachear negativo por chat tras refresh exitoso, o backoff por sesión.
- **M3 (deepseek+glmflash 2/3): crash-restart del lease de entrega escapa el presupuesto de 3 intentos y suelta warnings sintéticos "status 403"** (bridge.py:622/651) — `attempts` persistido antes del POST; tras crash/restart el reintento parte con attempts=3 ⇒ DELETE sin entregar, y el sentinel `status=403` confunde con rechazo real del receiver. Fix: persistir attempts después del POST (o marcar in-flight con lease timestamp), y usar un status interno (p.ej. 0) para descartes locales.
- **M4 (glm): jobs acumulan sin cota durante invalidación prolongada de sesión y explotan en burst al recuperar** (bridge.py:571) — sin cap ni coalescing por sub; sesiones inválidas por horas (outage WAHA) encolan cada mensaje dedupeado; al volver, el burst puede golpear al receiver. Fix: cap por sub + política de drop oldest/alerta.

## Low (~14, a issues)
- Header checks (403/415/406) antes de auth 401+WWW-Authenticate — 3/3 convergente de nuevo (bridge.py:727).
- `contains` ahora matchea contra el body truncado a 8000 chars: matches más allá del truncamiento se omiten silenciosamente (2/3, bridge.py:341) — decidir si es aceptado y documentar.
- Sin single-flight ni reuso de conexión en introspección; thundering herd cada 5s (deepseek).
- Breaker sin jitter ni escalado ⇒ stampede sincronizado al expirar (glm).
- Metadata webhook puede escapar 500 sin mapear a 503/204 (deepseek+glmflash, bridge.py:499) — el await cae dentro del try que devuelve 400, confundiendo errores transitorios de inventario con errores de cliente.
- Busy-poll 20Hz + UDF por fila (re-flag post-M4-fix, glm+deepseek).
- Delivery in-flight puede completar para sesión ya suspendida por metadata change (glm, bridge.py:593).
- README retry guidance + non-2xx no transitorios ⇒ loops de poison-message (glmflash).
- Tests: TTL de 5s del cache no ejercitado (glmflash), -32001 sin pin, 4xx bodies y migración de `seen` sin cobertura (deepseek), fixture cap de páginas a 2 filas (glm), 410 test frágil dependiente del título "Archivado" (glmflash).

## Orden de fix sugerido
H1 (4xx ≠ breaker) → M1 (metadata inline wait acotado) → M3 (attempts post-POST) → M2 (unknown-chat backoff/neg-cache) → M4 (cap jobs) → Lows.
