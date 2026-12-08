# catalogo/webhook_views.py
"""Endpoint de webhook para recibir eventos de Stripe — W16."""

import logging
import stripe
from django.conf import settings
from django.db.models import F
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from productos.models import Producto
from ventas.models import Pedido
from ventas.tasks import enviar_confirmacion_pedido  # <-- IMPORTANTE W16

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def stripe_webhook(request) -> HttpResponse:
    """Recibe y procesa eventos de Stripe."""
    payload    = request.body
    sig_header = request.META.get('HTTP_STRIPE_SIGNATURE', '')

    try:
        event = stripe.Webhook.construct_event(
            payload=payload, sig_header=sig_header, secret=settings.STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        logger.warning('Webhook: payload inválido recibido.')
        return HttpResponse('Payload inválido.', status=400)
    except stripe.error.SignatureVerificationError:
        logger.warning('Webhook: firma inválida — posible ataque.')
        return HttpResponse('Firma inválida.', status=400)

    if hasattr(event, 'to_dict'):
        event = event.to_dict()

    tipo = event['type']
    logger.info(f'Webhook recibido: {tipo}')

    if tipo == 'payment_intent.succeeded':
        _manejar_pago_exitoso(event['data']['object'])
    elif tipo == 'payment_intent.payment_failed':
        _manejar_pago_fallido(event['data']['object'])

    return HttpResponse(status=200)


def _manejar_pago_exitoso(payment_intent: dict) -> None:
    """Procesa un pago confirmado por Stripe."""
    pedido_id = _extraer_pedido_id(payment_intent)
    if pedido_id is None:
        return

    try:
        pedido = Pedido.objects.get(pk=pedido_id)
    except Pedido.DoesNotExist:
        logger.error(f'Webhook: Pedido {pedido_id} no encontrado en BD.')
        return

    if pedido.estado != 'pagado':
        pedido.estado = 'pagado'
        pedido.save(update_fields=['estado'])
        logger.info(f'Pedido {pedido.numero_pedido} actualizado a "pagado".')
        
        _descontar_stock(pedido)

        # ── DISPARAR TAREA DE CONFIRMACIÓN (W16) ──────────────────────
        # Un fallo del correo (SendGrid/Redis caído) NO debe devolver 500:
        # Stripe reintentaría el webhook, el pedido ya estaría 'pagado' y
        # el correo se perdería. El pedido queda con correo_enviado=False
        # y se puede reenviar desde Admin → Pedidos → "Enviar pendientes".
        try:
            enviar_confirmacion_pedido.delay(pedido.pk)
        except Exception as exc:
            logger.error(
                f'Webhook: no se pudo enviar la confirmación del pedido '
                f'{pedido.numero_pedido}: {exc}'
            )
        # ─────────────────────────────────────────────────────────────
    else:
        logger.info(f'Pedido {pedido.numero_pedido} ya estaba pagado — idempotente.')


def _manejar_pago_fallido(payment_intent: dict) -> None:
    """Procesa un pago fallido o rechazado."""
    pedido_id = _extraer_pedido_id(payment_intent)
    if pedido_id is None:
        return

    try:
        pedido = Pedido.objects.get(pk=pedido_id)
    except Pedido.DoesNotExist:
        return

    if pedido.estado == 'pendiente':
        pedido.estado = 'cancelado'
        pedido.save(update_fields=['estado'])
        logger.info(f'Pedido {pedido.numero_pedido} cancelado por pago fallido.')


def _extraer_pedido_id(payment_intent: dict) -> int | None:
    """Extrae el pedido_id del metadata del PaymentIntent."""
    metadata  = payment_intent.get('metadata', {})
    pedido_id = metadata.get('pedido_id')

    if not pedido_id:
        return None

    try:
        return int(pedido_id)
    except (ValueError, TypeError):
        return None


def _descontar_stock(pedido: Pedido) -> None:
    """Descuenta el stock de los productos del pedido."""
    items = pedido.items_snapshot or []

    for item in items:
        producto_id = item.get('producto_id')
        cantidad    = int(item.get('cantidad', 0))

        if not producto_id or cantidad <= 0:
            continue

        filas_actualizadas = Producto.objects.filter(
            pk=producto_id, stock__gte=cantidad
        ).update(stock=F('stock') - cantidad)

        if filas_actualizadas:
            logger.info(f'Stock decrementado: Producto {producto_id} - {cantidad} unidades.')
        else:
            logger.warning(f'Producto {producto_id}: stock insuficiente.')