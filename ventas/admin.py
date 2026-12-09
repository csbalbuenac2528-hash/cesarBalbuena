# ventas/admin.py
"""Configuración del panel admin para la app ventas."""
from django.contrib import admin

from productos.models import Producto  # <-- Agregado para la acción de stock
from .models import DetalleVenta, Pedido, Venta


class DetalleVentaInline(admin.TabularInline):
    """Líneas de detalle dentro del admin de Venta."""

    model       = DetalleVenta
    extra       = 1            # mostrar 1 fila vacía para agregar
    fields      = ['producto', 'cantidad', 'precio_unitario']
    readonly_fields = []


@admin.register(Venta)
class VentaAdmin(admin.ModelAdmin):
    """Admin de ventas con detalles inline y total calculado."""

    list_display    = ['pk', 'cliente', 'fecha', 'total_admin']
    search_fields   = ['cliente__nombre', 'cliente__correo']
    readonly_fields = ['fecha']
    inlines         = [DetalleVentaInline]
    date_hierarchy  = 'fecha'

    @admin.display(description='Total ($)')
    def total_admin(self, obj: Venta) -> str:
        """Muestra el total calculado de la venta en la lista."""
        return f"${obj.total:.2f}"


@admin.register(DetalleVenta)
class DetalleVentaAdmin(admin.ModelAdmin):
    """Admin de líneas de detalle (vista independiente)."""

    list_display  = ['pk', 'venta', 'producto', 'cantidad',
                     'precio_unitario', 'subtotal_admin']
    search_fields = ['producto__nombre', 'venta__pk']
    readonly_fields = ['precio_unitario']

    @admin.display(description='Subtotal ($)')
    def subtotal_admin(self, obj: DetalleVenta) -> str:
        return f"${obj.subtotal:.2f}"


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    """Admin de pedidos de e-commerce."""

    list_display   = ['numero_pedido', 'cliente', 'estado',
                      'fecha_pedido', 'total_pagado', 'correo_enviado']
    search_fields  = ['numero_pedido', 'cliente__nombre']
    list_filter    = ['estado', 'correo_enviado']
    readonly_fields = ['fecha_pedido']
    actions        = ['reenviar_confirmacion', 'enviar_recibo']

    @admin.action(description='Enviar recibo al cliente (pedidos seleccionados)')
    def enviar_recibo(self, request, queryset):
        """Envía el recibo de cada pedido seleccionado al correo de su cliente.

        Se puede repetir las veces que haga falta: no toca correo_enviado.
        """
        from django.contrib import messages
        from ventas.tasks import enviar_recibo_pedido

        enviados = 0
        for pedido in queryset:
            try:
                resultado = enviar_recibo_pedido.apply(args=[pedido.pk]).get()
            except Exception as exc:
                resultado = {'estado': 'error', 'razon': str(exc)}
            if resultado.get('estado') == 'ok':
                enviados += 1
                self.message_user(
                    request,
                    f'{pedido.numero_pedido}: recibo enviado a {resultado["correo"]}.',
                    messages.SUCCESS,
                )
            else:
                self.message_user(
                    request,
                    f'{pedido.numero_pedido}: recibo NO enviado — {resultado.get("razon")}.',
                    messages.WARNING,
                )
        if queryset.count() > 1:
            self.message_user(request, f'Recibos enviados: {enviados} de {queryset.count()}.')

    @admin.action(description='Enviar correo de confirmación (pagados sin correo)')
    def reenviar_confirmacion(self, request, queryset):
        """Encola el correo de los pedidos pagados que aún no lo recibieron.

        Útil si el envío falló (p. ej. Redis/SendGrid caídos): Render Free
        no tiene Shell. La tarea es idempotente (correo_enviado).
        """
        from django.contrib import messages
        from ventas.tasks import enviar_confirmacion_pedido

        pendientes = queryset.filter(estado='pagado', correo_enviado=False)
        encolados, errores = 0, 0
        for pedido in pendientes:
            try:
                enviar_confirmacion_pedido.delay(pedido.pk)
                encolados += 1
            except Exception as exc:   # Redis caído, etc.
                errores += 1
                self.message_user(
                    request, f'{pedido.numero_pedido}: {exc}', messages.ERROR
                )
        omitidos = queryset.count() - pendientes.count()
        self.message_user(
            request,
            f'Correos encolados: {encolados}. Errores: {errores}. '
            f'Omitidos (no pagados o ya enviados): {omitidos}.',
            messages.SUCCESS if not errores else messages.WARNING,
        )

    # ── Botones de correo (lista de pedidos) ────────────────────────────
    change_list_template = 'admin/ventas/pedido/change_list.html'

    def get_list_display(self, request):
        return list(super().get_list_display(request)) + ['correo_cliente', 'boton_correo']

    @admin.display(description='Correo del cliente', ordering='cliente__correo')
    def correo_cliente(self, obj):
        from django.utils.html import format_html
        correo = obj.cliente.correo or ''
        if not correo or correo.lower().endswith('.local'):
            return format_html('<span style="color:#c00">⚠ sin correo real ({})</span>', correo or 'vacío')
        return correo

    @admin.display(description='Correo')
    def boton_correo(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html
        url = reverse('admin:ventas_pedido_enviar_correo', args=[obj.pk])
        texto = 'Reenviar' if obj.correo_enviado else 'Enviar'
        return format_html('<a class="button btn btn-sm btn-info" href="{}">{}</a>', url, texto)

    def get_urls(self):
        from django.urls import path
        propias = [
            path('enviar-pendientes/',
                 self.admin_site.admin_view(self.vista_enviar_pendientes),
                 name='ventas_pedido_enviar_pendientes'),
            path('correo-prueba/',
                 self.admin_site.admin_view(self.vista_correo_prueba),
                 name='ventas_pedido_correo_prueba'),
            path('reporte-hoy/',
                 self.admin_site.admin_view(self.vista_reporte_hoy),
                 name='ventas_pedido_reporte_hoy'),
            path('<int:pk>/enviar-correo/',
                 self.admin_site.admin_view(self.vista_enviar_correo),
                 name='ventas_pedido_enviar_correo'),
        ]
        return propias + super().get_urls()

    def _enviar_confirmacion(self, request, pedido) -> bool:
        """Envía la confirmación ahora mismo y muestra el resultado en el admin."""
        from django.contrib import messages
        from ventas.tasks import enviar_confirmacion_pedido
        try:
            resultado = enviar_confirmacion_pedido.apply(args=[pedido.pk]).get()
        except Exception as exc:
            self.message_user(request, f'{pedido.numero_pedido}: error al enviar — {exc}', messages.ERROR)
            return False
        estado = (resultado or {}).get('estado')
        if estado == 'ok':
            self.message_user(request, f'{pedido.numero_pedido}: correo enviado a {resultado["correo"]}.', messages.SUCCESS)
            return True
        self.message_user(request, f'{pedido.numero_pedido}: {(resultado or {}).get("razon", "no enviado")}.', messages.WARNING)
        return False

    def _volver(self):
        from django.shortcuts import redirect
        return redirect('admin:ventas_pedido_changelist')

    def vista_enviar_correo(self, request, pk):
        """Envía (o reenvía) el correo de confirmación de un pedido."""
        pedido = Pedido.objects.filter(pk=pk).first()
        if pedido:
            if pedido.correo_enviado:   # reenvío explícito
                Pedido.objects.filter(pk=pk).update(correo_enviado=False)
            self._enviar_confirmacion(request, pedido)
        return self._volver()

    def vista_enviar_pendientes(self, request):
        """Envía la confirmación a todos los pedidos pagados sin correo."""
        from django.contrib import messages
        pendientes = Pedido.objects.filter(estado='pagado', correo_enviado=False)
        if not pendientes.exists():
            self.message_user(request, 'No hay pedidos pagados pendientes de correo.', messages.INFO)
        enviados = sum(self._enviar_confirmacion(request, p) for p in pendientes)
        if enviados:
            self.message_user(request, f'Total de correos enviados: {enviados}.', messages.SUCCESS)
        return self._volver()

    def vista_reporte_hoy(self, request):
        """Genera y envía YA el reporte de ventas de hoy (el mismo de Celery Beat).

        Toma automáticamente los pedidos pagados de hoy: no hay que seleccionar nada.
        """
        from django.contrib import messages
        from ventas.tasks import reporte_ventas_diario

        try:
            r = reporte_ventas_diario.apply().get()
        except Exception as exc:
            self.message_user(request, f'Falló el reporte de hoy: {exc}', messages.ERROR)
            return self._volver()

        from decimal import Decimal
        facturado = Decimal(r['total_facturado']).quantize(Decimal('0.01'))
        resumen = (f'Reporte del {r["fecha"]}: {r["total_pedidos"]} pedido(s) pagado(s), '
                   f'${facturado} facturado.')
        if r.get('correo_enviado'):
            self.message_user(request, f'{resumen} Enviado a {r["destinatario"]}.', messages.SUCCESS)
        elif not r.get('destinatario'):
            self.message_user(request, f'{resumen} No se envió: define ADMIN_EMAIL.', messages.WARNING)
        else:
            self.message_user(request, f'{resumen} No se pudo enviar el correo (revisa el log).', messages.ERROR)
        return self._volver()

    def vista_correo_prueba(self, request):
        """Manda un correo de prueba para verificar la configuración (SendGrid)."""
        from django.conf import settings
        from django.contrib import messages
        from django.core.mail import EmailMultiAlternatives

        destino = request.user.email or (settings.ADMINS[0][1] if settings.ADMINS else '')
        if not destino:
            self.message_user(request, 'Tu usuario no tiene email: agrégalo en Usuarios o define ADMIN_EMAIL.', messages.ERROR)
            return self._volver()
        if 'console' in settings.EMAIL_BACKEND:
            self.message_user(
                request,
                'EMAIL_BACKEND es "console": el correo solo se imprime en el log. '
                'En Render define DJANGO_SETTINGS_MODULE=core.settings_prod.',
                messages.WARNING,
            )
        try:
            EmailMultiAlternatives(
                subject='Correo de prueba',
                body='Si recibiste este correo, el envío desde el ERP funciona.',
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[destino],
            ).send()
        except Exception as exc:
            self.message_user(request, f'Falló el correo de prueba: {exc}', messages.ERROR)
        else:
            self.message_user(
                request,
                f'Correo de prueba enviado a {destino} desde {settings.DEFAULT_FROM_EMAIL}.',
                messages.SUCCESS,
            )
        return self._volver()


# ── ACCIÓN DE STOCK BAJO (W18) ──────────────────────────────────────────

@admin.register(Producto)
class ProductoStockAdmin(admin.ModelAdmin):
    """Admin para gestionar productos y alertas de stock."""
    
    list_display = ('nombre', 'stock', 'categoria', 'activo')
    list_filter = ('activo', 'categoria')
    search_fields = ('nombre',)
    actions = ['enviar_alerta_stock_bajo']

    @admin.action(description='📧 Enviar alerta de stock bajo al Admin')
    def enviar_alerta_stock_bajo(self, request, queryset):
        """Fuerza la ejecución de la tarea para enviar la alerta de stock bajo."""
        from django.contrib import messages
        from ventas.tasks import verificar_stock_bajo

        try:
            # Ejecutamos la tarea manualmente (umbral de 5)
            resultado = verificar_stock_bajo.apply(args=[5]).get()
            
            if resultado['total'] > 0:
                self.message_user(
                    request, 
                    f'✅ Alerta enviada. Se encontraron {resultado["total"]} productos con stock bajo.', 
                    messages.SUCCESS
                )
            else:
                self.message_user(
                    request, 
                    'No hay productos con stock bajo en este momento.', 
                    messages.INFO
                )
        except Exception as e:
            self.message_user(
                request, 
                f'❌ Error al enviar la alerta: {e}', 
                messages.ERROR
            )