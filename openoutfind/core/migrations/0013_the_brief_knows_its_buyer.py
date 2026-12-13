from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("outfind_core", "0012_the_walk_starts_from_a_guess"),
    ]

    operations = [
        migrations.AddField(
            model_name="brief",
            name="buyer",
            field=models.CharField(blank=True, default="", max_length=10),
        ),
    ]
