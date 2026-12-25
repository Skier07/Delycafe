from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import Product
from catalog.product_motion import refresh_motion_variants, validate_motion_layer


# Saby ID, expected flavour, left, top, size, horizontal and vertical travel (%).
PRESETS = (
    (1250, 'Вишня и шоколад', 59, 47, 44, 7, 5),
    (1251, 'Карамель и орех', 59, 47, 43, 7, 5),
    (1249, 'Кокос и миндаль', 59, 47, 44, 7, 5),
    (1253, 'Красный бархат', 60, 48, 44, 7, 5),
    (1252, 'Фисташка и малина', 57, 47, 44, 7, 5),
)


class Command(BaseCommand):
    help = 'Подготовить анимацию для пяти чизкейков Betty Cake без замены фотографий.'

    def add_arguments(self, parser):
        parser.add_argument('directory', type=Path, nargs='?', default=Path('bettycake-motion'))
        parser.add_argument('--apply', action='store_true', help='Сохранить настройки и файлы.')

    def handle(self, *args, **options):
        directory = Path(options['directory'])
        # Check the complete bundle before writing anything to media storage.
        for saby_id, *_ in PRESETS:
            for layer in ('base', 'piece'):
                path = directory / f'{saby_id}-{layer}.png'
                try:
                    with path.open('rb') as upload:
                        validate_motion_layer(upload)
                except (OSError, ValidationError) as exc:
                    raise CommandError(f'{path} — {exc}') from exc

        with transaction.atomic():
            products = Product.objects.filter(saby_id__in=[row[0] for row in PRESETS])
            if options['apply']:
                products = products.select_for_update()
            by_id = {p.saby_id: p for p in products.order_by('saby_id')}
            count = 0
            for saby_id, flavour, x, y, size, dx, dy in PRESETS:
                product = by_id.get(saby_id)
                label = f'{saby_id} · {flavour}'
                if product is None:
                    self.stderr.write(f'{label} — товара нет в Django, пропущен.')
                    continue
                name = (product.saby_name or product.title).casefold()
                if not all(word[:4] in name for word in flavour.casefold().split() if len(word) > 1):
                    self.stderr.write(f'{label} — проверьте название товара, пропущен.')
                    continue
                if product.motion_enabled or product.motion_base or product.motion_piece:
                    self.stdout.write(f'{label} — настройки уже есть, пропущен.')
                    continue
                count += 1
                if not options['apply']:
                    self.stdout.write(f'{label} — готов к импорту.')
                    continue
                for layer in ('base', 'piece'):
                    path = directory / f'{saby_id}-{layer}.png'
                    with path.open('rb') as upload:
                        getattr(product, f'motion_{layer}').save(path.name, File(upload), save=False)
                product.motion_enabled = True
                product.motion_haptic = True
                product.motion_x, product.motion_y, product.motion_size = x, y, size
                product.motion_dx, product.motion_dy = dx, dy
                product.save(update_fields=[
                    'motion_base', 'motion_piece', 'motion_enabled', 'motion_haptic',
                    'motion_x', 'motion_y', 'motion_size', 'motion_dx', 'motion_dy', 'updated_at',
                ])
                refresh_motion_variants(product)
                self.stdout.write(f'{label} — слои добавлены.')
        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f'Анимация включена для {count} из {len(PRESETS)} товаров.'))
        else:
            self.stdout.write(f'К импорту готово {count} из {len(PRESETS)}. Для записи добавьте --apply.')
