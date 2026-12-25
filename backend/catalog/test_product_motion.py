from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib import admin
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from rest_framework.test import APIRequestFactory

from catalog.admin import ProductAdminForm
from catalog.management.commands.import_bettycake_motion import PRESETS
from catalog.models import Category, Product
from catalog.serializers import ProductSerializer
from catalog.test_image_variants import photo


class ProductMotionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.enterContext(self.settings(MEDIA_ROOT=self.path / 'media'))
        self.category = Category.objects.create(title='Десерты', slug='desserts')
        self.product = Product.objects.create(
            category=self.category, title='Чизкейк Вишня и Шоколад Betty Cake',
            saby_id=1250, price=260, is_active=False, needs_review=True,
        )
        self.data = {
            'title': self.product.title, 'category': self.category.pk,
            'price': 260, 'sort_order': 500, 'source': 'manual', 'saby_id': 1250,
            'motion_enabled': 'on', 'motion_x': 0, 'motion_y': 0, 'motion_size': 100,
            'motion_dx': -7, 'motion_dy': 5,
        }

    def test_form_accepts_layers_and_api_preserves_cover(self):
        product = self.product
        product.image = photo((32, 32))
        product.save()
        cover = product.image.url
        form = ProductAdminForm(self.data, {
            'motion_base': photo((16, 16)), 'motion_piece': photo((8, 8)),
        }, instance=product)
        self.assertTrue(form.is_valid(), form.errors)
        request = APIRequestFactory().post('/')
        admin.site._registry[Product].save_model(request, form.save(commit=False), form, True)
        product.refresh_from_db()
        data = ProductSerializer(product, context={'request': request}).data
        self.assertTrue(data['image'].endswith(cover))
        motion = data['motion']
        self.assertTrue(motion['base'].startswith('http://testserver/media/'))
        self.assertTrue(motion['piece'].endswith('.webp'))
        self.assertNotEqual(motion['piece'], motion['base'])
        self.assertEqual(motion['dx'], -7)
        self.assertFalse(motion['haptic'])
        product.motion_enabled = False
        self.assertIsNone(ProductSerializer(product).data['motion'])
        self.assertEqual(product.image.url, cover)

    def test_form_rejects_incomplete_pair_invalid_geometry_and_zero_travel(self):
        form = ProductAdminForm(
            {**self.data, 'motion_size': 101, 'motion_dx': 0, 'motion_dy': 0},
            {'motion_piece': photo((8, 4))}, instance=self.product,
        )
        self.assertFalse(form.is_valid())
        self.assertTrue({'motion_base', 'motion_piece', 'motion_size', 'motion_dx'} <= form.errors.keys())
        self.assertIsNone(ProductSerializer(self.product).data['motion'])

    def test_import_checks_bundle_skips_unrelated_products_and_preserves_adjustments(self):
        other = Product.objects.create(category=self.category, title='Пирог', saby_id=1251)
        for saby_id, *_ in PRESETS:
            for name in ('base', 'piece'):
                (self.path / f'{saby_id}-{name}.png').write_bytes(photo((12, 12)).read())

        def run(apply):
            call_command('import_bettycake_motion', str(self.path), apply=apply,
                         stdout=StringIO(), stderr=StringIO())
            self.product.refresh_from_db()

        run(False)
        self.assertFalse(self.product.motion_enabled)
        self.assertFalse((self.path / 'media').exists())
        last = self.path / '1252-piece.png'
        last.write_bytes(b'bad image')
        with self.assertRaises(CommandError):
            run(True)
        self.assertFalse((self.path / 'media').exists())
        last.write_bytes(photo((8, 8)).read())
        run(True)
        self.assertTrue(self.product.motion_enabled)
        self.assertFalse(self.product.is_active)
        self.assertTrue(self.product.needs_review)
        self.assertEqual(self.product.price, 260)
        self.assertEqual(Product.objects.count(), 2)
        other.refresh_from_db()
        self.assertFalse(other.motion_enabled)
        previous = self.product.motion_piece.name
        self.product.motion_x = 20
        self.product.motion_enabled = False
        self.product.save()
        run(True)
        self.assertEqual(self.product.motion_piece.name, previous)
        self.assertEqual(self.product.motion_x, 20)
        self.assertFalse(self.product.motion_enabled)
