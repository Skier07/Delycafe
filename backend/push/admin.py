from django.contrib import admin
from django.db.models import Count, Q

from .models import Campaign


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = (
        'title', 'enabled', 'trigger', 'days', 'send_date', 'send_time',
        'accepted', 'opened', 'failed',
    )
    list_filter = ('enabled', 'trigger')
    search_fields = ('title', 'body')
    raw_id_fields = ('product',)
    readonly_fields = ('accepted', 'opened', 'failed')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            accepted_count=Count('delivery__accepted_at'),
            opened_count=Count('delivery__opened_at'),
            failed_count=Count('delivery', filter=~Q(delivery__error='')),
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
