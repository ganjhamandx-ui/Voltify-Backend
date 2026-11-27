from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('consumos', '0015_estimacion_tarifaria')]
    operations = [
        migrations.AddField(
            model_name='usuario', name='condiciones_tarifarias',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
