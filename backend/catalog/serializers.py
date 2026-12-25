from rest_framework import serializers

from .models import Category, Product, ProductGalleryImage, ProductVariant
from .preorder import (
    cannot_order_message,
    format_cutoff_time,
    product_can_order_now,
)
from .snippets import resolve_info_blocks


def build_absolute_media_url(request, file_field):
    if not file_field:
        return ''

    if request is None:
        return file_field.url

    return request.build_absolute_uri(file_field.url)


class ProductVariantSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductVariant
        fields = (
            'id',
            'saby_id',
            'title',
            'price',
            'weight',
            'sort_order',
        )


class ProductSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source='category.title')
    category_sort_order = serializers.IntegerField(
        source='category.sort_order',
        read_only=True,
    )
    category_preorder_cutoff_enabled = serializers.BooleanField(
        source='category.preorder_cutoff_enabled',
        read_only=True,
    )
    category_preorder_lead_days = serializers.IntegerField(
        source='category.preorder_lead_days',
        read_only=True,
    )
    category_preorder_cutoff_time = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()
    image_variants = serializers.SerializerMethodField()
    motion = serializers.SerializerMethodField()
    variants = serializers.SerializerMethodField()
    info_blocks = serializers.SerializerMethodField()
    can_order = serializers.SerializerMethodField()
    cannot_order_reason = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id',
            'saby_id',
            'title',
            'category',
            'category_sort_order',
            'category_preorder_cutoff_enabled',
            'category_preorder_lead_days',
            'category_preorder_cutoff_time',
            'description',
            'image',
            'images',
            'image_variants',
            'motion',
            'price',
            'weight',
            'is_new',
            'is_hit',
            'has_variants',
            'sort_order',
            'variants',
            'info_blocks',
            'can_order',
            'cannot_order_reason',
        )

    def get_category_preorder_cutoff_time(self, product):
        return format_cutoff_time(product.category.preorder_cutoff_time)

    def _gallery_image_urls(self, product):
        gallery_images = getattr(product, 'prefetched_gallery_images', None)

        if gallery_images is None:
            gallery_images = product.gallery_images.all()

        request = self.context.get('request')

        return [
            build_absolute_media_url(request, gallery_image.image)
            for gallery_image in gallery_images
            if gallery_image.image
        ]

    def get_image(self, product):
        urls = self._gallery_image_urls(product)

        if urls:
            return urls[0]

        return build_absolute_media_url(self.context.get('request'), product.image)

    def get_images(self, product):
        urls = self._gallery_image_urls(product)

        if urls:
            return urls

        cover = build_absolute_media_url(self.context.get('request'), product.image)

        if cover:
            return [cover]

        return []

    def get_motion(self, product):
        if not (product.motion_enabled and product.motion_base and product.motion_piece):
            return None
        request = self.context.get('request')

        def layer_url(field):
            name = product.motion_variants.get(field.name, field.name)
            url = field.storage.url(name)
            return request.build_absolute_uri(url) if request else url

        return {
            'base': layer_url(product.motion_base),
            'piece': layer_url(product.motion_piece),
            'x': product.motion_x,
            'y': product.motion_y,
            'size': product.motion_size,
            'dx': product.motion_dx,
            'dy': product.motion_dy,
            'haptic': product.motion_haptic,
        }

    def get_variants(self, product):
        active_variants = getattr(product, 'active_variants', None)

        if active_variants is None:
            active_variants = product.variants.filter(
                is_active=True,
            ).order_by(
                'sort_order',
                'title',
            )

        return ProductVariantSerializer(
            active_variants,
            many=True,
        ).data

    def get_image_variants(self, product):
        gallery = getattr(product, 'prefetched_gallery_images', None)
        if gallery is None:
            gallery = list(product.gallery_images.all())
        sources = [entry for entry in gallery if entry.image] or [product]
        request = self.context.get('request')
        result = {}
        for entry in sources:
            if not entry.image or not entry.image_variants:
                continue
            variants = []
            for variant in entry.image_variants:
                url = entry.image.storage.url(variant['name'])
                variants.append({
                    'url': request.build_absolute_uri(url) if request else url,
                    'width': variant['width'], 'height': variant['height'],
                })
            result[build_absolute_media_url(request, entry.image)] = variants
        return result

    def get_info_blocks(self, product):
        return resolve_info_blocks(product)

    def get_can_order(self, product):
        return product_can_order_now(product)

    def get_cannot_order_reason(self, product):
        if product_can_order_now(product):
            return ''

        return cannot_order_message(product.category)


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = (
            'id',
            'title',
            'slug',
            'sort_order',
            'preorder_cutoff_enabled',
            'preorder_lead_days',
            'preorder_cutoff_time',
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['preorder_cutoff_time'] = format_cutoff_time(
            instance.preorder_cutoff_time,
        )
        return data
