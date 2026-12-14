"""Per-session consent over metadata the user is allowed to see."""

from html import escape

CONSENT_COPY = {
    "en": {
        "title": "Authorize synthetic-client",
        "intro": "Choose the sessions this client can access as Alice.",
        "submit": "Authorize selection",
        "session": "Authorize {session}",
        "all": "All permitted chats (current and future)",
        "criteria": "Or choose any combination of the criteria below.",
        "chats": "Individual chats",
        "labels": "Labels (any selected label)",
        "prefix": "Chat name begins with (one prefix per line)",
        "error": "Select at least one valid criterion per session. Go back to update your selection.",
    },
    "es": {
        "title": "Autorizar synthetic-client",
        "intro": "Elige las sesiones que podrá consultar como Alice.",
        "submit": "Autorizar selección",
        "session": "Autorizar {session}",
        "all": "Todos los chats permitidos (actuales y futuros)",
        "criteria": "O elige cualquier combinación de los siguientes criterios.",
        "chats": "Chats concretos",
        "labels": "Etiquetas (cualquiera de las marcadas)",
        "prefix": "El nombre comienza por (un prefijo por línea)",
        "error": "Selecciona al menos un criterio válido por sesión. Vuelve a la página anterior para corregir la selección.",
    },
}


def consent_language(accept_language):
    """Choose the highest-priority supported browser language, defaulting to English."""
    best, best_quality = "en", 0.0
    for value in accept_language.split(","):
        language, *parameters = value.split(";")
        language = language.strip().lower().split("-", 1)[0]
        if language not in CONSENT_COPY:
            continue
        quality = 1.0
        for parameter in parameters:
            key, _, raw = parameter.strip().partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(raw)
                except ValueError:
                    quality = 0.0
                break
        if best_quality < quality <= 1.0:
            best, best_quality = language, quality
    return best


def consent_document(language, title, body):
    return (
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title></head><body>{body}</body></html>"
    )


def catalog(db, user, session):
    chats = dict(
        db.execute(
            "SELECT chat,title FROM eligible WHERE user=? AND session=? ORDER BY title",
            (user, session),
        )
    )
    labels = dict(
        db.execute(
            """SELECT DISTINCT l.id,l.name FROM tags l JOIN eligible g USING(session,chat)
                                WHERE g.user=? AND l.session=?
               UNION SELECT l.id,l.name FROM inventory_labels l JOIN session_access a USING(session)
               JOIN fresh_sessions f USING(session) WHERE a.user=? AND l.session=? AND inventory_fresh(f.session,f.until)
               ORDER BY 2""",
            (user, session, user, session),
        )
    )
    return chats, labels


def fieldset(db, user, session, copy):
    chats, labels = catalog(db, user, session)
    s = escape(session, quote=True)

    def boxes(field, options):
        return "".join(
            f'<label><input type="checkbox" name="{field}:{s}" value="{escape(k,quote=True)}">{escape(v)} (<code>{escape(k)}</code>)</label><br>'
            for k, v in options.items()
        )

    session_label = copy["session"].format(session=s)
    return f"""<fieldset><legend><label><input type="checkbox" name="session" value="{s}">{session_label}</label></legend>
    <label><input type="checkbox" name="all:{s}" value="yes">{copy["all"]}</label>
    <p>{copy["criteria"]}</p>
    <strong>{copy["chats"]}</strong><br>{boxes("chat", chats)}
    <strong>{copy["labels"]}</strong><br>{boxes("label", labels)}
    <label>{copy["prefix"]}<br><textarea name="prefix:{s}" placeholder="Opp&#10;PCC"></textarea></label></fieldset>"""


def parse_rules(db, user, session, form):
    chats, labels = catalog(db, user, session)
    ids = set(form.getlist("chat:" + session))
    tags = set(form.getlist("label:" + session))
    prefixes = {
        line.strip().casefold()
        for line in form.get("prefix:" + session, "").splitlines()
        if line.strip()
    }
    if (
        not ids <= chats.keys()
        or not tags <= labels.keys()
        or len(prefixes) > 32
        or any(len(p) > 100 for p in prefixes)
    ):
        raise ValueError()
    rules = (
        [("chat", i) for i in ids]
        + [("label", i) for i in tags]
        + [("prefix", p) for p in prefixes]
    )
    if form.get("all:" + session) == "yes":
        return [("all", "")]
    if not rules:
        raise ValueError()
    return rules
