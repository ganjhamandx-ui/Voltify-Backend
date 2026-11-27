from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('consumos', '0014_retencion_artefactos_90_dias')]

    operations = [
        migrations.CreateModel(
            name='EstimacionTarifaria',
            fields=[
                ('id', models.AutoField(primary_key=True, serialize=False)),
                ('fecha', models.DateTimeField(auto_now_add=True)),
                ('resultado', models.JSONField()),
                ('usuario', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to='consumos.usuario',
                )),
            ],
        ),
    ]
