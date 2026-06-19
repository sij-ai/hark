"""Data migration: create the Default Show and assign existing episodes to it.

Runs after the (nullable) Episode.show column exists (0002) and before it is
made NOT NULL (0004), so pre-existing episodes are preserved rather than
dropped or orphaned.
"""

from __future__ import annotations

from django.db import migrations

DEFAULT_SLUG = "default"
DEFAULT_TITLE = "Default Show"


def create_default_show(apps, schema_editor):
    Show = apps.get_model("feed", "Show")
    Episode = apps.get_model("feed", "Episode")

    # generate_show_token() default isn't applied via the historical model, so
    # set the token explicitly here.
    import secrets

    show, _created = Show.objects.get_or_create(
        slug=DEFAULT_SLUG,
        defaults={
            "title": DEFAULT_TITLE,
            "description": "Auto-created default show for legacy episodes.",
            "secure_token": secrets.token_urlsafe(24),
        },
    )

    Episode.objects.filter(show__isnull=True).update(show=show)


def remove_default_show(apps, schema_editor):
    """Reverse: detach episodes from the default show, then delete it.

    Detaching first keeps the reverse migration from cascade-deleting episodes.
    """
    Show = apps.get_model("feed", "Show")
    Episode = apps.get_model("feed", "Episode")

    show = Show.objects.filter(slug=DEFAULT_SLUG).first()
    if show is not None:
        Episode.objects.filter(show=show).update(show=None)
        show.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("feed", "0002_show_episode_show_source_sourceitem"),
    ]

    operations = [
        migrations.RunPython(create_default_show, remove_default_show),
    ]
