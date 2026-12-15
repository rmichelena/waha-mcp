# Multireview r1 — rmichelena/waha-mcp PR #3 (head 1f2c0299 vs 2c43996b)
"Add staging and exact WAHA reads for Dot and Hermes". Panel 3/3 (terra 2, glm 8, deepseek 11 = 21 crudos; sin sustituciones). Terra entregó hallazgos reales esta ronda (sin el patrón de salida vacía de PR #1).

## Veredicto: 0 Critical · 0 High · 6 Medium · ~11 Low — GO (criterio de merge: sólo bloquean C/H)

**Nota sobre el H reportado**: terra reportó 1 High (quote_plus sobre credenciales Basic en staging.py:106). Verificación del consolidador: RFC 6749 §2.3.1 **exige** urlencode del client_id/secret antes de Basic — el código es RFC-compliant y deepseek lo confirmó así. Sin embargo, issuers reales divergen (algunos comparan crudo, sin decodificar), así que se degrada a Medium: verificar contra el issuer real durante el staging de este PR. Un secreto tipo `a+b/c=` con issuer no-compliant rompería toda la auth de staging.

## Medium
- **M1 (2/3 terra+glm; deepseek disputa):** `quote_plus` en credenciales Basic de introspección (staging.py:106) — RFC-correcto pero engine-sensitive; validar con el issuer real de staging antes de confiar en el modo. Si el issuer espera crudo, toda la auth staging falla con 503.
- **M2 (2/3 glm+deepseek):** subscription ID incluye la callback URL provista por el cliente (bridge.py:528) ⇒ re-subscribe con URL distinta crea sub duplicada (la vieja sigue entregando hasta TTL 3600s) y unsubscribe con URL ligeramente distinta (trailing slash, puerto explícito) no borra nada pero devuelve `{}` éxito. Fix: ID independiente de la URL (o borrar por owner/session/selector) + reportar not_found si rowcount=0.
- **M3 (glm):** restart en staging borra grants/consents/rules/session_access pero NO subs/jobs/seen/rotating_keys (bridge.py:247) — subs del run anterior sobreviven y pueden entregar al callback viejo tras un cambio de config (chat/subject). Fix: ampliar el wipe o filtrar por digest de config.
- **M4 (2/3 glm+deepseek):** todo el path de staging (Staging.from_env, allows_callback, DNS pinning, dispatch por puerto 8710/8715, auth staging) sin cobertura de tests — checks.py sólo ejercita lab mode. Es justo el código security-critical nuevo. Fix: tests con `Staging(...)` directo contra fixtures loopback.
- **M5 (deepseek):** en staging, 4xx de introspección ⇒ 503 sin negative-cache ni backoff (bridge.py:839) — un client_secret mal rotado genera una llamada al issuer real por cada retry del cliente, indefinidamente, con diagnóstico confuso. Fix: armar issuer_retry_at + log del error del issuer, distinguir credencial de bridge vs token rechazado.
- **M6 (terra; deepseek Low hermano):** callback entrega sólo dial a `addresses[0]` sin fallback de familia (staging_callback.py:27) — AAAA primero + contenedor sin IPv6 ⇒ callback permanentemente roto pese a tener A alcanzable; además el guard `is_global` sobre TODAS las respuestas rechaza dual-stack legítimo. Fix: filtrar a globales e intentar cada sockaddr en orden.

## Low (~11)
- Origin `https://chatgpt.com` hardcodeado en todos los modos (2/3, bridge.py:915) — hacerlo configurable o limitar a staging.
- Timeout de callback se reporta como `challenge_failed`, nunca `timeout` (2/3, staging_callback.py:53 + bridge.py:574) — el tipo de excepción no llega a `TimeoutException`.
- Resolver DNS sin timeout en `asyncio.to_thread` puede colgar threads (glm).
- `WAHA_MCP_URL` acepta query string, inconsistente con la validación de los otros endpoints (glm, staging.py:70).
- Allowlist de callbacks por host+puerto global, no por cliente ni por URL exacta; contradice el claim del runbook de "callback del cliente" (deepseek, staging.py:57).
- `get_message`: whitelist de IDs rechaza `=` de IDs base64 y comparación cruda falla si el engine serializa `id` como objeto (deepseek, bridge.py:454/476) — normalizar como hace `inventory.chat_id()`.
- `get_message` devuelve "not found" como error JSON-RPC en vez de `isError: true`; varios clientes MCP abortan el turno (deepseek, bridge.py:468).
- `get_message` no pasa `_data=False` (contrato README vs `read()`; glm, bridge.py:466).
- `scope["server"][1]` sin guard de None — ASGI lo permite (deepseek, staging.py:137).
- Compose: ambos listeners alcanzan ambas redes; el aislamiento del webhook depende sólo del HMAC (deepseek, compose.yaml:12).
- Runbook/docs: revisar que el issuer real decode las credenciales (consecuencia de M1).

## Orden de fix sugerido
M1 (validar issuer real) → M2 (unsubscribe/duplicadas) → M5 (negative-cache 4xx staging) → M3 (wipe completo) → M6 (fallback DNS) → M4 (tests) → Lows.

## Lo que está bien
`get_message` liga el messageId al chat autorizado antes de llamar upstream, re-chequea `allowed()` tras leer y proyecta sin `_data`. El gating de auth staging (iss/aud/scope/allowlist de sub+client, grant_id forzado) y el DNS-pin + verificación de nombre TLS del callback están bien diseñados. Deepseek verificó los contratos contra el código de WAHA pineado (985aa2de) sin desviaciones.
