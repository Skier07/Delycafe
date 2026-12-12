from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('orders', '0017_checkout_idempotency')]
    operations = [
        migrations.AddField(
            model_name='order', name='birthday_year',
            field=models.PositiveSmallIntegerField(null=True, editable=False),
        ),
        migrations.AddField(
            model_name='orderitem', name='birthday_unit_price',
            field=models.PositiveIntegerField(null=True, editable=False),
        ),
    ]
