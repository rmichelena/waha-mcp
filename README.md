# waha-mcp

Un servicio ASGI atiende `POST /mcp` y `POST /waha` en el puerto 8710. Su cliente MCP consulta mensajes y sincroniza el inventario mediante herramientas de lectura del MCP oficial de WAHA. La aplicación de laboratorio incorpora tres dependencias simuladas en otros puertos de loopback. Todos los mensajes, permisos y secretos son sintéticos.

## Ejecutar y comprobar

En Linux con Python 3.12, OpenSSL con soporte para `-addext`, y los puertos locales 8710 a 8713 libres, clone este repositorio y ejecute desde la carpeta `waha-mcp`:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python lab.py --test
```

La instalación descarga las dependencias fijadas. La prueba posterior usa exclusivamente conexiones locales y tarda unos segundos. Un resultado correcto termina con ocho líneas `OK` y código de salida cero. Ejecútela con el intérprete normal (sin `-O`, que desactiva las aserciones). El SDK puede emitir una advertencia de Pydantic acerca de la anotación `lifespan` del simulador.

Para mantener el laboratorio en marcha, ejecute `python lab.py`. Desde otra terminal, `curl -s http://127.0.0.1:8710/.well-known/oauth-protected-resource/mcp` devuelve los metadatos del recurso. Detenga el laboratorio antes de lanzar la prueba automática. El cliente preinscrito se llama `synthetic-client` y su URI de retorno es `http://127.0.0.1:8714/return`. La prueba intercepta la redirección, verifica el estado y canjea el código. Las claves aleatorias y el certificado local se generan en cada ejecución.

## Qué se puede consultar

El titular sintético `alice` tiene permisos para `synthetic@g.us` en las sesiones `demo` y `soporte`. La pantalla de consentimiento muestra las sesiones autorizables y permite marcar una o varias. Cada consentimiento queda ligado a titular, cliente OAuth y un ID de concesión independiente. El token referencia esa concesión. El puente resuelve el permiso en SQLite antes de invocar WAHA. La herramienta `messages_page` recibe `session`, `chat_id`, `offset` (0–10000), `limit` (1–50, predeterminado 20) y, opcionalmente, `contains` (hasta 120 caracteres). Filtra la página recuperada y devuelve el siguiente desplazamiento de la página de origen, incluso si el filtro no encuentra coincidencias. Una página completa puede requerir una última consulta vacía. Se devuelven ID, fecha y hasta 8000 caracteres del texto por mensaje. El contenido de terceros se presenta como dato no confiable.

El puente conserva la clave API en el cliente de servidor. Fija `downloadMedia=false` y `_data=false`, y descarta cualquier campo extra de la respuesta. El cliente externo carece de parámetros para elegir una sesión ajena a su concesión, el nombre de una herramienta upstream o una operación sobre mensajes. El proveedor de laboratorio usa los handlers OAuth del SDK MCP para cliente preinscrito, código de autorización, PKCE S256 y código de un solo uso. El puente consulta el token y comprueba emisor, audiencia, vencimiento, sujeto y alcance en cada llamada MCP.

## Clave del puente y selección de sesiones

Dot recibe un token OAuth para el recurso MCP. El puente usa su propia clave para hablar con WAHA. En una instalación podría inyectarse mediante una variable de entorno privada (por ejemplo, desde un archivo .env de acceso restringido) o un gestor de secretos. El laboratorio genera la clave en memoria en cada arranque y no lee archivos .env ni credenciales externas.

Al autorizar, el usuario puede marcar una o varias sesiones en la misma pantalla. La solicitud MCP especifica el campo `session` cuando la concesión cubre más de una sesión accesible. Si solo tiene una, puede omitirlo. Los esquemas de herramientas y eventos enumeran las sesiones disponibles para ese token. La lista de chats sigue siendo independiente para cada sesión. Ejemplo de argumentos para `messages_page` o para suscribirse a `message.created`:

```json
{"session":"soporte","chat_id":"synthetic@g.us"}
```

Dos autorizaciones del mismo cliente pueden coexistir en el puente. Cada una mantiene sus permisos y sus suscripciones. Se ha probado con un cliente de laboratorio que mantiene ambos tokens, sin asumir que la interfaz de Dot almacene varias conexiones al mismo servidor. Una conexión multisesión evita esa dependencia. La tabla de consentimientos representa autorizaciones duraderas para eventos y se cruza con los permisos actuales antes de entregar. El vencimiento de un token de acceso impide nuevas llamadas con ese token. En producción, la desconexión o revocación del consentimiento en el proveedor debe eliminar su concesión en el puente.

## Elegir chats al autorizar

Cada sesión tiene su propio panel de consentimiento. Primero marca la sesión y luego selecciona **Todos los chats permitidos**, chats concretos, etiquetas o prefijos del nombre (uno por línea). Todos los controles comienzan sin selección. Una sesión marcada sin criterios se rechaza. «Todos» incluye los chats actuales y futuros que el titular tenga permitidos en esa sesión. Al marcarlo, prevalece sobre los demás criterios.

Los demás filtros se combinan por unión. Elegir dos etiquetas permite un chat con cualquiera de ellas; las etiquetas se guardan por ID dentro de su sesión. Los chats concretos se guardan por ID y siguen autorizados si se renombran. El filtro de texto compara el comienzo literal del nombre sin distinguir mayúsculas y minúsculas. Para proyectos, introduce `Opp` y `PCC` en dos líneas. No se busca en el cuerpo de los mensajes. Se puede seguir un chat concreto o un filtro dinámico dentro de la selección autorizada.

### Sincronización del inventario

El puente consulta por sesión `chats-list` (páginas de 100), `labels-get-all` y `labels-get-chats-by-label`. Reemplaza los chats, nombres, etiquetas y asociaciones en una transacción SQLite. La sincronización respeta los permisos por chat o sesión que administra el servidor. En el laboratorio Alice tiene permisos de sesión sobre dos cuentas sintéticas. Los clientes externos solo ven su selección OAuth.

Hay una carga inicial y una reconciliación cada 60 segundos. Los webhooks firmados `label.upsert`, `label.deleted`, `label.chat.added`, `label.chat.deleted` y los de grupos `group.v2.update/join/leave` adelantan la actualización. Un mensaje de un chat desconocido también dispara una consulta del inventario. Un cambio sin webhook se refleja en la siguiente reconciliación correcta. Durante una actualización o un fallo de inventario se bloquea la consulta de esa sesión y las entregas pendientes esperan su recuperación o expiración. El webhook devuelve 503 si necesita actualizar y WAHA falla.

El laboratorio apunta exclusivamente al simulador local. Las pruebas cambian el estado del WAHA simulado, fuerzan paginación, ejercitan altas, bajas y cambios de nombre o etiqueta, y provocan un fallo parcial seguido de recuperación automática. Para producción queda validar los formatos del motor elegido, su soporte para etiquetas y los límites de escala (30 segundos por carga, menos de 10 000 chats por sesión). [Etiquetas y eventos de WAHA](https://waha.devlike.pro/docs/how-to/labels/).


## Suscribirse al filtro completo

En `events/subscribe` para `message.created`, usa uno de estos objetos en `arguments`. El resto de la solicitud y el ciclo de renovación y baja son comunes.

| Qué seguir | Argumentos |
|---|---|
| Toda la selección OAuth, incluidas etiquetas y prefijos | `{"session":"demo","authorized_selection":true}` |
| Proyectos por nombre | `{"session":"demo","prefixes":["Opp","PCC"]}` |
| Chats con cualquiera de dos etiquetas | `{"session":"demo","label_ids":["l1","l2"]}` |
| Cualquiera de los prefijos o etiquetas | `{"session":"demo","prefixes":["Opp","PCC"],"label_ids":["l1"]}` |

Los ID de etiquetas del ejemplo pertenecen al catálogo sintético de esa sesión. Una suscripción evalúa el catálogo vigente para cada mensaje entrante y otra vez antes de cada entrega. Un chat nuevo puede entrar en una suscripción existente cuando figure en el catálogo y cumpla el filtro. Un cambio de nombre o etiqueta puede añadirlo o excluirlo. La coincidencia se intersecta siempre con la autorización del titular. Cambiar etiquetas o crear un chat por sí solo no genera un evento de mensaje ni reproduce el historial. El modo de selección completa también sirve cuando el usuario eligió todos los chats o una lista de chats concretos en OAuth.

## Ciclo de una suscripción

1. `initialize` negocia Streamable HTTP con respuestas JSON sin estado, versión 2025-03-26. `events/list` describe `message.created`, sus filtros de sesión y chat y el esquema de datos.
2. `events/subscribe` comprueba permiso, secreto y destino. El laboratorio admite exactamente `https://127.0.0.1:8713/events`, con certificado verificado y redirecciones desactivadas. Envía un desafío aleatorio firmado y comprueba el eco. La verificación queda en caché durante 60 segundos por suscripción y clave.
3. El ID depende de concesión OAuth, destino, evento, sesión y chat. Renovar actualiza la misma fila y concede otra hora. `refreshBefore` indica la caducidad y `cursor: null` indica que no se ofrece reproducción histórica. La baja usa los mismos argumentos y destino, es idempotente y cancela entregas pendientes.
4. El webhook verifica `X-Webhook-Hmac` SHA-512 sobre los bytes originales y exige el algoritmo declarado. Solo admite eventos entrantes `message` de las sesiones configuradas. El trabajador encola únicamente IDs de sesión, chat y mensaje con la fecha del mensaje. La deduplicación de origen y el encolado comparten una transacción.
5. Antes de **cada** intento se comprueban titular, permiso y caducidad. El callback recibe el sobre MCP Events firmado con Standard Webhooks. El ID es estable entre intentos. Se reintentan fallos de transporte, 408, 429 y 5xx, con esperas de 1 y 2 segundos y un máximo de tres intentos. Un 410 retira la suscripción. Un 413 descarta la entrega. El receptor deduplica por ID ante una respuesta perdida.

## Cobertura verificada

`checks.py` utiliza el cliente oficial Python MCP para inicialización, catálogo y lectura, y HTTP JSON-RPC para los métodos de eventos. Valida el desafío OAuth 401, PKCE incorrecto, reutilización del código, token inválido, paginación y proyección, acceso denegado, desafío de callback con clave incorrecta, destino no admitido, firma entrante incorrecta, filtro por chat, reintento tras 503, duplicado de WAHA, renovación, baja repetida, vencimiento y revocación entre intentos. El receptor comprueba firma, antigüedad, ID y campos del evento.

## Fuentes y licencia

- Referencia de WAHA Core en la rama `core`, commit `985aa2de9cadd2eb9320418b669da98ed69fba30`. El controlador monta `/mcp`; el servicio construye su transporte y registra las herramientas. La herramienta `chats-get-messages` recibe sesión, chat y paginación y devuelve un bloque de texto JSON con `status` y `response`. El puente consume ese contrato por MCP. El simulador reproduce esa operación y las tres herramientas de inventario. [Servidor MCP](https://github.com/devlikeapro/waha/tree/985aa2de9cadd2eb9320418b669da98ed69fba30/src/apps/mcp) · [Herramienta oficial](https://github.com/devlikeapro/waha/blob/985aa2de9cadd2eb9320418b669da98ed69fba30/src/apps/mcp/tools/chats.tools.ts) · [Licencia Apache 2.0](https://github.com/devlikeapro/waha/blob/985aa2de9cadd2eb9320418b669da98ed69fba30/LICENSE).
- El ZIP distribuye el código original del prototipo bajo Apache 2.0 y contiene su texto en `LICENSE`. WAHA permanece como dependencia de protocolo. Las dependencias Python se instalan con sus propias licencias.
- [Configuración del MCP oficial](https://waha.devlike.pro/docs/apps/mcp/) · [HMAC de webhooks WAHA](https://waha.devlike.pro/docs/how-to/events/#hmac-authentication) · [OAuth de ChatGPT](https://developers.openai.com/apps-sdk/build/auth/) · [MCP Events y entrega firmada](https://developers.openai.com/plugins/build/mcp-events).

## Antes de una prueba de producción

La prueba verifica compatibilidad local con el contrato documentado. Quedan pendientes una prueba con el binario WAHA fijado y la integración con un cliente ChatGPT/Dot real. El OAuth de laboratorio autentica de forma automática al titular sintético. Para uso real se necesita un proveedor de identidad con consentimiento, gestión de desconexiones y revocaciones, autenticación de la introspección, HTTPS público y el registro del cliente con sus URI oficiales.

El destino HTTPS de loopback es una excepción exclusiva del laboratorio. Una integración real debe fijar los destinos autorizados por el proyecto, validar la resolución pública en cada conexión, conectar a la dirección validada conservando SNI y mantener bloqueadas las redirecciones. La clave de WAHA debe estar limitada a lectura en la sesión prevista. La lista de chats se debe alimentar de permisos administrados por titular y sesión.

SQLite mantiene suscripciones, deduplicación y cola en disco durante la ejecución. El lanzador elimina su directorio temporal al cerrar. Para operación continua hacen falta almacenamiento duradero, cifrado de las claves de firma, políticas de retención de IDs, cuotas, supervisión y coordinación si se usan varios procesos. Este trabajador serializa entrega y baja en un proceso. Un receptor debe conservar la idempotencia ante el fallo entre aceptar un callback y registrar su acuse. El laboratorio no ejecuta acciones ante un mensaje recibido.
