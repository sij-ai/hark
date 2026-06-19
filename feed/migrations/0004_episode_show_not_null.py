"""Enforce NOT NULL on Episode.show after the data migration backfilled it."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("feed", "0003_default_show_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="episode",
            name="show",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="episodes",
                to="feed.show",
            ),
        ),
    ]
