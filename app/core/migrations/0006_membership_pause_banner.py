"""Bandeau du site : adhésions en pause cette saison, les projets passent par le tableau des annonces.

Modifiable ou désactivable ensuite dans Espace CA › Paramètres du site. Ne remplace pas un
bandeau déjà en place.
"""

from django.core.cache import cache
from django.db import migrations

TEXT = (
    "Les adhésions sont en pause cette année. Un projet, une équipe à monter, du matériel à trouver ? "
    "Consulte et publie des annonces sur le tableau."
)


def forwards(apps, schema_editor):
    SiteSettings = apps.get_model("core", "SiteSettings")
    settings = SiteSettings.objects.filter(pk=1).first()
    if settings is None or (settings.announcement_enabled and settings.announcement_text):
        return
    settings.announcement_enabled = True
    settings.announcement_text = TEXT
    settings.announcement_link_label = "Voir les annonces"
    settings.announcement_link_url = "/annonces/"
    settings.announcement_tone = "brand"
    settings.save(
        update_fields=[
            "announcement_enabled",
            "announcement_text",
            "announcement_link_label",
            "announcement_link_url",
            "announcement_tone",
        ]
    )
    cache.delete("core:site-settings:v1")  # SITE_SETTINGS_CACHE_KEY


class Migration(migrations.Migration):
    dependencies = [("core", "0005_sitesettings_notify_noticeboard")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
