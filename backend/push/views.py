from datetime import datetime

from django.db import transaction
from django.utils import timezone
from orders.models import BonusProgram
from rest_framework import serializers
from rest_framework.response import Response

from customers.authenticated_views import AuthenticatedCustomerAPIView
from customers.models import Customer
from legal.services import customer_has_required_consents

from .models import Birthday, Delivery, Device


class PreferencesSerializer(serializers.Serializer):
    installation = serializers.UUIDField()
    birthday = serializers.RegexField(r'^[0-9]{2}-[0-9]{2}$', required=False, allow_null=True)
    action = serializers.ChoiceField(choices=('enable', 'refresh', 'disable'), required=False)
    provider = serializers.ChoiceField(choices=Device.Provider.choices, required=False)
    token = serializers.RegexField(r'^\S+$', max_length=2048, required=False)

    def validate_birthday(self, value):
        if value is None:
            return None
        try:
            datetime.strptime('2000-' + value, '%Y-%m-%d')
        except ValueError:
            raise serializers.ValidationError('Некорректная дата.')
        return value

    def validate(self, attrs):
        if attrs.get('action') in ('enable', 'refresh') and not (
            attrs.get('provider') and attrs.get('token')
        ):
            raise serializers.ValidationError('Требуется токен устройства.')
        return attrs


class PreferencesView(AuthenticatedCustomerAPIView):
    throttle_scope = 'push_preferences'

    @transaction.atomic
    def post(self, request):
        serializer = PreferencesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        customer = Customer.objects.select_for_update().get(pk=request.user.pk, is_active=True)
        saved = Birthday.objects.filter(customer=customer).first()
        if 'birthday' in data and saved and saved.month_day != data['birthday']:
            return Response({'detail': 'Дату рождения можно сохранить только один раз.'}, status=400)
        installed = customer.push_devices.filter(pk=data['installation'])
        consent = bool(customer.marketing_consent_at and customer_has_required_consents(customer))
        action = data.get('action')
        if action == 'disable':
            installed.delete()
        elif action in ('enable', 'refresh'):
            if not consent:
                return Response({'detail': 'Требуется согласие на рассылку.'}, status=403)
            if action == 'enable' or installed.exists():
                # One device must never remain subscribed to a previous account.
                Device.objects.filter(token=data['token']).exclude(pk=data['installation']).delete()
                Device.objects.filter(pk=data['installation']).exclude(customer=customer).delete()
                Device.objects.update_or_create(
                    pk=data['installation'],
                    defaults=dict(customer=customer, token=data['token'], provider=data['provider']),
                )
        if data.get('birthday') and not saved:
            saved = Birthday.objects.create(customer=customer, month_day=data['birthday'])
        return Response({
            'promotions': BonusProgram.current().public(),
            'birthday': saved.month_day if saved else None,
            'enabled': consent and installed.exists(),
            'consent': consent,
        })


class OpenView(AuthenticatedCustomerAPIView):
    throttle_scope = 'push_preferences'

    def post(self, request):
        key = serializers.UUIDField().run_validation(request.data.get('id'))
        delivery = Delivery.objects.filter(
            pk=key, customer_id=request.user.pk, accepted_at__isnull=False,
        )
        delivery.filter(opened_at__isnull=True).update(opened_at=timezone.now())
        return Response({'product': delivery.values_list('campaign__product_id', flat=True).first()})
