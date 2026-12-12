from uuid import uuid4

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone

from . import providers
from .models import Campaign, Delivery, Device
from .scheduler import audience


class RecipientField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'№{obj.pk} · {obj.name or "Клиент"} · …{obj.phone[-4:]}'


class TestPushForm(forms.Form):
    customer = RecipientField(
        label='Получатель', queryset=audience().order_by('pk'),
        empty_label='Выберите клиента',
    )


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    change_form_template = 'admin/push/campaign/change_form.html'
    list_display = (
        'title', 'enabled', 'trigger', 'days', 'send_date', 'send_time',
        'accepted', 'opened', 'failed',
    )
    list_filter = ('enabled', 'trigger')
    search_fields = ('title', 'body')
    raw_id_fields = ('product',)
    readonly_fields = ('accepted', 'opened', 'failed')

    def get_urls(self):
        return [
            path('<int:pk>/test/', self.admin_site.admin_view(self.test_push),
                 name='push_campaign_test'),
        ] + super().get_urls()

    def test_push(self, request, pk):
        campaign = self.get_object(request, str(pk))
        if campaign is None:
            raise Http404
        if not self.has_change_permission(request, campaign):
            raise PermissionDenied
        form = TestPushForm(request.POST if request.method == 'POST' else None)
        if form.is_valid():
            customer = form.cleaned_data['customer']
            device = Device.objects.filter(pk=customer.device_id, customer=customer).first()
            if not device:
                form.add_error('customer', 'Устройство отключено. Обновите список.')
            else:
                delivery = Delivery.objects.create(
                    campaign=campaign, customer=customer, event=f'test:{uuid4()}',
                )
                try:
                    providers.send(device, campaign, campaign.body.replace('{amount}', '10'), delivery.pk)
                except providers.SendError as exc:
                    delivery.error = str(exc)
                    delivery.save(update_fields=['error'])
                    self.message_user(request, f'Отправка не подтверждена ({exc}).', messages.ERROR)
                else:
                    delivery.accepted_at = timezone.now()
                    delivery.save(update_fields=['accepted_at'])
                    self.message_user(request, f'Сервис принял тест для клиента №{customer.pk}.')
                return redirect('admin:push_campaign_test', pk)
        return TemplateResponse(request, 'admin/push/campaign/test.html', {
            **self.admin_site.each_context(request),
            'title': 'Тестовое уведомление', 'campaign': campaign, 'form': form,
            'preview': campaign.body.replace('{amount}', '10'),
        })

    def get_queryset(self, request):
        regular = ~Q(delivery__event__startswith='test:')
        return super().get_queryset(request).annotate(
            accepted_count=Count('delivery__accepted_at', filter=regular),
            opened_count=Count('delivery__opened_at', filter=regular),
            failed_count=Count('delivery', filter=regular & ~Q(delivery__error='')),
        )

    @admin.display(description='Принято сервисом')
    def accepted(self, obj):
        return getattr(obj, 'accepted_count', 0)

    @admin.display(description='Открыто')
    def opened(self, obj):
        return getattr(obj, 'opened_count', 0)

    @admin.display(description='Ошибок')
    def failed(self, obj):
        return getattr(obj, 'failed_count', 0)
