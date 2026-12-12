from django.db import migrations


def templates(apps, schema_editor):
    campaigns = apps.get_model('push', 'Campaign').objects.using(schema_editor.connection.alias)
    for days, text in [
        (14, 'Как насчёт любимой пиццы на ужин?'),
        (30, 'Давно не виделись! Загляните в меню Деликафе.'),
        (60, 'Соскучились по вам! Что приготовим сегодня?'),
    ]:
        campaigns.create(trigger='inactive', days=days, title='Деликафе', body=text)
    campaigns.create(
        trigger='birthday', title='С днём рождения! 🎉',
        body='Пусть сегодня за столом соберутся самые близкие. Ваша команда Деликафе.',
    )
    campaigns.create(
        trigger='bonus', title='Бонусы за заказ',
        body='Начислено бонусов — {amount}. Спасибо за заказ!',
    )


class Migration(migrations.Migration):
    dependencies = [('push', '0001_initial')]
    operations = [migrations.RunPython(templates, migrations.RunPython.noop)]
