from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalogs", "0003_importjob"),
    ]

    operations = [
        migrations.AddField(
            model_name="catalog",
            name="bitrix_responsible_id",
            field=models.BigIntegerField(blank=True, null=True),
        ),
    ]
