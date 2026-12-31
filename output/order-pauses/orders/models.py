from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone

from customers.models import Customer


class OrderPause(models.Model):
    title = models.CharField('Название для сотрудников', max_length=100, blank=True)
    enabled = models.BooleanField(
        'Учитывать перерыв', default=True,
        help_text='Снимите галочку и сохраните, чтобы отменить перерыв и вернуться к обычному графику.',
    )
    starts_at = models.DateTimeField('Остановить приём заказов')
    ends_at = models.DateTimeField('Возобновить приём заказов')

    class Meta:
        verbose_name = 'перерыв в приёме заказов'
        verbose_name_plural = 'Перерывы в приёме заказов'
        ordering = ['-starts_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F('starts_at')),
                name='orders_pause_positive_duration',
            ),
        ]

    def __str__(self):
        return self.title or f'Перерыв с {timezone.localtime(self.starts_at):%d.%m.%Y %H:%M}'

    def clean(self):
        super().clean()
        if not self.starts_at or not self.ends_at:
            return
        if self.ends_at <= self.starts_at:
            raise ValidationError({'ends_at': 'Укажите дату и время позже начала перерыва.'})
        if self.enabled:
            conflict = OrderPause.objects.filter(
                enabled=True, starts_at__lt=self.ends_at, ends_at__gt=self.starts_at,
            ).exclude(pk=self.pk).first()
            if conflict:
                raise ValidationError(f'Время пересекается с перерывом «{conflict}».')


class MenuOffer(models.Model):
    gift_enabled = models.BooleanField('Пицца в подарок за две большие', default=False)
    gifts = models.ManyToManyField('catalog.Product', related_name='+', blank=True, verbose_name='Пиццы в подарок')

    class Meta:
        verbose_name = 'подарок'
        verbose_name_plural = 'Подарок за две большие пиццы'

    def __str__(self):
        return 'Маленькая пицца за две большие'


class Combo(models.Model):
    legacy_lunch_id = models.PositiveBigIntegerField(null=True, unique=True, editable=False)
    title = models.CharField('Название комбо', max_length=70)
    percent = models.PositiveSmallIntegerField(
        'Скидка, %', default=10, validators=[MinValueValidator(1), MaxValueValidator(90)],
    )
    enabled = models.BooleanField('Показывать в приложении', default=False)

    class Meta:
        verbose_name = 'комбо'
        verbose_name_plural = 'Конструктор комбо'

    def __str__(self):
        return self.title


class ComboSlot(models.Model):
    combo = models.ForeignKey(Combo, on_delete=models.CASCADE, related_name='slots')
    label = models.CharField('Название группы', max_length=50, help_text='Например, «Пицца» или «Напиток».')
    products = models.ManyToManyField('catalog.Product', related_name='+', verbose_name='Товары на выбор')

    class Meta:
        ordering = ['pk']
        verbose_name = 'группу'
        verbose_name_plural = 'Состав комбо'

    def __str__(self):
        return self.label


class BonusProgram(models.Model):
    enabled = models.BooleanField('Бонусная программа включена', default=True)
    earn_percent = models.PositiveSmallIntegerField('Начисление, %', default=3, validators=[MaxValueValidator(100)])
    max_spend_percent = models.PositiveSmallIntegerField('Максимум списания, %', default=25, validators=[MaxValueValidator(99)])
    pickup_discount_percent = models.PositiveSmallIntegerField('Самовывоз, %', default=5, validators=[MaxValueValidator(90)])
    birthday_percent = models.PositiveSmallIntegerField('День рождения, %', default=20, validators=[MaxValueValidator(90)])
    days_before = models.PositiveSmallIntegerField('Дней до дня рождения', default=2, validators=[MaxValueValidator(90)])
    days_after = models.PositiveSmallIntegerField('Дней после дня рождения', default=2, validators=[MaxValueValidator(90)])
    gift_spend = models.BooleanField('Списание с подарком', default=False)
    gift_earn = models.BooleanField('Начисление с подарком', default=False)
    combo_spend = models.BooleanField('Списание с комбо', default=True)
    combo_earn = models.BooleanField('Начисление с комбо', default=True)
    birthday_spend = models.BooleanField('Списание в день рождения', default=True)
    birthday_earn = models.BooleanField('Начисление в день рождения', default=True)

    class Meta:
        verbose_name = verbose_name_plural = 'Бонусная программа'

    def __str__(self):
        return 'Условия бонусов и скидок'

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    def public(self):
        return dict(enabled=self.enabled, earn_percent=self.earn_percent if self.enabled else 0,
                    max_spend_percent=self.max_spend_percent if self.enabled else 0,
                    pickup_discount_percent=self.pickup_discount_percent,
                    birthday_percent=self.birthday_percent, days_before=self.days_before,
                    days_after=self.days_after, gift_spend=self.gift_spend, gift_earn=self.gift_earn,
                    combo_spend=self.combo_spend, combo_earn=self.combo_earn,
                    birthday_spend=self.birthday_spend, birthday_earn=self.birthday_earn)


class GiftRule(models.Model):
    title = models.CharField('Название акции', max_length=70)
    description = models.TextField('Описание условий для клиента', blank=True)
    banner = models.ImageField('Баннер', upload_to='offers/', blank=True)
    enabled = models.BooleanField('Показывать в приложении', default=False)
    min_total = models.PositiveIntegerField('Сумма от, ₽', default=0,
        help_text='Стоимость товаров с учётом цены комбо, до скидок на заказ, списания и доставки.')
    first_only = models.BooleanField('Только первый заказ', default=False)
    categories = models.ManyToManyField('catalog.Category', blank=True, related_name='+', verbose_name='Категории для условия')
    products = models.ManyToManyField('catalog.Product', blank=True, related_name='+', verbose_name='Товары для условия')
    size = models.CharField('Размер для условия', max_length=80, blank=True,
        help_text='Точное название варианта, например Большая. Пусто — любой.')
    quantity = models.PositiveSmallIntegerField('Нужно купить, шт.', default=1, validators=[MinValueValidator(1)])
    gifts = models.ManyToManyField('catalog.Product', related_name='+', verbose_name='Подарки на выбор')
    gift_size = models.CharField('Размер подарка', max_length=80, blank=True,
        help_text='Пусто — доступны все варианты. Для пиццы укажите, например, Маленькая.')
    limit = models.PositiveSmallIntegerField('Подарков на заказ', default=1,
        validators=[MinValueValidator(1), MaxValueValidator(20)], help_text='Можно выбрать разные товары.')
    start_date = models.DateField('С даты', blank=True, null=True)
    end_date = models.DateField('По дату включительно', blank=True, null=True)
    weekdays = models.JSONField('Дни недели', default=list, blank=True)
    start_time = models.TimeField('С времени', blank=True, null=True)
    end_time = models.TimeField('До времени', blank=True, null=True)
    stackable = models.BooleanField('Совместима с другими подарками', default=False)
    allow_combo = models.BooleanField('Совместима с комбо', default=True)
    allow_spend = models.BooleanField('Списание бонусов', null=True, blank=True)
    allow_earn = models.BooleanField('Начисление бонусов', null=True, blank=True)

    class Meta:
        verbose_name = 'акция с подарком'
        verbose_name_plural = 'Конструктор подарков'

    def __str__(self):
        return self.title

    def active_at(self, now):
        day, time = now.date(), now.time()
        return (self.enabled and (not self.start_date or day >= self.start_date)
                and (not self.end_date or day <= self.end_date)
                and (not self.weekdays or day.isoweekday() in self.weekdays)
                and (not self.start_time or time >= self.start_time)
                and (not self.end_time or time < self.end_time))


class Order(models.Model):
    pickup_percent = models.PositiveSmallIntegerField(default=5, editable=False)
    birthday_percent = models.PositiveSmallIntegerField(default=20, editable=False)
    earn_percent = models.PositiveSmallIntegerField(default=3, editable=False)
    first_gift = models.BooleanField(default=False, editable=False)
    birthday_year = models.PositiveSmallIntegerField(null=True, editable=False)

    @property
    def return_products_base(self):
        discount = self.discount_amount if self.birthday_year else 0
        return max(self.products_total - discount, 1)

    checkout_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    checkout_fingerprint = models.CharField(max_length=64, blank=True, editable=False)
    class DeliveryType(models.TextChoices):
        OZERSK = 'ozersk', 'Озёрск'
        PROMPLOSHADKA = 'promploshadka', 'Промплощадка'
        TATYSH = 'tatysh', 'Татыш'
        PICKUP = 'pickup', 'Самовывоз'

    class DeliveryTimeType(models.TextChoices):
        ASAP = 'asap', 'Как можно скорее'
        BY_TIME = 'by_time', 'Ко времени'

    class PaymentType(models.TextChoices):
        CARD = 'card', 'Картой'
        SBP = 'sbp', 'СБП'

    class PaymentStatus(models.TextChoices):
        UNPAID = 'unpaid', 'Ожидает оплаты'
        PAID = 'paid', 'Оплачен'
        FAILED = 'failed', 'Ошибка оплаты'
        REFUNDED = 'refunded', 'Возврат'

    class Status(models.TextChoices):
        NEW = 'new', 'Новый'
        ACCEPTED = 'accepted', 'Принят'
        COOKING = 'cooking', 'Готовится'
        DELIVERY = 'delivery', 'В доставке'
        DONE = 'done', 'Завершён'
        CANCELED = 'canceled', 'Отменён'

    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='orders',
        verbose_name='Клиент',
    )

    phone = models.CharField(
        max_length=30,
        verbose_name='Телефон',
    )

    customer_name = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='Имя клиента',
    )

    delivery_type = models.CharField(
        max_length=50,
        default=DeliveryType.OZERSK,
        verbose_name='Тип доставки',
    )

    address = models.TextField(
        blank=True,
        verbose_name='Адрес',
    )
    address_locality = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='Населный пункт',
    )
    address_entrance = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Подъезд',
    )
    address_floor = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Этаж',
    )
    address_apartment = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Квартира',
    )

    delivery_time_type = models.CharField(
        max_length=30,
        choices=DeliveryTimeType.choices,
        default=DeliveryTimeType.ASAP,
        verbose_name='Тип времени доставки',
    )

    delivery_time = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Время доставки',
    )

    payment_type = models.CharField(
        max_length=20,
        choices=PaymentType.choices,
        default=PaymentType.CARD,
        verbose_name='Способ оплаты',
    )

    payment_status = models.CharField(
        max_length=30,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        verbose_name='Статус оплаты',
    )

    payment_amount = models.PositiveIntegerField(
        default=0,
        verbose_name='Сумма к оплате',
    )

    payment_provider = models.CharField(
        max_length=60,
        blank=True,
        verbose_name='Платёжный провайдер',
    )

    payment_external_id = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='ID платежа у провайдера',
    )

    payment_url = models.URLField(
        blank=True,
        max_length=512,
        verbose_name='Ссылка на оплату',
    )

    saby_order_number = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='Номер заказа Saby',
    )

    saby_sale_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Sale ID Saby',
    )

    saby_external_id = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='External ID Saby',
    )

    saby_dispatch_error = models.TextField(
        blank=True,
        verbose_name='Ошибка отправки в Saby',
    )

    saby_payment_registered = models.BooleanField(
        default=False,
        verbose_name='Оплата зарегистрирована в Saby',
    )

    saby_bonus_applied = models.BooleanField(
        default=False,
        verbose_name='Бонусы применены в Saby',
    )

    saby_payment_error = models.TextField(
        blank=True,
        verbose_name='Ошибка регистрации оплаты в Saby',
    )

    admin_email_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Письмо администратору отправлено',
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата оплаты',
    )

    comment = models.TextField(
        blank=True,
        verbose_name='Комментарий',
    )

    products_total = models.PositiveIntegerField(
        default=0,
        verbose_name='Сумма товаров',
    )

    delivery_price = models.PositiveIntegerField(
        default=0,
        verbose_name='Стоимость доставки',
    )

    discount_amount = models.PositiveIntegerField(
        default=0,
        verbose_name='Скидка',
    )

    bonus_spent = models.PositiveIntegerField(
        default=0,
        verbose_name='Списано бонусов',
    )

    bonus_earned = models.PositiveIntegerField(
        default=0,
        verbose_name='Начислено бонусов',
    )

    bonus_compensated = models.BooleanField(
    	default=False,
    	verbose_name='Бонусы компенсированы',
    )

    first_order_discount_applied = models.BooleanField(
        default=False,
        verbose_name='Применена скидка первого заказа',
    )

    total_price = models.PositiveIntegerField(
        default=0,
        verbose_name='Итого',
    )

    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.NEW,
        verbose_name='Статус заказа',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания',
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата обновления',
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Заказ'
        verbose_name_plural = 'Заказы'

    def __str__(self):
        return f'Заказ #{self.id} — {self.phone}'


class OrderItem(models.Model):
    offer_label = models.CharField(max_length=100, blank=True, editable=False)
    birthday_unit_price = models.PositiveIntegerField(null=True, editable=False)

    @property
    def return_unit_price(self):
        return self.price if self.birthday_unit_price is None else self.birthday_unit_price

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name='Заказ',
    )

    product_title = models.CharField(
        max_length=180,
        verbose_name='Товар',
    )

    variant_title = models.CharField(
        max_length=80,
        blank=True,
        verbose_name='Вариант',
    )

    product_api_id = models.CharField(
        max_length=80,
        blank=True,
        verbose_name='ID товара в API',
    )

    saby_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='Saby ID',
    )

    quantity = models.PositiveIntegerField(
        default=1,
        verbose_name='Количество',
    )

    price = models.PositiveIntegerField(
        default=0,
        verbose_name='Цена',
    )

    total_price = models.PositiveIntegerField(
        default=0,
        verbose_name='Сумма',
    )

    class Meta:
        verbose_name = 'Позиция заказа'
        verbose_name_plural = 'Позиции заказа'

    def __str__(self):
        return f'{self.product_title} × {self.quantity}'


class OrderReturn(models.Model):
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name='returns',
        verbose_name='Заказ',
    )
    comment = models.TextField(
        blank=True,
        verbose_name='Комментарий',
    )
    products_total = models.PositiveIntegerField(
        default=0,
        verbose_name='Сумма возвращённых товаров',
    )
    bonus_earned_reversed = models.PositiveIntegerField(
        default=0,
        verbose_name='Снято начисленных бонусов',
    )
    bonus_spent_restored = models.PositiveIntegerField(
        default=0,
        verbose_name='Возвращено списанных бонусов',
    )
    bonuses_applied = models.BooleanField(
        default=False,
        verbose_name='Бонусы по возврату применены',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания',
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Возврат по заказу'
        verbose_name_plural = 'Возвраты по заказам'

    def __str__(self):
        return f'Возврат #{self.id} по заказу #{self.order_id}'


class OrderReturnItem(models.Model):
    order_return = models.ForeignKey(
        OrderReturn,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name='Возврат',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='return_items',
        verbose_name='Позиция заказа',
    )
    quantity = models.PositiveIntegerField(
        default=1,
        verbose_name='Количество',
    )
    product_title = models.CharField(
        max_length=180,
        verbose_name='Товар',
    )
    price = models.PositiveIntegerField(
        default=0,
        verbose_name='Цена',
    )
    total_price = models.PositiveIntegerField(
        default=0,
        verbose_name='Сумма',
    )

    class Meta:
        verbose_name = 'Позиция возврата'
        verbose_name_plural = 'Позиции возврата'

    def __str__(self):
        return f'{self.product_title} × {self.quantity}'


class DeliveryZone(models.Model):
    class PricingMode(models.TextChoices):
        TIERED = 'tiered', 'По сумме заказа'
        FIXED = 'fixed', 'Фиксированная'
        FREE = 'free', 'Бесплатно'

    code = models.SlugField(
        max_length=50,
        unique=True,
        verbose_name='Код (для API)',
    )
    title = models.CharField(
        max_length=120,
        verbose_name='Название',
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активна',
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='Порядок',
    )
    pricing_mode = models.CharField(
        max_length=20,
        choices=PricingMode.choices,
        default=PricingMode.FIXED,
        verbose_name='Тип тарифа',
    )
    fixed_price = models.PositiveIntegerField(
        default=0,
        verbose_name='Фиксированная цена',
    )
    requires_address = models.BooleanField(
        default=True,
        verbose_name='Нужен адрес',
    )
    default_locality = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='Населённый пункт по умолчанию',
    )
    lead_minutes = models.PositiveIntegerField(
        default=90,
        verbose_name='Мин. время до доставки (мин)',
    )
    checkout_description = models.TextField(
        blank=True,
        verbose_name='Описание в оформлении заказа',
        help_text='Для актуальной цены используйте {{delivery_tariff:код_зоны}}, например {{delivery_tariff:ozersk}}. Остальной текст можно редактировать.',
    )

    class Meta:
        ordering = ['sort_order', 'id']
        verbose_name = 'Зона доставки'
        verbose_name_plural = 'Зоны доставки'

    def __str__(self):
        return self.title


class DeliveryPriceTier(models.Model):
    zone = models.ForeignKey(
        DeliveryZone,
        on_delete=models.CASCADE,
        related_name='price_tiers',
        verbose_name='Зона',
    )
    min_cart_total = models.PositiveIntegerField(
        verbose_name='Сумма заказа от (₽)',
    )
    price = models.PositiveIntegerField(
        verbose_name='Цена доставки (₽)',
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='Порядок',
    )

    class Meta:
        ordering = ['sort_order', 'min_cart_total']
        verbose_name = 'Тариф доставки'
        verbose_name_plural = 'Тарифы доставки'

    def __str__(self):
        return f'{self.zone.title}: от {self.min_cart_total} ₽ — {self.price} ₽'


class DeliveryInfoSection(models.Model):
    class SectionType(models.TextChoices):
        INFO = 'info', 'Информация'
        WARNING = 'warning', 'Важно'

    title = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Заголовок',
    )
    content = models.TextField(
        verbose_name='Текст',
        help_text='Автоматические тарифы: {{delivery_tariff:ozersk}}, {{delivery_tariff:promploshadka}}, {{delivery_tariff:tatysh}}. Вместо метки приложение получит актуальные цены.',
    )
    section_type = models.CharField(
        max_length=20,
        choices=SectionType.choices,
        default=SectionType.INFO,
        verbose_name='Тип',
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='Порядок',
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активна',
    )

    class Meta:
        ordering = ['sort_order', 'id']
        verbose_name = 'Блок «Доставка и оплата»'
        verbose_name_plural = 'Блоки «Доставка и оплата»'

    def __str__(self):
        return self.title or f'Блок #{self.id}'
