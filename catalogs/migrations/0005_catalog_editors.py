from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalogs", "0004_catalog_bitrix_responsible_id"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="catalog",
            name="editors",
            field=models.ManyToManyField(
                blank=True,
                related_name="editable_catalogs",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
