"""Per-session consent over metadata the user is allowed to see."""

from html import escape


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
               JOIN fresh_sessions f USING(session) WHERE a.user=? AND l.session=? AND f.until>unixepoch('now')
               ORDER BY 2""",
            (user, session, user, session),
        )
    )
    return chats, labels


def fieldset(db, user, session):
    chats, labels = catalog(db, user, session)
    s = escape(session, quote=True)

    def boxes(field, options):
        return "".join(
            f'<label><input type="checkbox" name="{field}:{s}" value="{escape(k,quote=True)}">{escape(v)} (<code>{escape(k)}</code>)</label><br>'
            for k, v in options.items()
        )

    return f"""<fieldset><legend><label><input type="checkbox" name="session" value="{s}">Autorizar {s}</label></legend>
    <label><input type="checkbox" name="all:{s}" value="yes">Todos los chats permitidos (actuales y futuros)</label>
    <p>O elige cualquier combinación de los siguientes criterios.</p>
    <strong>Chats concretos</strong><br>{boxes("chat",chats)}
    <strong>Etiquetas (cualquiera de las marcadas)</strong><br>{boxes("label",labels)}
    <label>El nombre comienza por (un prefijo por línea)<br><textarea name="prefix:{s}" placeholder="Opp&#10;PCC"></textarea></label></fieldset>"""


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
