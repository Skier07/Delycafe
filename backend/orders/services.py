import logging
import json
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from catalog.services.saby_catalog_service import SabyCatalogService
from customers.models import BonusTransaction
from orders.delivery_schedule import min_delivery_datetime
from orders.models import Order
from orders.saby_delivery_address import verified_address

logger = logging.getLogger(__name__)


class SabyOrderError(Exception):
    """Ошибка создания заказа в Saby Presto."""


class OrderReturnError(Exception):
    """Ошибка частичного возврата заказа."""


def rollback_order(order: Order):
    """
    Полный откат бонусов по заказу (отмена / полный возврат).

    Учитывает уже оформленные частичные возвраты: откатывает только остаток
    начисления и невозвращённую часть списания.
    """
    from customers.models import Customer
    from orders.models import OrderReturn

    if order.bonus_compensated:
        return

    if order.customer_id is None:
        return

    with transaction.atomic():
        # Нельзя select_related('customer'): nullable FK даёт LEFT JOIN,
        # а PostgreSQL запрещает FOR UPDATE на nullable стороне join.
        locked_order = Order.objects.select_for_update().get(pk=order.pk)

        if locked_order.bonus_compensated:
            return

        customer = (
            Customer.objects.select_for_update()
            .get(pk=locked_order.customer_id)
        )

        already_reversed = (
            OrderReturn.objects.filter(order_id=locked_order.id)
            .aggregate(total=Sum('bonus_earned_reversed'))
            .get('total')
            or 0
        )
        already_restored = (
            OrderReturn.objects.filter(order_id=locked_order.id)
            .aggregate(total=Sum('bonus_spent_restored'))
            .get('total')
            or 0
        )

        earn_to_claw = max(int(locked_order.bonus_earned or 0) - already_reversed, 0)
        spent_to_restore = max(int(locked_order.bonus_spent or 0) - already_restored, 0)

        if earn_to_claw > 0:
            earn_was_credited = BonusTransaction.objects.filter(
                customer=customer,
                order_id=locked_order.id,
                transaction_type=BonusTransaction.TransactionType.EARN,
            ).exists()

            if earn_was_credited:
                customer.bonus_balance = max(
                    0,
                    customer.bonus_balance - earn_to_claw,
                )

                BonusTransaction.objects.create(
                    customer=customer,
                    transaction_type=BonusTransaction.TransactionType.REFUND,
                    amount=-earn_to_claw,
                    order_id=locked_order.id,
                    comment=(
                        f'Отмена заказа №{locked_order.id}. '
                        f'Отмена начисления бонусов.'
                    ),
                )

        if spent_to_restore > 0:
            customer.bonus_balance += spent_to_restore

            BonusTransaction.objects.create(
                customer=customer,
                transaction_type=BonusTransaction.TransactionType.REFUND,
                amount=spent_to_restore,
                order_id=locked_order.id,
                comment=(
                    f'Отмена заказа №{locked_order.id}. '
                    f'Возврат списанных бонусов.'
                ),
            )

        if locked_order.first_order_discount_applied:
            completed_discount_orders = (
                Order.objects.filter(
                    customer=customer,
                    first_order_discount_applied=True,
                    status=Order.Status.DONE,
                )
                .exclude(id=locked_order.id)
                .exists()
            )

            if not completed_discount_orders:
                customer.first_order_discount_available = True
                customer.first_order_discount_used = False

        customer.save()

        locked_order.bonus_compensated = True
        locked_order.save(update_fields=['bonus_compensated'])

        order.bonus_compensated = True


def format_phone_for_saby(phone: str) -> str:
    digits = ''.join(char for char in str(phone or '') if char.isdigit())

    if len(digits) == 11 and digits.startswith('8'):
        digits = '7' + digits[1:]

    if len(digits) == 10:
        digits = '7' + digits

    if len(digits) == 11 and digits.startswith('7'):
        return f'+{digits}'

    return str(phone or '').strip()


from orders.delivery_pricing import get_default_locality, get_delivery_zone_title


def build_saby_comment(order: Order) -> str:
    """Комментарий для операторов Saby Presto (время, тип доставки, клиент)."""
    lines = [
        f'Доставка: {get_delivery_zone_title(order.delivery_type)}',
    ]

    if (
        order.delivery_time_type == Order.DeliveryTimeType.BY_TIME
        and order.delivery_time
    ):
        lines.append(
            f'Время: Ко времени {order.delivery_time.strip()}'
        )
    else:
        lines.append('Время: Как можно скорее')

    if order.discount_amount > 0:
        if order.birthday_year:
            lines.append(f'День рождения −{order.birthday_percent}% (в ценах позиций): −{order.discount_amount} ₽. Проверьте паспорт.')
        elif order.delivery_type == Order.DeliveryType.PICKUP:
            lines.append(
                f'Скидка самовывоза {order.pickup_percent}% (в ценах позиций): −{order.discount_amount} ₽'
            )
        else:
            lines.append(f'Скидка: −{order.discount_amount} ₽')

    if order.bonus_spent > 0:
        lines.append(
            f'Бонусы Деликафе: списано {order.bonus_spent} баллов = '
            f'скидка {order.bonus_spent} ₽ (учтена в ценах товаров)'
        )

    lines.append('Источник: приложение Delycafe')
    if order.pk:
        for label, title, quantity in order.items.exclude(offer_label='').values_list(
            'offer_label', 'product_title', 'quantity',
        ):
            lines.append(f'{label} · {title} × {quantity}')

    header = '\n'.join(lines)
    customer_comment = (order.comment or '').strip()

    if customer_comment:
        return f'{header}\n---\n{customer_comment}'

    return header


def order_already_in_saby(order: Order) -> bool:
    return bool(order.saby_sale_id or order.saby_order_number)


def saby_external_id(order: Order) -> str:
    return (order.saby_external_id or str(order.id)).strip()


def save_saby_order_response(order: Order, saby_response: dict) -> None:
    order_number = (
        saby_response.get('orderNumber')
        or saby_response.get('order_number')
    )
    sale_id = (
        saby_response.get('sale_id')
        or saby_response.get('saleId')
    )
    # saleKey — UUID для проверки продажи и register-payment.
    external_id = (
        saby_response.get('saleKey')
        or saby_response.get('sale_key')
        or saby_response.get('externalId')
        or saby_response.get('external_id')
    )

    update_fields = []

    if order_number is not None and str(order_number).strip():
        order.saby_order_number = str(order_number)
        update_fields.append('saby_order_number')

    if sale_id is not None and str(sale_id).strip():
        order.saby_sale_id = str(sale_id)
        update_fields.append('saby_sale_id')

    if external_id is not None and str(external_id).strip():
        order.saby_external_id = str(external_id)
        update_fields.append('saby_external_id')

    if update_fields:
        order.saby_dispatch_error = ''
        update_fields.append('saby_dispatch_error')
        order.save(update_fields=update_fields)


def register_saby_payment(order: Order) -> dict | None:
    try:
        return _register_saby_payment_atomic(order)
    except SabyOrderError as exc:
        # Save after the inner transaction rolled back, otherwise the error is lost.
        Order.objects.filter(pk=order.pk).update(saby_payment_error=str(exc))
        raise


def _register_saby_payment_atomic(order: Order) -> dict | None:
    """Регистрирует задание на чек или подтверждает уже завершённую оплату.

    Принятие задания не подтверждает фискализацию и выход бумажного чека.
    """
    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.status == Order.Status.CANCELED or locked_order.bonus_compensated:
            raise SabyOrderError('Заказ требует ручной сверки перед регистрацией чека.')

        if locked_order.saby_payment_registered:
            logger.info(
                'Order #%s Saby payment already registered, skipping',
                locked_order.id,
            )
            return None

        if locked_order.payment_status != Order.PaymentStatus.PAID:
            logger.warning(
                'Order #%s is not paid, skipping Saby payment registration',
                locked_order.id,
            )
            return None

        if not order_already_in_saby(locked_order):
            raise SabyOrderError(
                'Нельзя зарегистрировать оплату в Saby: заказ ещё не создан.'
            )

        try:
            SabyOrderService().apply_bonuses(locked_order)
            locked_order.refresh_from_db()
            response = SabyOrderService().register_payment(locked_order)
        except SabyOrderError as exc:
            locked_order.saby_payment_error = str(exc)
            locked_order.save(
                update_fields=['saby_payment_error', 'updated_at'],
            )
            raise

        locked_order.saby_payment_registered = True
        locked_order.saby_payment_error = ''
        locked_order.save(
            update_fields=[
                'saby_payment_registered',
                'saby_payment_error',
                'updated_at',
            ]
        )
        order_pk = locked_order.pk

    # Локальный ledger: начисляем бонусы в приложении (идемпотентно).
    paid_order = Order.objects.get(pk=order_pk)
    _record_bonus_earn(paid_order)

    return response


def _try_register_saby_payment(order: Order) -> None:
    try:
        register_saby_payment(order)
    except SabyOrderError:
        logger.exception(
            'Failed to register Saby payment for order #%s',
            order.id,
        )


def _record_bonus_earn(order: Order) -> None:
    """Начисляет бонусы на локальный баланс после успешной оплаты."""
    from customers.models import Customer

    if (
        order.payment_status != Order.PaymentStatus.PAID
        or order.bonus_earned <= 0
        or order.customer_id is None
    ):
        return

    with transaction.atomic():
        customer = (
            Customer.objects.select_for_update()
            .get(pk=order.customer_id)
        )

        already_recorded = BonusTransaction.objects.filter(
            customer_id=customer.pk,
            order_id=order.id,
            transaction_type=BonusTransaction.TransactionType.EARN,
        ).exists()

        if already_recorded:
            return

        BonusTransaction.objects.create(
            customer=customer,
            transaction_type=BonusTransaction.TransactionType.EARN,
            amount=order.bonus_earned,
            order_id=order.id,
            comment=(
                f'Начисление {order.bonus_earned} бонусов ({order.earn_percent}%) '
                f'по заказу #{order.id}'
            ),
        )
        customer.bonus_balance += order.bonus_earned
        customer.save(update_fields=['bonus_balance', 'updated_at'])


def apply_partial_order_return(
    order: Order,
    items: list[tuple],
    *,
    comment: str = '',
):
    """
    Частичный возврат позиций с пропорциональным откатом бонусов.

    items: список (OrderItem | id, quantity).
    """
    from customers.models import Customer
    from orders.models import OrderItem, OrderReturn, OrderReturnItem

    if not items:
        raise OrderReturnError('Нужна хотя бы одна позиция возврата')

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)

        if locked_order.bonus_compensated:
            raise OrderReturnError(
                'Заказ уже полностью компенсирован — частичный возврат невозможен',
            )

        if locked_order.payment_status not in (
            Order.PaymentStatus.PAID,
            Order.PaymentStatus.REFUNDED,
        ):
            raise OrderReturnError('Возврат только для оплаченных заказов')

        already_reversed = (
            OrderReturn.objects.filter(order_id=locked_order.id)
            .aggregate(total=Sum('bonus_earned_reversed'))
            .get('total')
            or 0
        )
        already_restored = (
            OrderReturn.objects.filter(order_id=locked_order.id)
            .aggregate(total=Sum('bonus_spent_restored'))
            .get('total')
            or 0
        )

        remaining_earn = max(
            int(locked_order.bonus_earned or 0) - already_reversed,
            0,
        )
        remaining_spent = max(
            int(locked_order.bonus_spent or 0) - already_restored,
            0,
        )

        products_base = locked_order.return_products_base
        returned_sum = 0
        normalized: list[tuple[OrderItem, int]] = []

        for raw_item, qty in items:
            qty = int(qty)
            if qty <= 0:
                raise OrderReturnError('Количество возврата должно быть > 0')

            if isinstance(raw_item, OrderItem):
                order_item = raw_item
            else:
                order_item = OrderItem.objects.get(pk=raw_item)

            if order_item.order_id != locked_order.id:
                raise OrderReturnError(
                    f'Позиция #{order_item.id} не принадлежит заказу',
                )

            already_qty = (
                OrderReturnItem.objects.filter(order_item_id=order_item.id)
                .aggregate(total=Sum('quantity'))
                .get('total')
                or 0
            )
            if already_qty + qty > order_item.quantity:
                raise OrderReturnError(
                    f'По позиции «{order_item.product_title}» можно вернуть '
                    f'ещё {order_item.quantity - already_qty} шт.',
                )

            line_total = order_item.return_unit_price * qty
            returned_sum += line_total
            normalized.append((order_item, qty))

        earn_reverse = 0
        if remaining_earn > 0 and locked_order.customer_id:
            earn_was_credited = BonusTransaction.objects.filter(
                customer_id=locked_order.customer_id,
                order_id=locked_order.id,
                transaction_type=BonusTransaction.TransactionType.EARN,
            ).exists()
            if earn_was_credited:
                earn_reverse = min(
                    remaining_earn,
                    locked_order.bonus_earned * returned_sum // products_base,
                )

        spent_restore = 0
        if remaining_spent > 0:
            spent_restore = min(
                remaining_spent,
                locked_order.bonus_spent * returned_sum // products_base,
            )

        order_return = OrderReturn.objects.create(
            order=locked_order,
            comment=comment or '',
            products_total=returned_sum,
            bonus_earned_reversed=earn_reverse,
            bonus_spent_restored=spent_restore,
            bonuses_applied=True,
        )

        for order_item, qty in normalized:
            OrderReturnItem.objects.create(
                order_return=order_return,
                order_item=order_item,
                quantity=qty,
                product_title=order_item.product_title,
                price=order_item.return_unit_price,
                total_price=order_item.return_unit_price * qty,
            )

        if locked_order.customer_id and (earn_reverse or spent_restore):
            customer = (
                Customer.objects.select_for_update()
                .get(pk=locked_order.customer_id)
            )
            if earn_reverse > 0:
                customer.bonus_balance = max(
                    0,
                    customer.bonus_balance - earn_reverse,
                )
                BonusTransaction.objects.create(
                    customer=customer,
                    transaction_type=BonusTransaction.TransactionType.REFUND,
                    amount=-earn_reverse,
                    order_id=locked_order.id,
                    comment=(
                        f'Частичный возврат заказа №{locked_order.id}. '
                        f'Отмена начисления {earn_reverse} бонусов.'
                    ),
                )
            if spent_restore > 0:
                customer.bonus_balance += spent_restore
                BonusTransaction.objects.create(
                    customer=customer,
                    transaction_type=BonusTransaction.TransactionType.REFUND,
                    amount=spent_restore,
                    order_id=locked_order.id,
                    comment=(
                        f'Частичный возврат заказа №{locked_order.id}. '
                        f'Возврат {spent_restore} списанных бонусов.'
                    ),
                )
            customer.save(update_fields=['bonus_balance', 'updated_at'])

        return order_return


def settle_order_return(order_return) -> None:
    """Применяет бонусный откат к уже сохранённому возврату (админка)."""
    from customers.models import Customer
    from orders.models import OrderReturn, OrderReturnItem

    if order_return.pk is None:
        return

    with transaction.atomic():
        locked_return = (
            OrderReturn.objects.select_for_update().get(pk=order_return.pk)
        )
        if locked_return.bonuses_applied:
            return

        item_rows = list(
            OrderReturnItem.objects.filter(order_return_id=locked_return.pk)
            .select_related('order_item')
        )
        if not item_rows:
            return

        locked_order = Order.objects.select_for_update().get(
            pk=locked_return.order_id,
        )

        if locked_order.bonus_compensated:
            raise OrderReturnError(
                'Заказ уже полностью компенсирован — частичный возврат невозможен',
            )

        if locked_order.payment_status not in (
            Order.PaymentStatus.PAID,
            Order.PaymentStatus.REFUNDED,
        ):
            raise OrderReturnError('Возврат только для оплаченных заказов')

        other_returns = OrderReturn.objects.filter(
            order_id=locked_order.id,
        ).exclude(pk=locked_return.pk)

        already_reversed = (
            other_returns.aggregate(total=Sum('bonus_earned_reversed'))
            .get('total')
            or 0
        )
        already_restored = (
            other_returns.aggregate(total=Sum('bonus_spent_restored'))
            .get('total')
            or 0
        )

        remaining_earn = max(
            int(locked_order.bonus_earned or 0) - already_reversed,
            0,
        )
        remaining_spent = max(
            int(locked_order.bonus_spent or 0) - already_restored,
            0,
        )

        products_base = locked_order.return_products_base
        returned_sum = 0

        for row in item_rows:
            qty = int(row.quantity)
            if qty <= 0:
                raise OrderReturnError('Количество возврата должно быть > 0')

            order_item = row.order_item
            if order_item.order_id != locked_order.id:
                raise OrderReturnError(
                    f'Позиция #{order_item.id} не принадлежит заказу',
                )

            already_qty = (
                OrderReturnItem.objects.filter(order_item_id=order_item.id)
                .exclude(order_return_id=locked_return.pk)
                .aggregate(total=Sum('quantity'))
                .get('total')
                or 0
            )
            if already_qty + qty > order_item.quantity:
                raise OrderReturnError(
                    f'По позиции «{order_item.product_title}» можно вернуть '
                    f'ещё {order_item.quantity - already_qty} шт.',
                )

            returned_sum += order_item.return_unit_price * qty
            row.product_title = order_item.product_title
            row.price = order_item.return_unit_price
            row.total_price = row.price * qty
            row.save(
                update_fields=['product_title', 'price', 'total_price'],
            )

        earn_reverse = 0
        if remaining_earn > 0 and locked_order.customer_id:
            earn_was_credited = BonusTransaction.objects.filter(
                customer_id=locked_order.customer_id,
                order_id=locked_order.id,
                transaction_type=BonusTransaction.TransactionType.EARN,
            ).exists()
            if earn_was_credited:
                earn_reverse = min(
                    remaining_earn,
                    locked_order.bonus_earned * returned_sum // products_base,
                )

        spent_restore = 0
        if remaining_spent > 0:
            spent_restore = min(
                remaining_spent,
                locked_order.bonus_spent * returned_sum // products_base,
            )

        locked_return.products_total = returned_sum
        locked_return.bonus_earned_reversed = earn_reverse
        locked_return.bonus_spent_restored = spent_restore
        locked_return.bonuses_applied = True
        locked_return.save(
            update_fields=[
                'products_total',
                'bonus_earned_reversed',
                'bonus_spent_restored',
                'bonuses_applied',
            ],
        )

        if locked_order.customer_id and (earn_reverse or spent_restore):
            customer = (
                Customer.objects.select_for_update()
                .get(pk=locked_order.customer_id)
            )
            if earn_reverse > 0:
                customer.bonus_balance = max(
                    0,
                    customer.bonus_balance - earn_reverse,
                )
                BonusTransaction.objects.create(
                    customer=customer,
                    transaction_type=BonusTransaction.TransactionType.REFUND,
                    amount=-earn_reverse,
                    order_id=locked_order.id,
                    comment=(
                        f'Частичный возврат заказа №{locked_order.id}. '
                        f'Отмена начисления {earn_reverse} бонусов.'
                    ),
                )
            if spent_restore > 0:
                customer.bonus_balance += spent_restore
                BonusTransaction.objects.create(
                    customer=customer,
                    transaction_type=BonusTransaction.TransactionType.REFUND,
                    amount=spent_restore,
                    order_id=locked_order.id,
                    comment=(
                        f'Частичный возврат заказа №{locked_order.id}. '
                        f'Возврат {spent_restore} списанных бонусов.'
                    ),
                )
            customer.save(update_fields=['bonus_balance', 'updated_at'])

        order_return.bonuses_applied = True
        order_return.products_total = returned_sum
        order_return.bonus_earned_reversed = earn_reverse
        order_return.bonus_spent_restored = spent_restore



def _dispatch_order_to_saby_core(order: Order) -> dict | None:
    """Создаёт заказ в Saby. Вызывать только под блокировкой строки заказа."""
    if order.status == Order.Status.CANCELED or order.bonus_compensated:
        raise SabyOrderError('Оплата отменённого заказа требует ручной сверки; автоматическая отправка запрещена.')
    if order_already_in_saby(order):
        logger.info(
            'Order #%s already exists in Saby, skipping dispatch',
            order.id,
        )
        return None

    if order.payment_status != Order.PaymentStatus.PAID:
        logger.warning(
            'Order #%s is not paid yet, skipping Saby dispatch',
            order.id,
        )
        return None

    try:
        response = SabyOrderService().create_order(order)
        order.refresh_from_db()
        _try_register_saby_payment(order)
        return response
    except SabyOrderError as exc:
        order.saby_dispatch_error = str(exc)
        order.save(update_fields=['saby_dispatch_error', 'updated_at'])
        logger.exception('Failed to dispatch order #%s to Saby', order.id)
        raise


def dispatch_order_to_saby(order: Order) -> dict | None:
    """Отправляет оплаченный заказ в Saby. Повторный вызов безопасен."""
    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        return _dispatch_order_to_saby_core(locked_order)


def confirm_order_paid(order: Order) -> Order:
    """Фиксирует оплату и отправляет заказ в Saby."""
    order_id = order.pk

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order_id)
        if locked_order.payment_status == Order.PaymentStatus.REFUNDED:
            return locked_order
        update_fields = []

        if locked_order.payment_status != Order.PaymentStatus.PAID:
            locked_order.payment_status = Order.PaymentStatus.PAID
            update_fields.append('payment_status')

            if locked_order.status == Order.Status.NEW:
                locked_order.status = Order.Status.ACCEPTED
                update_fields.append('status')

            if not locked_order.paid_at:
                locked_order.paid_at = timezone.now()
                update_fields.append('paid_at')

        if update_fields:
            update_fields.append('updated_at')
            locked_order.save(update_fields=update_fields)

        retry_bonus = False
        if locked_order.status != Order.Status.CANCELED and not locked_order.bonus_compensated:
            try:
                _record_bonus_earn(locked_order)
            except Exception:
                # The bonus savepoint rolls back independently of payment confirmation.
                retry_bonus = True
                logger.exception('Bonus credit pending for order #%s', order_id)

    if locked_order.status == Order.Status.CANCELED or locked_order.bonus_compensated:
        locked_order.saby_payment_error = (
            'Получена поздняя оплата отменённого заказа. Требуется ручная сверка оплаты '
            'и возвращённых бонусов перед исполнением или возвратом денег.'
        )
        locked_order.save(update_fields=['saby_payment_error', 'updated_at'])
        logger.error('Late payment requires manual reconciliation for order #%s', order_id)
        return locked_order

    try:
        from orders.order_notification_service import try_send_admin_order_email

        try_send_admin_order_email(order_id)
    except Exception:
        logger.exception(
            'Failed to send admin email for order #%s after payment',
            order_id,
        )

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order_id)

        if not order_already_in_saby(locked_order):
            try:
                _dispatch_order_to_saby_core(locked_order)
            except SabyOrderError:
                pass
        elif not locked_order.saby_payment_registered:
            _try_register_saby_payment(locked_order)

    order = Order.objects.get(pk=order_id)
    if retry_bonus:
        _record_bonus_earn(order)

    if order_already_in_saby(order):
        try:
            from orders.saby_order_status_service import SabyOrderStatusService

            SabyOrderStatusService().sync_order_status(order)
        except Exception:
            logger.exception(
                'Failed to sync Saby status for order #%s after payment',
                order.id,
            )

    return order


def retry_pending_saby_dispatches(*, limit: int = 50) -> dict[str, int]:
    """Повторно отправляет в Saby оплаченные заказы без sale_id."""
    pending_orders = list(
        Order.objects.filter(
            payment_status=Order.PaymentStatus.PAID,
            saby_sale_id='',
            saby_order_number='',
        ).order_by('paid_at', 'created_at')[:limit]
    )

    success_count = 0
    failed_count = 0

    for order in pending_orders:
        try:
            dispatch_order_to_saby(order)
            success_count += 1
        except SabyOrderError:
            failed_count += 1

    return {
        'checked': len(pending_orders),
        'success': success_count,
        'failed': failed_count,
    }


def retry_pending_saby_payments(*, limit: int = 50) -> dict[str, int]:
    """Повторно регистрирует оплату в Saby для заказов без чека."""
    pending_orders = list(
        Order.objects.filter(
            payment_status=Order.PaymentStatus.PAID,
            saby_payment_registered=False,
        ).filter(
            Q(saby_sale_id__gt='') | Q(saby_order_number__gt=''),
        ).order_by('paid_at', 'created_at')[:limit]
    )

    success_count = 0
    failed_count = 0

    for order in pending_orders:
        try:
            register_saby_payment(order)
            success_count += 1
        except SabyOrderError:
            failed_count += 1

    return {
        'checked': len(pending_orders),
        'success': success_count,
        'failed': failed_count,
    }


class SabyOrderService:
    ORDER_URL = 'https://api.sbis.ru/retail/order/create'
    REGISTER_PAYMENT_URL = (
        'https://api.sbis.ru/retail/order/{external_id}/register-payment'
    )

    def create_order(self, order: Order) -> dict:
        nomenclatures = self._build_nomenclatures(order)

        if not nomenclatures:
            missing = [
                item.product_title
                for item in order.items.all()
                if not item.saby_id
            ]
            raise SabyOrderError(
                'Не удалось отправить заказ в Saby: у позиций нет saby_id. '
                f'Проверьте каталог: {", ".join(missing) or "нет позиций"}.'
            )

        payload = self._build_payload(order, nomenclatures)
        token = SabyCatalogService().get_token()

        delivery = payload['delivery']
        if 'district' in delivery:
            # Native only. Shipping is never added to nomenclatures, even on lookup failure.
            goods = (order.payment_amount or order.total_price) - order.delivery_price
            normalized, reason = verified_address(
                json.loads(delivery['addressJSON']), delivery['district'],
                goods, order.delivery_price, token,
            )
            if normalized:
                delivery['addressJSON'] = normalized
            logger.log(
                logging.INFO if normalized else logging.WARNING,
                'Saby delivery for order #%s: address=%s district=%s goods=%s fee=%s',
                order.pk, reason, delivery['district'], goods, order.delivery_price,
            )

        logger.info('Saby order create for order #%s', order.id)

        response = requests.post(
            self.ORDER_URL,
            headers={
                'X-SBISAccessToken': token,
                'Content-Type': 'application/json',
            },
            json=payload,
            timeout=60,
        )

        logger.info(
            'Saby order create response for order #%s: status=%s',
            order.id,
            response.status_code,
        )

        try:
            saby_response = response.json()
        except ValueError as exc:
            raise SabyOrderError(
                f'Saby вернул не-JSON ответ (HTTP {response.status_code}).'
            ) from exc

        if response.status_code >= 400:
            raise SabyOrderError(
                self._extract_error_message(saby_response, response.status_code)
            )

        if not isinstance(saby_response, dict) or saby_response.get('error') or saby_response.get('successFlag') is False:
            raise SabyOrderError('Saby сообщил об ошибке операции; успех не подтверждён.')

        result_code = saby_response.get('resultCode')
        if result_code not in (0, '0', None):
            raise SabyOrderError(
                self._extract_error_message(saby_response, response.status_code)
            )

        if result_code in (0, '0', None):
            save_saby_order_response(order, saby_response)
            logger.info(
                'Saby create totals for order #%s: totalPrice=%s totalSum=%s paid=%s',
                order.pk, saby_response.get('totalPrice'), saby_response.get('totalSum'),
                order.payment_amount or order.total_price,
            )

        order.refresh_from_db()

        if not order.saby_sale_id and not order.saby_order_number:
            raise SabyOrderError(
                self._extract_error_message(saby_response, response.status_code)
            )

        return saby_response

    def apply_bonuses(self, order: Order) -> dict:
        """Проверяет скидку локальной программы, уже переданную в cost позиций.

        Saby не ведёт бонусный баланс приложения. bonus-write-off здесь нельзя
        вызывать: он меняет баланс другой программы и может списать меньше.
        Проверяем и старые заказы с флагом, сохранённым прежней версией.
        """
        if not order_already_in_saby(order):
            raise SabyOrderError('Нельзя проверить скидку: заказ ещё не создан в Saby.')
        response = self.read_sale(order)
        self._assert_sale_total(order, response)
        order.saby_bonus_applied = True
        order.save(update_fields=['saby_bonus_applied', 'updated_at'])
        return response

    def register_payment(self, order: Order) -> dict:
        amount = order.payment_amount or order.total_price

        if amount <= 0:
            raise SabyOrderError(
                'Сумма оплаты для Saby должна быть больше 0.'
            )

        # Проверяем реальную сумму даже для заказов, созданных старой версией.
        self._assert_sale_total(order, self.read_sale(order))
        state = self._read_sale_resource(order, '/state')
        if self._has_completed_full_payment(state, amount):
            # Оплату могли завершить на кассе после исправления суммы вручную.
            # Восстанавливаем локальный флаг без повторного register-payment.
            logger.info('Order #%s payment already completed in Saby', order.id)
            return {'successFlag': True, 'alreadyRegistered': True}
        if state.get('payments') or state.get('payState') in (200, '200'):
            raise SabyOrderError(
                'В Saby уже есть оплата или задание на чек. '
                'Проверьте его результат перед повторной регистрацией.'
            )

        external_id = saby_external_id(order)
        payload = {
            'bankSum': amount,
            'paymentType': 'full',
        }

        retail_place = (getattr(settings, 'SABY_RETAIL_PLACE', '') or '').strip()
        if retail_place:
            payload['retailPlace'] = retail_place

        token = SabyCatalogService().get_token()
        url = self.REGISTER_PAYMENT_URL.format(external_id=external_id)

        logger.info(
            'Saby register-payment for order #%s',
            order.id,
        )

        response = requests.post(
            url,
            headers={
                'X-SBISAccessToken': token,
                'Content-Type': 'application/json',
            },
            json=payload,
            timeout=60,
        )

        logger.info(
            'Saby register-payment response for order #%s: status=%s',
            order.id,
            response.status_code,
        )

        try:
            saby_response = response.json()
        except ValueError as exc:
            raise SabyOrderError(
                'Saby вернул не-JSON ответ при регистрации оплаты '
                f'(HTTP {response.status_code}).'
            ) from exc

        if response.status_code >= 400:
            raise SabyOrderError(
                self._extract_error_message(saby_response, response.status_code)
            )

        if not isinstance(saby_response, dict) or saby_response.get('error') or saby_response.get('successFlag') is False:
            raise SabyOrderError('Saby сообщил об ошибке операции; успех не подтверждён.')

        result_code = saby_response.get('resultCode')
        if result_code not in (0, '0', None):
            raise SabyOrderError(
                self._extract_error_message(saby_response, response.status_code)
            )

        return saby_response

    def _has_completed_full_payment(self, state, amount):
        payments = state.get('payments')
        if (
            state.get('payState') not in (200, '200')
            or not isinstance(payments, list)
            or len(payments) != 1
        ):
            return False
        payment = payments[0]
        if (
            not isinstance(payment, dict)
            or payment.get('isClosed') is not True
            or payment.get('paymentType') != 'full'
        ):
            return False
        return self._money(payment.get('amount'), 'payments.amount') == Decimal(str(amount))

    def _build_nomenclatures(self, order: Order) -> list[dict]:
        """
        При самовывозе cost уже с зафиксированной скидкой — тот же алгоритм, что в
        приложении и OrderCreateSerializer (построчное округление вниз).

        Акция Saby «Скидка на самовывоз» на API-заказы обычно не срабатывает —
        урезание cost нужно, чтобы bankSum = итог продажи и чек АТОЛ закрывался.
        """
        from orders.promotions import discounted_unit_price

        nomenclatures = []
        apply_pickup_discount = (
            order.delivery_type == Order.DeliveryType.PICKUP
            and order.discount_amount > 0
            and order.pickup_percent > 0
        )

        for item in order.items.order_by('pk'):
            if not item.saby_id:
                raise SabyOrderError(
                    f'У позиции «{item.product_title}» нет saby_id. '
                    'Нельзя отправить в Saby неполный заказ.'
                )

            unit_cost = item.price
            if order.birthday_year:
                unit_cost = item.birthday_unit_price
                if unit_cost is None:
                    raise SabyOrderError('Не сохранена цена позиции со скидкой в день рождения.')
            elif apply_pickup_discount:
                unit_cost = discounted_unit_price(
                    item.price,
                    order.pickup_percent,
                )

            entry = {
                'id': item.saby_id,
                'priceListId': settings.SABY_PRICE_LIST_ID,
                'count': item.quantity,
                'name': item.product_title,
                'cost': unit_cost,
            }

            if item.variant_title:
                entry['name'] = (
                    f'{item.product_title} ({item.variant_title})'
                )

            nomenclatures.append(entry)

        nomenclatures = self._discount_local_bonuses(nomenclatures, order.bonus_spent)

        delivery_mode = getattr(settings, 'SABY_DELIVERY_MODE', 'item')
        if delivery_mode not in ('item', 'native'):
            raise SabyOrderError('SABY_DELIVERY_MODE должен быть item или native.')

        if order.delivery_price and delivery_mode == 'item':
            nom_number = getattr(settings, 'SABY_DELIVERY_NOM_NUMBER', '')
            if not nom_number:
                raise SabyOrderError(
                    'Не настроена услуга доставки: задайте SABY_DELIVERY_NOM_NUMBER '
                    'из каталога Saby. Заказ без оплаченной доставки не отправлен.'
                )
            nomenclatures.append({
                'nomNumber': nom_number,
                'priceListId': settings.SABY_PRICE_LIST_ID,
                'count': 1,
                # Направление остаётся в адресе и build_saby_comment(order).
                'name': 'Доставка',
                'cost': order.delivery_price,
            })

        expected = Decimal(order.payment_amount or order.total_price)
        actual = sum(Decimal(str(row['cost'])) * row['count'] for row in nomenclatures)
        if delivery_mode == 'native':
            # В этом режиме товары идут без услуги доставки. Saby начисляет
            # свой тариф; _assert_sale_total проверит фактический итог до чека.
            actual += Decimal(order.delivery_price)
        if actual != expected:
            raise SabyOrderError(
                f'Сумма товаров и доставки для Saby {actual} ₽ не совпадает с оплаченной суммой '
                f'{expected} ₽. Проверьте скидку и доставку.'
            )

        return nomenclatures

    @staticmethod
    def _discount_local_bonuses(rows, bonus_spent):
        """Распределяет фиксированную скидку в копейках только по товарам.

        Метод наибольших остатков сохраняет точную сумму. При неделимом
        количестве разбиваем строку на две цены с разницей в одну копейку.
        Расчёты целочисленные; float используется только для JSON API.
        """
        if not bonus_spent:
            return rows
        totals = [int(Decimal(str(row['cost'])) * 100) * row['count'] for row in rows]
        total = sum(totals)
        discount = int(bonus_spent) * 100
        if discount < 0 or discount > total or total <= 0:
            raise SabyOrderError('Бонусная скидка превышает стоимость товаров.')
        shares = [divmod(discount * amount, total) for amount in totals]
        discounts = [share[0] for share in shares]
        remainder = discount - sum(discounts)
        for index in sorted(range(len(rows)), key=lambda i: (-shares[i][1], i))[:remainder]:
            discounts[index] += 1
        result = []
        for row, amount, row_discount in zip(rows, totals, discounts):
            price, extra_units = divmod(amount - row_discount, row['count'])
            for cents, count in ((price, row['count'] - extra_units), (price + 1, extra_units)):
                if count:
                    result.append({**row, 'count': count, 'cost': cents / 100})
        return result

    @staticmethod
    def _money(value, field):
        try:
            result = Decimal(str(value))
            if not result.is_finite() or result < 0:
                raise ValueError
            return result
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise SabyOrderError(f'Saby не вернул корректное поле {field}.') from exc

    def _assert_sale_total(self, order, response):
        actual = self._money(response.get('totalPrice'), 'totalPrice')
        expected = Decimal(order.payment_amount or order.total_price)
        delivery = response.get('delivery')
        logger.log(
            logging.INFO if actual == expected else logging.WARNING,
            'Saby totals for order #%s: totalPrice=%s paid=%s delta=%s fee=%s district=%s',
            order.pk, actual, expected, actual - expected, order.delivery_price,
            delivery.get('district') if isinstance(delivery, dict) else None,
        )
        if actual != expected:
            raise SabyOrderError(
                f'Сумма Saby {actual} ₽, оплачено {expected} ₽. '
                f'Доставка {order.delivery_price} ₽, бонусы {order.bonus_spent} ₽. '
                'Регистрация чека остановлена до сверки.'
            )

    def _read_sale_resource(self, order, suffix=''):
        url = f'https://api.sbis.ru/retail/order/{saby_external_id(order)}{suffix}'
        try:
            response = requests.get(url, headers={
                'X-SBISAccessToken': SabyCatalogService().get_token(),
            }, timeout=30)
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise SabyOrderError('Не удалось проверить сумму/бонусы заказа Saby.') from exc
        if not isinstance(data, dict):
            raise SabyOrderError('Saby вернул неожиданный формат заказа.')
        if response.status_code >= 400 or data.get('error') or data.get('resultCode') not in (None, 0, '0'):
            raise SabyOrderError(self._extract_error_message(data, response.status_code))
        return data

    def read_sale(self, order):
        return self._read_sale_resource(order)

    def _build_payload(self, order: Order, nomenclatures: list[dict]) -> dict:
        is_pickup = order.delivery_type == Order.DeliveryType.PICKUP
        delivery_time = self._resolve_delivery_datetime(order)
        delivery = {
            # Saby требует флаг именно в delivery, не в корне запроса.
            'isPickup': is_pickup,
            'paymentType': 'online',
            # The API contract requires a JSON-encoded string, not a nested object.
            'addressJSON': json.dumps(
                self._build_delivery_address_json(order, is_pickup),
                ensure_ascii=False,
            ),
        }
        if not is_pickup and getattr(settings, 'SABY_DELIVERY_MODE', 'item') == 'native':
            districts = getattr(settings, 'SABY_DELIVERY_DISTRICT_IDS', {})
            district_id = districts.get(order.delivery_type)
            if type(district_id) is not int or district_id <= 0:
                raise SabyOrderError(
                    f'Не задан район Saby для зоны {order.delivery_type!r}. '
                    'Проверьте SABY_DELIVERY_DISTRICT_IDS перед отправкой заказа.'
                )
            delivery['district'] = district_id

        return {
            'product': 'delivery',
            'pointId': settings.SABY_POINT_ID,
            'externalId': saby_external_id(order),
            'comment': build_saby_comment(order),
            'customer': {
                'name': order.customer_name or 'Клиент',
                'phone': format_phone_for_saby(order.phone),
            },
            'datetime': delivery_time.strftime('%Y-%m-%d %H:%M:%S'),
            'nomenclatures': nomenclatures,
            'delivery': delivery,
        }

    def _build_delivery_address_json(
        self,
        order: Order,
        is_pickup: bool,
    ) -> dict:
        if is_pickup:
            return {
                'Address': 'Самовывоз',
                'isPickup': True,
            }

        locality = (
            order.address_locality
            or get_default_locality(order.delivery_type)
        )

        address_json = {
            'Locality': locality,
            'Address': order.address or 'Адрес не указан',
            'isPickup': False,
        }

        if order.address_entrance:
            address_json['Entrance'] = order.address_entrance

        if order.address_floor:
            address_json['Floor'] = order.address_floor

        if order.address_apartment:
            address_json['AptNum'] = order.address_apartment

        return address_json

    def _resolve_delivery_datetime(self, order: Order) -> datetime:
        if (
            order.delivery_time_type == Order.DeliveryTimeType.BY_TIME
            and order.delivery_time
        ):
            today = timezone.localdate()
            for fmt in ('%H:%M', '%H:%M:%S'):
                try:
                    parsed_time = datetime.strptime(
                        order.delivery_time.strip(),
                        fmt,
                    ).time()
                    return timezone.make_aware(
                        datetime.combine(today, parsed_time)
                    )
                except ValueError:
                    continue

        return min_delivery_datetime(
            timezone.localtime(),
            order.delivery_type,
        )

    def _extract_error_message(self, payload: dict, status_code: int) -> str:
        # Ошибки валидации Saby приходят в JSON-RPC error.details даже при HTTP 500.
        error = payload.get('error')
        error = error if isinstance(error, dict) else {}
        message = (
            error.get('details')
            or payload.get('errorMessage')
            or payload.get('message')
            or payload.get('detail')
            or payload.get('resultMessage')
            or error.get('message')
        )

        if message:
            return f'Saby отклонил заказ: {message}'

        return f'Saby отклонил заказ (HTTP {status_code}).'
