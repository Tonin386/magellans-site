"""Ce que le tableau des annonces montre des personnes (règles centralisées).

- nom public : « Prénom N. » (organisations : leur nom), jamais le nom complet ;
- e-mail et téléphone : seulement si la personne l'a choisi pour cette annonce ou
  cette réponse, et seulement aux membres connecté·es (pas aux visiteurs ni aux robots) ;
- jamais de photo de profil.
"""

import re

PHONE_RE = re.compile(r"(?:(?:\+|00)33[\s.-]?|0)[1-9](?:[\s.-]?\d{2}){4}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def public_name(person, fallback="Membre Magellans"):
    if person is None:
        return fallback
    if person.is_organisation and person.organisation_name:
        return person.organisation_name
    first = person.clean_first_name
    last = person.clean_last_name
    if first and last:
        return f"{first} {last[0].upper()}."
    return first or (f"{last[0].upper()}." if last else fallback)


def member_public_name(member, fallback="Membre Magellans"):
    return public_name(getattr(member, "person", None), fallback) if member else "Compte supprimé"


def pending_public_name(full_name):
    """Nom public à partir d'un nom saisi librement (« Camille Dupont » → « Camille D. »)."""
    parts = (full_name or "").split()
    if not parts:
        return "Anonyme"
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0].upper()}."


def split_name(full_name):
    parts = (full_name or "").split()
    if not parts:
        return "", ""
    return parts[0][:30], " ".join(parts[1:])[:30]


def contact_details(person, viewer):
    """Coordonnées affichables, ou ``None`` si le visiteur n'est pas connecté."""
    if person is None or not getattr(viewer, "is_authenticated", False):
        return None
    return {"email": person.contact_email, "phone": person.phone_display}


def mask_contact_details(text):
    """Masque les e-mails et numéros de téléphone d'un texte (reprise des anciens e-mails)."""
    text = EMAIL_RE.sub("[e-mail masqué]", text or "")
    return PHONE_RE.sub("[téléphone masqué]", text)
