from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from django.db import transaction
from customers.authentication import get_request_customer
from .birthday import available_year

from .delivery_serializers import (
    DeliveryInfoSectionSerializer,
    DeliveryZoneSerializer,
)
from .models import BonusProgram, DeliveryInfoSection, DeliveryZone
from .delivery_pricing import native_delivery_pricing


class DeliveryConfigAPIView(APIView):
    permission_classes = [AllowAny]

    @transaction.atomic
    def get(self, request):
        zones = list(
            DeliveryZone.objects.select_for_update().filter(is_active=True)
            .prefetch_related('price_tiers')
            .order_by('id')
        )
        zones.sort(key=lambda zone: (zone.sort_order, zone.pk))
        sections = (
            DeliveryInfoSection.objects.filter(is_active=True)
            .order_by('sort_order', 'id')
        )

        context = {'zones': {zone.code: zone for zone in zones}}
        customer = get_request_customer(request)
        program = BonusProgram.current()
        birthday = available_year(customer, program)
        promotions = program.public()
        # Existing checkout clients use these percentages to enable bonus controls.
        if birthday:
            if not program.birthday_spend:
                promotions['max_spend_percent'] = 0
            if not program.birthday_earn:
                promotions['earn_percent'] = 0
        response = Response(
            {
                'birthday_discount_percent': program.birthday_percent if birthday else 0,
                'zones': DeliveryZoneSerializer(zones, many=True, context=context).data,
                'info_sections': DeliveryInfoSectionSerializer(
                    sections,
                    many=True,
                    context=context,
                ).data,
                'price_basis': 'after_discounts' if native_delivery_pricing() else 'products_total',
                'promotions': promotions,
            }
        )
        response['Cache-Control'] = 'no-store'
        return response
