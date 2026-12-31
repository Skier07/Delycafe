from django import forms
from django.contrib import admin
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from catalog.models import Product, ProductVariant
from .offers import available_products, combo_groups
from orders.services import OrderReturnError, rollback_order, settle_order_return

from .models import (
    BonusProgram, GiftRule, Combo, ComboSlot, DeliveryInfoSection, DeliveryPriceTier, DeliveryZone, MenuOffer, Order,
    OrderItem, OrderPause, OrderReturn, OrderReturnItem,
)


@admin.register(OrderPause)
class OrderPauseAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'status', 'starts_at', 'ends_at')
    list_filter = ('enabled',)
    fieldsets = (
        ('Перерыв в приёме заказов', {
            'description': (
                'Время по Екатеринбургу. Перерыв действует с указанной минуты для доставки и самовывоза. '
                'Меню, история и ранее оформленные заказы остаются доступны. '
                'По окончании перерыва действует обычный график кухни. '
                'Уведомление при оформлении формируется автоматически.'
            ),
            'fields': ('title', 'enabled', 'starts_at', 'ends_at'),
        }),
    )

    @admin.display(description='Состояние')
    def status(self, obj):
        now = timezone.now()
        if not obj.enabled:
            return 'Отключён'
        if now < obj.starts_at:
            return 'Запланирован'
        if now < obj.ends_at:
            return 'Действует сейчас'
        return 'Завершён'


class ExistingProductsOnly:
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.many_to_many and field:
            field.widget.can_add_related = False
        return field


class ComboVisibility:
    @admin.display(description='Комбо в приложении')
    def visibility(self, obj):
        if not obj or not obj.pk:
            return 'Статус появится после сохранения.'
        if not obj.enabled:
            return 'Выключено'
        groups = combo_groups(obj)
        if len(groups) < 2:
            return 'Скрыто. Добавьте минимум две группы.'
        missing = [label for label, products in groups if not products]
        if missing:
            return ('Скрыто. Нет доступных товаров в группах «' + '», «'.join(missing)
                    + '». Проверьте публикацию, время заказа, цены и коды Saby.')
        return 'Показывается · ' + ' · '.join(f'{label} ({len(products)})' for label, products in groups)


class ComboSlotInline(ExistingProductsOnly, admin.StackedInline):
    model = ComboSlot
    filter_horizontal = ('products',)
    min_num = 2
    extra = 0

    def get_formset(self, request, obj=None, **kwargs):
        return super().get_formset(request, obj, validate_min=True, **kwargs)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        kwargs['queryset'] = Product.objects.select_related('category').order_by('category__title', 'title')
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        field.label_from_instance = lambda p: f'{p.category.title} · {p.title}'
        return field


@admin.register(Combo)
class ComboAdmin(ComboVisibility, admin.ModelAdmin):
    list_display = ('title', 'percent', 'visibility')
    readonly_fields = ('visibility',)
    inlines = [ComboSlotInline]


def gift_problem(product):
    if product.category.title != 'Пицца':
        return 'другая категория'
    if not product.category.is_active or not product.category.show_in_app:
        return 'категория скрыта'
    if not product.is_active:
        return 'товар выключен'
    if not product.has_variants:
        return 'выключен выбор размера'
    active = [v for v in product.small_sizes if v.is_active]
    if not active:
        return 'нет активного размера «Маленькая»'
    if not any(v.saby_id for v in active):
        return 'у маленькой пиццы нет кода Saby'
    if not any(v.saby_id and v.price > 0 for v in active):
        return 'нет положительной цены у размера с кодом Saby'
    return ''


def gift_label(product):
    problem = gift_problem(product)
    if problem:
        return f'№{product.pk} · {product.title} — {problem}'
    size = next(v for v in product.small_sizes if v.is_active and v.saby_id and v.price > 0)
    return f'{product.title} · №{product.pk} · {size.price} ₽'


class MenuOfferForm(forms.ModelForm):
    class Meta:
        model = MenuOffer
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'gifts' not in self.fields:
            return
        field = self.fields['gifts']
        eligible = Q(
            category__title='Пицца', category__is_active=True, category__show_in_app=True,
            is_active=True, has_variants=True, variants__title='Маленькая',
            variants__is_active=True, variants__saby_id__gt=0, variants__price__gt=0,
        )
        # Retain saved or just-submitted rows so staff can identify and remove stale choices.
        if self.instance.pk:
            eligible |= Q(pk__in=self.instance.gifts.values('pk'))
        if self.is_bound:
            submitted = field.widget.value_from_datadict(self.data, self.files, self.add_prefix('gifts'))
            eligible |= Q(category__title='Пицца', pk__in=[
                int(v) for v in submitted or [] if str(v).isdecimal() and len(str(v)) <= 18
            ])
        field.queryset = Product.objects.filter(eligible).distinct().select_related('category').prefetch_related(
            Prefetch('variants', queryset=ProductVariant.objects.filter(title='Маленькая'),
                     to_attr='small_sizes'),
        ).order_by('title', 'pk')
        field.label_from_instance = gift_label
        field.help_text = 'Справа оставьте пиццы для акции. Указана обычная цена маленькой пиццы. В подарок она стоит 0 ₽.'

    def clean_gifts(self):
        gifts = self.cleaned_data['gifts']
        if self.cleaned_data.get('gift_enabled'):
            if not gifts:
                raise forms.ValidationError('Выберите хотя бы одну пиццу для подарка.')
            errors = [gift_label(p) for p in gifts if gift_problem(p)]
            if errors:
                raise forms.ValidationError(['Перенесите эти позиции влево или исправьте их в каталоге.', *errors])
        return gifts


@admin.register(MenuOffer)
class MenuOfferAdmin(ExistingProductsOnly, admin.ModelAdmin):
    form = MenuOfferForm
    filter_horizontal = ('gifts',)
    list_display = ('__str__', 'gift_enabled', 'availability')
    readonly_fields = ('availability',)

    @admin.display(description='В приложении')
    def availability(self, obj):
        if not obj or not obj.pk or not obj.gift_enabled:
            return 'Выключено'
        count = len(available_products(obj.gifts, 'Пицца'))
        return f'Доступно пицц на выбор — {count}' if count else 'Скрыто. Нет доступных пицц.'

    fieldsets = (
        ('Подарок', {
            'description': (
                'Одна маленькая пицца за 0 ₽ при покупке двух или более больших пицц. '
                'Списание и начисление настраиваются в разделе «Бонусная программа».'
            ),
            'fields': ('gift_enabled', 'availability', 'gifts'),
        }),
    )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not MenuOffer.objects.exists()


@admin.register(BonusProgram)
class BonusProgramAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'enabled', 'earn_percent', 'max_spend_percent', 'pickup_discount_percent', 'birthday_percent')
    fieldsets = (
        ('Бонусы', {'fields': ('enabled', 'earn_percent', 'max_spend_percent'),
                    'description': 'Отключение сохраняет баланс. Скидки продолжают действовать. Максимум списания 99%.'}),
        ('Скидки', {'fields': ('pickup_discount_percent', 'birthday_percent', ('days_before', 'days_after')),
                    'description': '0% отключает скидку. Скидка на день рождения заменяет скидку на самовывоз.'}),
        ('Совместимость', {
            'fields': (
                ('gift_spend', 'gift_earn'),
                ('combo_spend', 'combo_earn'),
                ('birthday_spend', 'birthday_earn'),
            ),
            'description': (
                'Если одна из акций запрещает операцию, запрет действует на весь заказ. '
                'Настройки дня рождения действуют при применении скидки именинника, '
                'включая дни до и после даты рождения.'
            ),
        }),
    )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not BonusProgram.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.pk = 1
        super().save_model(request, obj, form, change)


class GiftRuleForm(forms.ModelForm):
    weekdays = forms.TypedMultipleChoiceField(
        label='Дни недели', coerce=int, required=False, widget=forms.CheckboxSelectMultiple,
        choices=list(enumerate(('Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'), 1)),
        help_text='Оставьте пустым для всех дней.',
    )

    class Meta:
        model = GiftRule
        fields = '__all__'
        widgets = {name: forms.Select(choices=[('', 'Как в бонусной программе'), ('True', 'Разрешить'),
                                               ('False', 'Запретить')]) for name in ('allow_spend', 'allow_earn')}

    def clean(self):
        data = super().clean()
        for kind in ('date', 'time'):
            start, end = data.get('start_' + kind), data.get('end_' + kind)
            if start and end and (start > end or (kind == 'time' and start == end)):
                self.add_error('end_' + kind, 'Проверьте начало и конец периода.')
        choices = data.get('gifts')
        if choices and data.get('enabled'):
            size = data.get('gift_size')
            for product in choices:
                if product.has_variants:
                    variants = product.variants.filter(is_active=True, saby_id__gt=0, price__gt=0)
                    valid = (variants.filter(title=size) if size else variants).exists()
                else:
                    valid = not size and product.saby_id and product.price > 0
                if not valid or not product.is_active or not product.category.is_active or not product.category.show_in_app:
                    self.add_error('gifts', f'{product.title} — проверьте доступность, размер, цену и код Saby.')
        return data


@admin.register(GiftRule)
class GiftRuleAdmin(ExistingProductsOnly, admin.ModelAdmin):
    form = GiftRuleForm
    filter_horizontal = ('categories', 'products', 'gifts')
    list_display = ('title', 'enabled', 'min_total', 'limit', 'start_date', 'end_date')
    list_filter = ('enabled', 'first_only')
    fieldsets = (
        ('Карточка в корзине', {'fields': ('title', 'enabled', 'description', 'banner')}),
        ('Условия', {'fields': ('min_total', 'first_only', 'categories', 'products', 'size', 'quantity'),
                     'description': 'Все условия действуют одновременно. Считаются товары из указанных категорий или списка. '
                                    'Комбо входит в сумму. Для условия по количеству или виду товара блюда из комбо не учитываются.'}),
        ('Подарок', {'fields': ('gifts', 'gift_size', 'limit')}),
        ('Расписание по Екатеринбургу', {'fields': (('start_date', 'end_date'), 'weekdays', ('start_time', 'end_time')),
                                         'description': 'Пустые поля не ограничивают период. Время в пределах одного дня.'}),
        ('Совместимость', {'fields': ('stackable', 'allow_combo', 'allow_spend', 'allow_earn'),
                           'description': 'Совмещение подарков разрешите у обеих акций. Старая акция на пиццу всегда отдельная.'}),
    )

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name in ('products', 'gifts'):
            field.queryset = field.queryset.select_related('category').order_by('category__title', 'title')
            field.label_from_instance = lambda p: f'{p.category.title} · {p.title} · №{p.pk}'
        return field


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False

    fields = (
        'offer_label',
        'product_title',
        'variant_title',
        'saby_id',
        'quantity',
        'price',
        'total_price',
    )

    readonly_fields = fields


class OrderReturnInline(admin.TabularInline):
    model = OrderReturn
    extra = 0
    can_delete = False
    show_change_link = True

    fields = (
        'id',
        'products_total',
        'bonus_earned_reversed',
        'bonus_spent_restored',
        'bonuses_applied',
        'created_at',
    )

    readonly_fields = fields


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'phone',
        'customer_name',
        'customer',
        'delivery_type',
        'payment_type',
        'payment_status',
        'payment_amount',
        'products_total',
        'delivery_price',
        'discount_amount',
        'bonus_spent',
        'bonus_earned',
        'total_price',
        'status',
        'saby_order_number',
        'saby_sale_id',
        'saby_payment_registered',
        'bonus_compensated',
        'created_at',
    )

    list_display_links = (
        'id',
        'phone',
    )

    list_editable = (
        'payment_status',
        'status',
    )

    list_filter = (
        'status',
        'payment_status',
        'delivery_type',
        'payment_type',
        'first_order_discount_applied',
        'bonus_compensated',
        'created_at',
    )

    search_fields = (
        'phone',
        'customer_name',
        'customer__phone',
        'customer__name',
        'address',
        'comment',
        'payment_external_id',
    )

    readonly_fields = (
        'customer',
        'phone',
        'customer_name',
        'delivery_type',
        'address',
        'delivery_time_type',
        'delivery_time',
        'payment_type',
        'payment_amount',
        'payment_provider',
        'payment_external_id',
        'payment_url',
        'saby_order_number',
        'saby_sale_id',
        'saby_external_id',
        'saby_payment_registered',
        'saby_bonus_applied',
        'saby_dispatch_error',
        'saby_payment_error',
        'admin_email_sent_at',
        'paid_at',
        'comment',
        'products_total',
        'delivery_price',
        'discount_amount',
        'bonus_spent',
        'bonus_earned',
        'bonus_compensated',
        'birthday_offer',
        'first_order_discount_applied',
        'total_price',
        'created_at',
        'updated_at',
    )

    @admin.display(description='Скидка ко дню рождения')
    def birthday_offer(self, obj):
        return f'{obj.birthday_percent}% · {obj.birthday_year} г. · Проверить паспорт' if obj.birthday_year else '—'

    fieldsets = (
        (
            'Клиент',
            {
                'fields': (
                    'customer',
                    'phone',
                    'customer_name',
                ),
            },
        ),
        (
            'Доставка',
            {
                'fields': (
                    'delivery_type',
                    'address',
                    'delivery_time_type',
                    'delivery_time',
                ),
            },
        ),
        (
            'Оплата и сумма',
            {
                'fields': (
                    'payment_type',
                    'payment_status',
                    'payment_amount',
                    'payment_provider',
                    'payment_external_id',
                    'payment_url',
                    'paid_at',
                    'products_total',
                    'delivery_price',
                    'discount_amount',
                    'birthday_offer',
                    'bonus_spent',
                    'bonus_earned',
                    'bonus_compensated',
                    'first_order_discount_applied',
                    'total_price',
                ),
            },
        ),
        (
            'Интеграция Saby',
            {
                'fields': (
                    'saby_order_number',
                    'saby_sale_id',
                    'saby_external_id',
                    'saby_payment_registered',
                    'saby_bonus_applied',
                    'saby_dispatch_error',
                    'saby_payment_error',
                    'admin_email_sent_at',
                ),
            },
        ),
        (
            'Статус заказа',
            {
                'fields': (
                    'status',
                ),
            },
        ),
        (
            'Комментарий',
            {
                'fields': (
                    'comment',
                ),
            },
        ),
        (
            'Служебная информация',
            {
                'fields': (
                    'created_at',
                    'updated_at',
                ),
            },
        ),
    )

    actions = (
        'mark_as_paid',
        'mark_as_unpaid',
        'mark_as_failed',
        'mark_as_refunded',
    )

    inlines = [
        OrderItemInline,
        OrderReturnInline,
    ]

    list_select_related = (
        'customer',
    )

    date_hierarchy = 'created_at'

    @admin.action(description='Пометить выбранные заказы как оплаченные')
    def mark_as_paid(self, request, queryset):
        from orders.services import confirm_order_paid

        updated_count = 0

        for order in queryset:
            confirm_order_paid(order)
            updated_count += 1

        self.message_user(
            request,
            f'Оплачено и отправлено в Saby (где возможно): {updated_count}',
        )

    @admin.action(description='Пометить выбранные заказы как ожидающие оплаты')
    def mark_as_unpaid(self, request, queryset):
        updated_count = queryset.update(
            payment_status=Order.PaymentStatus.UNPAID,
            paid_at=None,
        )

        self.message_user(
            request,
            f'Заказов ожидают оплату: {updated_count}',
        )

    @admin.action(description='Пометить выбранные заказы как ошибка оплаты')
    def mark_as_failed(self, request, queryset):
        updated_count = queryset.update(
            payment_status=Order.PaymentStatus.FAILED,
            paid_at=None,
        )

        self.message_user(
            request,
            f'Заказов с ошибкой оплаты: {updated_count}',
        )

    @admin.action(
        description='Полный возврат: refunded + отмена + откат бонусов',
    )
    def mark_as_refunded(self, request, queryset):
        updated_count = 0

        for order in queryset:
            with transaction.atomic():
                locked = Order.objects.select_for_update().get(pk=order.pk)
                locked.payment_status = Order.PaymentStatus.REFUNDED
                if locked.status != Order.Status.CANCELED:
                    locked.status = Order.Status.CANCELED
                locked.save(
                    update_fields=[
                        'payment_status',
                        'status',
                        'updated_at',
                    ],
                )
                rollback_order(locked)
                updated_count += 1

        self.message_user(
            request,
            f'Полный возврат с откатом бонусов: {updated_count}',
        )

    def save_model(self, request, obj, form, change):
        previous_status = None
        previous_payment = None

        if change:
            previous = (
                Order.objects.filter(pk=obj.pk)
                .values('status', 'payment_status')
                .first()
            )
            if previous:
                previous_status = previous['status']
                previous_payment = previous['payment_status']

        if (
            obj.payment_status == Order.PaymentStatus.PAID
            and obj.paid_at is None
        ):
            obj.paid_at = timezone.now()

        if obj.payment_status in (
            Order.PaymentStatus.UNPAID,
            Order.PaymentStatus.FAILED,
        ):
            obj.paid_at = None

        if (
            previous_payment != Order.PaymentStatus.REFUNDED
            and obj.payment_status == Order.PaymentStatus.REFUNDED
            and obj.status != Order.Status.CANCELED
        ):
            obj.status = Order.Status.CANCELED

        super().save_model(
            request,
            obj,
            form,
            change,
        )

        if (
            previous_status != Order.Status.CANCELED
            and obj.status == Order.Status.CANCELED
        ):
            rollback_order(obj)
        elif (
            previous_payment != Order.PaymentStatus.REFUNDED
            and obj.payment_status == Order.PaymentStatus.REFUNDED
        ):
            rollback_order(obj)


class OrderReturnItemInline(admin.TabularInline):
    model = OrderReturnItem
    extra = 1

    fields = (
        'order_item',
        'quantity',
        'product_title',
        'price',
        'total_price',
    )

    readonly_fields = (
        'product_title',
        'price',
        'total_price',
    )

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == 'order_item' and field is not None:
            order_id = request.resolver_match.kwargs.get('object_id')
            parent_order = request.GET.get('order')
            if parent_order:
                field.queryset = OrderItem.objects.filter(order_id=parent_order)
            elif order_id:
                try:
                    ret = OrderReturn.objects.get(pk=order_id)
                    field.queryset = OrderItem.objects.filter(
                        order_id=ret.order_id,
                    )
                except OrderReturn.DoesNotExist:
                    pass
        return field


@admin.register(OrderReturn)
class OrderReturnAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'products_total',
        'bonus_earned_reversed',
        'bonus_spent_restored',
        'bonuses_applied',
        'created_at',
    )
    list_filter = ('bonuses_applied', 'created_at')
    search_fields = ('order__id', 'order__phone', 'comment')
    readonly_fields = (
        'products_total',
        'bonus_earned_reversed',
        'bonus_spent_restored',
        'bonuses_applied',
        'created_at',
    )
    autocomplete_fields = ('order',)
    inlines = [OrderReturnItemInline]

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        order_return = form.instance
        if order_return.bonuses_applied:
            return

        for row in order_return.items.select_related('order_item'):
            if row.order_item_id and (
                not row.product_title or row.price == 0
            ):
                item = row.order_item
                row.product_title = item.product_title
                row.price = item.return_unit_price
                row.total_price = row.price * row.quantity
                row.save(
                    update_fields=[
                        'product_title',
                        'price',
                        'total_price',
                    ],
                )

        try:
            settle_order_return(order_return)
        except OrderReturnError as exc:
            self.message_user(request, str(exc), level='ERROR')
        except Exception as exc:
            self.message_user(
                request,
                f'Не удалось применить бонусы возврата: {exc}',
                level='ERROR',
            )


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'product_title',
        'variant_title',
        'saby_id',
        'quantity',
        'price',
        'total_price',
    )

    search_fields = (
        'product_title',
        'variant_title',
        'saby_id',
        'order__phone',
    )

    list_filter = (
        'order__status',
        'order__payment_status',
    )

    list_select_related = (
        'order',
    )


class DeliveryPriceTierInline(admin.TabularInline):
    model = DeliveryPriceTier
    template = 'admin/orders/deliverypricetier/tabular.html'
    extra = 1
    ordering = ('sort_order', 'min_cart_total')
    fields = (
        'min_cart_total',
        'price',
        'sort_order',
    )


@admin.register(DeliveryZone)
class DeliveryZoneAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'code',
        'pricing_mode',
        'fixed_price',
        'requires_address',
        'is_active',
        'sort_order',
    )
    list_editable = (
        'is_active',
        'sort_order',
    )
    list_filter = (
        'is_active',
        'pricing_mode',
        'requires_address',
    )
    search_fields = (
        'title',
        'code',
    )
    ordering = (
        'sort_order',
        'id',
    )
    inlines = [DeliveryPriceTierInline]
    fieldsets = (
        (
            'Основные',
            {
                'fields': (
                    'title',
                    'code',
                    'is_active',
                    'sort_order',
                ),
            },
        ),
        (
            'Тариф',
            {
                'description': (
                    '«По сумме заказа» — используются строки таблицы «Тарифы доставки» ниже. '
                    '«Фиксированная» — используется только поле «Фиксированная цена». '
                    '«Бесплатно» — доставка стоит 0 ₽. '
                    'Стоимость доставки добавляется при оформлении после выбора зоны, '
                    'а не к сумме товаров в корзине. '
                    'В режиме native цены синхронизируются из районов доставки Saby. '
                    'Меняйте их в Saby: ручные правки тарифов здесь будут заменены синхронизацией. '
                    'В описании используйте {{delivery_tariff:код_зоны}} для автоматического текста цен.'
                ),
                'fields': (
                    'pricing_mode',
                    'fixed_price',
                ),
            },
        ),
        (
            'Оформление заказа',
            {
                'fields': (
                    'requires_address',
                    'default_locality',
                    'lead_minutes',
                    'checkout_description',
                ),
            },
        ),
    )


@admin.register(DeliveryInfoSection)
class DeliveryInfoSectionAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'section_type',
        'is_active',
        'sort_order',
    )
    list_editable = (
        'is_active',
        'sort_order',
    )
    list_filter = (
        'section_type',
        'is_active',
    )
    search_fields = (
        'title',
        'content',
    )
    ordering = (
        'sort_order',
        'id',
    )
