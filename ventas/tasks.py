# ventas/tasks.py
"""Tareas asíncronas de la app ventas — W17.

W17 implementa el envío real de correos con django-anymail + SendGrid.

Idempotencia:
    Pedido.correo_enviado=True previene envíos duplicados si la tarea
    se llama más de una vez para el mismo pedido.
"""
import logging
from decimal import Decimal
from django.urls import reverse

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    name='ventas.enviar_confirmacion_pedido',
)
def enviar_confirmacion_pedido(self, pedido_id: int) -> dict:
    """Envía el correo de confirmación de pedido al cliente.

    Garantías:
        - Idempotente: si correo_enviado=True, aborta sin error.
        - Retry automático hasta 3 veces en caso de fallo de SendGrid.

    Args:
        pedido_id: ID del Pedido confirmado.

    Returns:
        dict con estado, pedido_id y correo del destinatario.
    """
    from configuracion.models import ConfiguracionERP  # import local
    from ventas.models        import Pedido             # import local

    try:
        pedido = Pedido.objects.select_related('cliente').get(pk=pedido_id)
    except Pedido.DoesNotExist:
        logger.error(
            f'[correo_confirmacion] Pedido {pedido_id} no existe.'
        )
        return {'estado': 'error', 'razon': 'Pedido no encontrado'}

    # ── Verificación de idempotencia ────────────────────────────────────
    if pedido.correo_enviado:
        logger.info(
            f'[correo_confirmacion] Pedido {pedido.numero_pedido}: '
            f'correo ya enviado anteriormente — skip.'
        )
        return {
            'estado':    'skip',
            'pedido_id': pedido_id,
            'razon':     'correo ya enviado',
        }

    config = ConfiguracionERP.get_instance()

    # ── Construir contexto del correo ───────────────────────────────────
    items = pedido.items_snapshot or []
    url_pedido = f"{settings.SITE_URL}/ventas/{pedido.pk}/"

    contexto = {
        'pedido':     pedido,
        'config':     config,
        'items':      items,
        'url_pedido': url_pedido,
    }

    # ── Renderizar templates ────────────────────────────────────────────
    # render_to_string sin request (las tareas Celery no tienen request)
    asunto     = (
        f'Confirmación de pedido {pedido.numero_pedido} '
        f'— {config.nombre_empresa}'
    )
    texto_plano = render_to_string(
        'emails/confirmacion_pedido.txt', contexto
    )
    html_body   = render_to_string(
        'emails/confirmacion_pedido.html', contexto
    )

    # ── Construir el correo ────────────────────────────────────────────
    correo_destino = pedido.cliente.correo
    correo_origen  = settings.DEFAULT_FROM_EMAIL

    # Validación para evitar errores de encabezado SMTPAPI en SendGrid
    # Los clientes sin email reciben "usuario@erp.local" (ver checkout_utils):
    # SendGrid lo acepta sin error pero nunca llega, así que lo rechazamos aquí.
    if (not correo_destino or '@' not in correo_destino
            or correo_destino.lower().endswith('.local')):
        logger.warning(
            f'[correo_confirmacion] Pedido {pedido.numero_pedido}: el cliente '
            f'{pedido.cliente.nombre} no tiene un correo real ({correo_destino!r}). '
            f'Agrega su email en Admin → Clientes y reenvía.'
        )
        return {'estado': 'error',
                'razon': f'el cliente no tiene un correo real ({correo_destino})'}

    mensaje = EmailMultiAlternatives(
        subject      = asunto,
        body         = texto_plano,      # versión texto plano (fallback)
        from_email   = correo_origen,
        to           = [correo_destino],
    )
    mensaje.attach_alternative(html_body, 'text/html')

    # ── Enviar y manejar errores ───────────────────────────────────────
    try:
        mensaje.send()
        logger.info(
            f'[correo_confirmacion] Correo enviado a {correo_destino} '
            f'para pedido {pedido.numero_pedido}.'
        )

        # Marcar como enviado para evitar duplicados
        pedido.correo_enviado = True
        pedido.save(update_fields=['correo_enviado'])

        return {
            'estado':    'ok',
            'pedido_id': pedido_id,
            'correo':    correo_destino,
        }

    except Exception as exc:
        logger.error(
            f'[correo_confirmacion] Error al enviar correo para pedido '
            f'{pedido.numero_pedido}: {exc}'
        )
        # En modo eager (sin Redis) no hay cola donde reprogramar el
        # reintento: self.retry() solo lanzaría Retry hacia la vista.
        # El pedido queda con correo_enviado=False para reenviarlo desde
        # Admin → Pedidos → "Enviar pendientes".
        if self.request.is_eager:
            return {
                'estado':    'error',
                'pedido_id': pedido_id,
                'razon':     str(exc),
            }
        # Con worker real: reintento automático (hasta max_retries=3)
        raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))


@shared_task(
    bind=True,
    max_retries=1,
    name='ventas.verificar_stock_bajo',
)
def verificar_stock_bajo(self, umbral: int = 5) -> dict:
    """Verifica productos con stock bajo y envía alerta al admin.

    W17: Si hay productos bajo el umbral, envía correo a ADMINS[0].

    Args:
        umbral: cantidad mínima antes de alertar (default: 5).

    Returns:
        dict con conteo y lista de productos con stock bajo.
    """
    from productos.models import Producto   # import local

    productos_bajos = list(
        Producto.objects
        .select_related('categoria')
        .filter(activo=True, stock__lt=umbral)
        .values('pk', 'nombre', 'stock', 'categoria__nombre')
        .order_by('stock')
    )

    if not productos_bajos:
        logger.info(
            f'[stock_bajo] Todos los productos tienen stock ≥ {umbral}. OK.'
        )
        return {'umbral': umbral, 'total': 0, 'productos_bajos': []}

    logger.warning(
        f'[stock_bajo] {len(productos_bajos)} producto(s) con stock < {umbral}.'
    )

    # Enviar alerta por correo si hay administradores configurados
    correo_enviado = False
    if settings.ADMINS:
        correo_enviado = _enviar_alerta_stock(productos_bajos, umbral)

    return {
        'umbral':          umbral,
        'total':           len(productos_bajos),
        'productos_bajos': productos_bajos,
        'correo_enviado':  correo_enviado,
        'destinatario':    settings.ADMINS[0][1] if settings.ADMINS else None,
    }


def _enviar_alerta_stock(productos_bajos: list, umbral: int) -> bool:
    """Envía el correo de alerta de stock al primer administrador.

    Args:
        productos_bajos: lista de dicts con nombre, stock y categoría.
        umbral:          umbral mínimo configurado.
    """
    from configuracion.models import ConfiguracionERP   # import local

    config = ConfiguracionERP.get_instance()
    fecha  = timezone.now().strftime('%d/%m/%Y %H:%M')

    url_admin = f"{settings.SITE_URL}/admin/productos/producto/"

    contexto = {
        'productos_bajos':  productos_bajos,
        'total_productos':  len(productos_bajos),
        'umbral':           umbral,
        'fecha':            fecha,
        'url_admin':        url_admin,
        'config':           config,
    }

    asunto      = (
        f'[ALERTA] {len(productos_bajos)} producto(s) con stock < {umbral}'
    )
    texto_plano = render_to_string('emails/alerta_stock.txt',  contexto)
    html_body   = render_to_string('emails/alerta_stock.html', contexto)

    admin_nombre, admin_correo = settings.ADMINS[0]

    mensaje = EmailMultiAlternatives(
        subject    = asunto,
        body       = texto_plano,
        from_email = settings.DEFAULT_FROM_EMAIL,
        to         = [admin_correo],
    )
    mensaje.attach_alternative(html_body, 'text/html')

    try:
        mensaje.send()
        logger.info(
            f'[stock_bajo] Alerta enviada a {admin_correo}. '
            f'{len(productos_bajos)} productos.'
        )
        return True
    except Exception as exc:
        logger.error(f'[stock_bajo] Error al enviar alerta: {exc}')
        return False
        
# ── W18: reporte diario (Celery Beat) ─────────────────────────────────────

@shared_task(
    bind=True,
    max_retries=2,
    name='ventas.reporte_ventas_diario',
)
def reporte_ventas_diario(self) -> dict:
    """Genera y envía el reporte diario de ventas al administrador.

    Se ejecuta automáticamente todos los días a la hora de
    settings.REPORTE_DIARIO_HORA (default 08:00, hora de México)
    mediante Celery Beat (configurado en CELERY_BEAT_SCHEDULE).

    Cálculos realizados en SQL (no en Python) para máxima eficiencia:
        - Total de pedidos pagados hoy
        - Total facturado (suma de total_pagado)
        - Top 5 productos por ingreso del día

    Returns:
        dict con total_pedidos, total_facturado y top_productos.
    """
    from decimal import Decimal

    from django.db.models import (
        DecimalField, ExpressionWrapper, F, Sum,
    )
    from django.utils import timezone

    from configuracion.models import ConfiguracionERP   # import local
    from ventas.models        import DetalleVenta, Pedido  # import local

    hoy    = timezone.localdate()
    config = ConfiguracionERP.get_instance()

    # ── 1. KPIs del día ───────────────────────────────────────────────
    pedidos_hoy = Pedido.objects.filter(
        fecha_pedido__date=hoy,
        estado='pagado'
    )
    total_pedidos   = pedidos_hoy.count()
    total_facturado = pedidos_hoy.aggregate(
        total=Sum('total_pagado')
    )['total'] or Decimal('0.00')

    # ── 2. Top 5 productos por ingreso del día ─────────────────────────
    # Dos fuentes: ventas internas (DetalleVenta) y compras de la tienda
    # en línea (Pedido.items_snapshot). El checkout NO crea Venta, así
    # que sin la segunda fuente las compras en línea nunca aparecían.
    acumulado = {}   # nombre → {'unidades': int, 'ingreso': Decimal}

    internas = (
        DetalleVenta.objects
        .filter(venta__fecha__date=hoy)
        .values(nombre=F('producto__nombre'))
        .annotate(
            unidades=Sum('cantidad'),
            ingreso=Sum(
                ExpressionWrapper(
                    F('cantidad') * F('precio_unitario'),
                    output_field=DecimalField(max_digits=12, decimal_places=2)
                )
            )
        )
    )
    for fila in internas:
        dato = acumulado.setdefault(
            fila['nombre'], {'unidades': 0, 'ingreso': Decimal('0.00')}
        )
        dato['unidades'] += fila['unidades'] or 0
        dato['ingreso']  += fila['ingreso'] or Decimal('0.00')

    for pedido in pedidos_hoy.only('items_snapshot'):
        for item in _items_con_subtotal(pedido.items_snapshot):
            dato = acumulado.setdefault(
                item.get('nombre', '¿?'),
                {'unidades': 0, 'ingreso': Decimal('0.00')},
            )
            dato['unidades'] += item['cantidad']
            dato['ingreso']  += item['subtotal']

    top_productos = sorted(
        (
            {'nombre': nombre, 'unidades': d['unidades'],
             'ingreso': str(d['ingreso'].quantize(Decimal('0.01')))}
            for nombre, d in acumulado.items()
        ),
        key=lambda x: Decimal(x['ingreso']),
        reverse=True,
    )[:5]

    logger.info(
        f'[reporte_diario] {hoy}: {total_pedidos} pedidos, '
        f'${total_facturado} facturados, '
        f'{len(top_productos)} productos top.'
    )

    # ── 3. Enviar correo al admin si está configurado ──────────────────
    correo_enviado = False
    if settings.ADMINS:
        correo_enviado = _enviar_reporte_ventas(
            hoy, total_pedidos, total_facturado, top_productos, config
        )

    return {
        'fecha':           str(hoy),
        'total_pedidos':   total_pedidos,
        'total_facturado': str(total_facturado),
        'top_productos':   top_productos,
        'correo_enviado':  correo_enviado,
        'destinatario':    settings.ADMINS[0][1] if settings.ADMINS else None,
    }


def _enviar_reporte_ventas(
    fecha, total_pedidos, total_facturado, top_productos, config
) -> bool:
    """Envía el reporte diario al primer administrador configurado.

    Args:
        fecha:           Objeto date del día reportado.
        total_pedidos:   Número de pedidos pagados.
        total_facturado: Decimal con la suma total.
        top_productos:   Lista de dicts con nombre, unidades, ingreso.
        config:          Instancia de ConfiguracionERP.
    """
    url_admin = _url_absoluta('admin:ventas_pedido_changelist')
    fecha_str = fecha.strftime('%d/%m/%Y')

    contexto = {
        'fecha':           fecha_str,
        'config':          config,
        'total_pedidos':   total_pedidos,
        'total_facturado': total_facturado,
        'top_productos':   top_productos,
        'url_admin':       url_admin,
        'hora_programada': settings.REPORTE_DIARIO_HORA,
    }

    asunto      = f'Reporte de ventas del {fecha_str} — {config.nombre_empresa}'
    texto_plano = render_to_string('emails/reporte_ventas.txt',  contexto)
    html_body   = render_to_string('emails/reporte_ventas.html', contexto)

    admin_nombre, admin_correo = settings.ADMINS[0]

    mensaje = EmailMultiAlternatives(
        subject    = asunto,
        body       = texto_plano,
        from_email = settings.DEFAULT_FROM_EMAIL,
        to         = [admin_correo],
    )
    mensaje.attach_alternative(html_body, 'text/html')

    try:
        mensaje.send()
        logger.info(f'[reporte_diario] Reporte enviado a {admin_correo}.')
        return True
    except Exception as exc:
        logger.error(f'[reporte_diario] Error al enviar reporte: {exc}')
        return False


# ── Reporte de stock completo (botón del admin de Productos) ──────────────

@shared_task(name='ventas.reporte_stock')
def reporte_stock(umbral: int = 5) -> dict:
    """Envía al administrador el inventario de productos activos.

    A diferencia de verificar_stock_bajo (que solo avisa si hay faltantes),
    este reporte se envía SIEMPRE: lista todos los productos activos,
    ordenados de menor a mayor stock, marcando los que están bajo el umbral.
    """
    from configuracion.models import ConfiguracionERP   # import local
    from productos.models     import Producto           # import local

    productos = list(
        Producto.objects
        .filter(activo=True)
        .order_by('stock', 'nombre')
        .values('pk', 'nombre', 'stock', 'categoria__nombre')
    )
    for p in productos:
        p['bajo'] = p['stock'] < umbral
    total_bajos = sum(1 for p in productos if p['bajo'])

    if not settings.ADMINS:
        return {'estado': 'error', 'razon': 'no hay ADMIN_EMAIL configurado',
                'total': len(productos), 'total_bajos': total_bajos}

    config = ConfiguracionERP.get_instance()
    contexto = {
        'productos':   productos,
        'total':       len(productos),
        'total_bajos': total_bajos,
        'umbral':      umbral,
        'fecha':       timezone.localtime().strftime('%d/%m/%Y %H:%M'),
        'url_admin':   _url_absoluta('admin:productos_producto_changelist'),
        'config':      config,
    }
    asunto = (
        f'Reporte de stock — {len(productos)} productos, '
        f'{total_bajos} con stock < {umbral}'
    )
    admin_correo = settings.ADMINS[0][1]
    mensaje = EmailMultiAlternatives(
        subject    = asunto,
        body       = render_to_string('emails/reporte_stock.txt', contexto),
        from_email = settings.DEFAULT_FROM_EMAIL,
        to         = [admin_correo],
    )
    mensaje.attach_alternative(
        render_to_string('emails/reporte_stock.html', contexto), 'text/html'
    )
    try:
        mensaje.send()
    except Exception as exc:
        logger.error(f'[reporte_stock] Error al enviar reporte: {exc}')
        return {'estado': 'error', 'razon': str(exc),
                'total': len(productos), 'total_bajos': total_bajos}

    logger.info(f'[reporte_stock] Reporte enviado a {admin_correo}.')
    return {'estado': 'ok', 'destinatario': admin_correo,
            'total': len(productos), 'total_bajos': total_bajos}


# ── Recibo de un pedido (acción del admin de Pedidos) ─────────────────────

def _es_correo_real(correo: str) -> bool:
    """Descarta vacíos y los placeholder usuario@erp.local del checkout."""
    return bool(correo) and '@' in correo and not correo.lower().endswith('.local')


@shared_task(name='ventas.enviar_recibo_pedido')
def enviar_recibo_pedido(pedido_id: int) -> dict:
    """Envía al cliente el recibo de su pedido.

    A diferencia de la confirmación, se puede mandar las veces que se
    necesite (p. ej. el cliente lo perdió) y NO modifica correo_enviado.
    """
    from configuracion.models import ConfiguracionERP   # import local
    from ventas.models        import Pedido             # import local

    try:
        pedido = Pedido.objects.select_related('cliente').get(pk=pedido_id)
    except Pedido.DoesNotExist:
        return {'estado': 'error', 'razon': 'Pedido no encontrado'}

    correo_destino = pedido.cliente.correo
    if not _es_correo_real(correo_destino):
        return {'estado': 'error', 'pedido_id': pedido_id,
                'razon': f'el cliente no tiene un correo real ({correo_destino})'}

    config   = ConfiguracionERP.get_instance()
    items    = _items_con_subtotal(pedido.items_snapshot)
    subtotal = sum((i['subtotal'] for i in items), Decimal('0.00'))
    total    = pedido.total_pagado if pedido.total_pagado is not None else subtotal
    contexto = {
        'pedido':   pedido,
        'config':   config,
        'items':    items,
        'subtotal': subtotal.quantize(Decimal('0.01')),
        'iva':      (total - subtotal).quantize(Decimal('0.01')),
        'total':    total,
    }
    mensaje = EmailMultiAlternatives(
        subject    = f'Recibo del pedido {pedido.numero_pedido} — {config.nombre_empresa}',
        body       = render_to_string('emails/recibo_pedido.txt', contexto),
        from_email = settings.DEFAULT_FROM_EMAIL,
        to         = [correo_destino],
    )
    mensaje.attach_alternative(
        render_to_string('emails/recibo_pedido.html', contexto), 'text/html'
    )
    try:
        mensaje.send()
    except Exception as exc:
        logger.error(f'[recibo] Error al enviar recibo de {pedido.numero_pedido}: {exc}')
        return {'estado': 'error', 'pedido_id': pedido_id, 'razon': str(exc)}

    logger.info(f'[recibo] Recibo de {pedido.numero_pedido} enviado a {correo_destino}.')
    return {'estado': 'ok', 'pedido_id': pedido_id, 'correo': correo_destino}

# ── FUNCIONES AUXILIARES (W18) ──────────────────────────────────────────

def _items_con_subtotal(items_snapshot):
    """Convierte el snapshot del carrito en una lista con subtotales."""
    if not items_snapshot:
        return []
    
    resultado = []
    for item in items_snapshot:
        try:
            cantidad = int(item.get('cantidad', 0))
            precio = Decimal(str(item.get('precio', '0.00')))
            subtotal = precio * cantidad
            resultado.append({
                'nombre': item.get('nombre', 'Producto'),
                'cantidad': cantidad,
                'precio': str(precio),
                'subtotal': subtotal
            })
        except (ValueError, TypeError):
            continue
    return resultado


def _url_absoluta(nombre_vista: str, kwargs: dict = None) -> str:
    """Genera una URL absoluta a partir del nombre de la vista."""
    try:
        ruta = reverse(nombre_vista, kwargs=kwargs)
        return f'{settings.SITE_URL}{ruta}'
    except Exception:
        return '#'
        