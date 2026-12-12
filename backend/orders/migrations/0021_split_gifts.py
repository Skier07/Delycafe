from django.db import migrations, models


GROUPS = (('Супы', 'soups'), ('Салаты', 'salads'), ('Напитки', 'drinks'))


def move_lunch(apps, schema_editor):
    db = schema_editor.connection.alias
    offers = apps.get_model('orders', 'MenuOffer').objects.using(db)
    combos = apps.get_model('orders', 'Combo').objects.using(db)
    slots = apps.get_model('orders', 'ComboSlot').objects.using(db)
    for offer in offers.all():
        groups = [(label, list(getattr(offer, field).values_list('pk', flat=True)))
                  for label, field in GROUPS]
        if not offer.combo_enabled and not any(ids for _, ids in groups) and offer.title == 'Обед на выбор':
            continue
        combo = combos.create(legacy_lunch_id=offer.pk, title=offer.title,
                              percent=offer.percent, enabled=offer.combo_enabled)
        for label, ids in groups:
            slots.create(combo=combo, label=label).products.set(ids)


def restore_lunch(apps, schema_editor):
    db = schema_editor.connection.alias
    offers = apps.get_model('orders', 'MenuOffer').objects.using(db)
    combos = apps.get_model('orders', 'Combo').objects.using(db)
    for combo in combos.filter(legacy_lunch_id__isnull=False):
        slots = list(combo.slots.order_by('pk'))
        if [s.label for s in slots] != [label for label, _ in GROUPS]:
            continue
        offer = offers.filter(pk=combo.legacy_lunch_id).first()
        if not offer:
            continue
        offer.title, offer.percent, offer.combo_enabled = combo.title, combo.percent, combo.enabled
        offer.save(using=db)
        for slot, (_, field) in zip(slots, GROUPS):
            getattr(offer, field).set(list(slot.products.values_list('pk', flat=True)))
        combo.delete(using=db)


class Migration(migrations.Migration):
    dependencies = [('orders', '0020_combo_builder')]
    operations = [
        migrations.AddField(
            model_name='combo', name='legacy_lunch_id',
            field=models.PositiveBigIntegerField(null=True, unique=True, editable=False),
        ),
        migrations.RunPython(move_lunch, restore_lunch),
        migrations.AlterModelOptions(
            name='menuoffer', options={'verbose_name': 'подарок', 'verbose_name_plural': 'Подарки'},
        ),
        *[migrations.RemoveField(model_name='menuoffer', name=field)
          for field in ('soups', 'salads', 'drinks', 'combo_enabled', 'title', 'percent')],
    ]

