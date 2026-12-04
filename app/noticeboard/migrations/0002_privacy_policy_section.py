"""Politique de confidentialité : ajout d'une section « Tableau des annonces et messagerie ».

Seule la section est ajoutée (avant « Tes droits »), le reste du texte validé par le CA
n'est pas modifié ; la page est marquée « à relire » pour que le CA la valide.
Sans effet si la page n'existe pas ou contient déjà la section.
"""

from django.db import migrations

TITLE = "## Tableau des annonces et messagerie"
SECTION = f"""{TITLE}

- **Annonces** : quand tu publies une annonce (depuis le site ou le formulaire de contact), son texte est public. Seuls ton prénom et l'initiale de ton nom sont affichés ; ton e-mail et ton téléphone ne sont montrés qu'aux membres connecté·es, et seulement si tu le choisis. Base légale : ton **consentement** (tu confirmes chaque publication).
- **Réponses aux annonces** : elles sont publiques, avec les mêmes règles d'affichage.
- **Messages privés** : ils ne sont lisibles que par les deux personnes de la conversation. Le CA n'y a pas accès, sauf pour un message qui lui est signalé.
- **Anciens messages envoyés à l'association** : ils ne sont jamais publiés sans ton accord explicite (lien de confirmation envoyé par e-mail) ; sans réponse, le brouillon est effacé au bout de 30 jours.
- **Durées** : une annonce reste en ligne 90 jours (prolongeable), puis est archivée ; tu peux la supprimer à tout moment, tout comme tes réponses et tes messages. Une annonce jamais confirmée est effacée au bout de 30 jours.

"""


def forwards(apps, schema_editor):
    Page = apps.get_model("core", "Page")
    page = Page.objects.filter(slug="confidentialite").first()
    if page is None or TITLE in page.body:
        return
    marker = "## Tes droits"
    if marker in page.body:
        page.body = page.body.replace(marker, SECTION + marker, 1)
    else:
        page.body = page.body.rstrip() + "\n\n" + SECTION.rstrip() + "\n"
    page.needs_review = True
    page.save()


class Migration(migrations.Migration):
    dependencies = [
        ("noticeboard", "0001_initial"),
        ("core", "0005_sitesettings_notify_noticeboard"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
