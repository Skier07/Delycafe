import logging

from django.core.exceptions import ValidationError
from PIL import Image

from .image_variants import build_image_variants


logger = logging.getLogger(__name__)


def validate_motion_layer(upload):
    """Validate new layers only. Reading remote files on every product edit is costly."""
    try:
        upload.seek(0)
        with Image.open(upload) as image:
            if (
                image.format not in ('PNG', 'WEBP')
                or image.width != image.height
                or image.width > 2508
                or getattr(image, 'is_animated', False)
            ):
                raise ValidationError('Нужен квадратный PNG или WebP до 2508 × 2508 без анимации.')
            low, high = image.convert('RGBA').getchannel('A').getextrema()
            if low == 255 or high == 0:
                raise ValidationError('Загрузите изображение с прозрачным фоном и видимым объектом.')
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValidationError('Не удалось прочитать изображение слоя.') from exc
    finally:
        upload.seek(0)


def refresh_motion_variants(product):
    """Keep the original layers editable, but serve the 1254px catalog WebP."""
    variants = {}
    for field in (product.motion_base, product.motion_piece):
        if not field:
            continue
        try:
            versions = build_image_variants(field)
            if versions:
                variants[field.name] = versions[0]['name']
        except OSError:
            logger.exception('Could not prepare motion layer %s', field.name)
    # A concurrent upload must not inherit the previous pair's URLs.
    if type(product).objects.filter(
        pk=product.pk, motion_base=product.motion_base.name or '',
        motion_piece=product.motion_piece.name or '',
    ).update(motion_variants=variants):
        product.motion_variants = variants
