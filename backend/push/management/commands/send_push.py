from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from push.models import Campaign
from push.providers import SendError
from push.scheduler import run_campaign


class Command(BaseCommand):
    help = 'Проверить рассылки. Отправка только с --apply.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--customer', type=int)
        parser.add_argument('--campaign', type=int)

    def handle(self, *args, **options):
        campaigns = Campaign.objects.filter(enabled=True).order_by('pk')
        if options['campaign'] is not None:
            campaigns = campaigns.filter(pk=options['campaign'])
        errors = 0
        for campaign in campaigns:
            try:
                planned, accepted, failed = run_campaign(
                    campaign, timezone.localtime(), apply=options['apply'],
                    only_customer=options['customer'],
                )
            except SendError as exc:
                raise CommandError(f'Проверьте настройки push-сервиса ({exc}).') from None
            if planned or not options['apply']:
                self.stdout.write(
                    f'Рассылка №{campaign.pk} · выбрано {planned}, '
                    f'принято {accepted}, ошибок {failed}'
                )
            errors += failed
        if errors:
            raise CommandError(f'Ошибок отправки — {errors}.')
