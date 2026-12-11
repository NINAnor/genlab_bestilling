from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("genlab_bestilling", "0063_analysis_instrument_files")]

    operations = [
        migrations.AddField(
            model_name="marker",
            name="qx_manager_channel",
            field=models.CharField(
                blank=True,
                choices=[
                    ("FAM", "FAM"),
                    ("HEX", "HEX"),
                    ("VIC", "VIC"),
                    ("NED", "NED"),
                    ("PET", "PET"),
                    ("SYBR", "SYBR"),
                ],
                default="",
                help_text="Fluorophore used by the QX Manager instrument file generator.",
                max_length=4,
            ),
        ),
    ]
