import uuid
from datetime import time

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, URLValidator
from django.db import models


class Birthday(models.Model):
    customer = models.OneToOneField('customers.Customer', on_delete=models.CASCADE)
    # MM-DD only. The year of birth is not needed for greetings.
    month_day = models.CharField(max_length=5, db_index=True)


class Device(models.Model):
    class Provider(models.TextChoices):
        FCM = 'fcm', 'Firebase'
        RUSTORE = 'rustore', 'RuStore'

    installation = models.UUIDField(primary_key=True)
    customer = models.ForeignKey(
        'customers.Customer', related_name='push_devices', on_delete=models.CASCADE,
    )
    provider = models.CharField(max_length=10, choices=Provider)
    token = models.CharField(max_length=2048, unique=True, editable=False)
    enabled_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class Campaign(models.Model):
    class Trigger(models.TextChoices):
        INACTIVE = 'inactive', 'После последнего оплаченного заказа'
        BIRTHDAY = 'birthday', 'День рождения'
        BROADCAST = 'broadcast', 'Разовая рассылка'
        BONUS = 'bonus', 'Начисление бонусов'

    enabled = models.BooleanField('Активна', default=False)
    trigger = models.CharField('Событие', max_length=15, choices=Trigger)
    days = models.PositiveSmallIntegerField(
        'Дней без заказов', null=True, blank=True, validators=[MinValueValidator(1)],
    )
    send_date = models.DateField('Дата разовой рассылки', blank=True, null=True)
    send_time = models.TimeField(
        'Время по Екатеринбургу', default=time(12),
        help_text='Для начислений бонусов используется ближайший запуск.',
    )
    title = models.CharField('Заголовок', max_length=70)
    body = models.CharField(
        'Сообщение', max_length=250,
        help_text='В уведомлении о начислении можно использовать {amount} для суммы бонусов.',
    )
    image = models.URLField(
        'Ссылка на изображение (HTTPS)', blank=True, validators=[URLValidator(schemes=['https'])],
    )
    product = models.ForeignKey(
        'catalog.Product', verbose_name='Открыть товар', blank=True, null=True,
        on_delete=models.SET_NULL,
    )

    class Meta:
        verbose_name = 'рассылка'
        verbose_name_plural = 'Рассылки и статистика'

    def __str__(self):
        return self.title

    def clean(self):
        if self.trigger == self.Trigger.INACTIVE and not self.days:
            raise ValidationError({'days': 'Укажите число дней.'})
        if self.trigger == self.Trigger.BROADCAST and not self.send_date:
            raise ValidationError({'send_date': 'Выберите дату рассылки.'})
        if self.trigger != self.Trigger.BONUS and '{amount}' in self.body:
            raise ValidationError({'body': 'Сумма доступна только при начислении бонусов.'})


class Delivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE)
    customer = models.ForeignKey('customers.Customer', on_delete=models.CASCADE)
    event = models.CharField(max_length=96)
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True)
    opened_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=50, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['customer', 'event'], name='push_once_per_event'),
        ]
