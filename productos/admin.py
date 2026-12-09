# productos/admin.py
"""Configuración del panel admin para la app productos — W11."""

from django.contrib import admin
from django.utils.html import format_html

from .models import Categoria, Producto


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    """Admin de categorías."""
    list_display  = ['pk', 'nombre', 'descripcion']
    search_fields = ['nombre']


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    """Admin de productos con preview de imagen."""

    list_display    = ['pk', 'imagen_preview', 'nombre', 'precio', 
                       'stock', 'categoria', 'proveedor', 'activo']
    search_fields   = ['nombre', 'categoria__nombre', 'proveedor__nombre']
    list_filter     = ['activo', 'categoria']
    list_editable   = ['precio', 'stock', 'activo']
    readonly_fields = ['creado', 'imagen_preview_grande']
    date_hierarchy  = 'creado'
    ordering        = ['nombre']

    # ── Acción de stock bajo (W18) ─────────────────────────────────────
    actions = ['enviar_alerta_stock_bajo']

    # ── Botón "Reporte de stock" (lista de productos) ───────────────────
    change_list_template = 'admin/productos/producto/change_list.html'

    def get_urls(self):
        from django.urls import path
        propias = [
            path('reporte-stock/',
                 self.admin_site.admin_view(self.vista_reporte_stock),
                 name='productos_producto_reporte_stock'),
        ]
        return propias + super().get_urls()

    def vista_reporte_stock(self, request):
        """Envía al administrador el inventario completo de productos activos."""
        from django.contrib import messages
        from django.shortcuts import redirect
        from ventas.tasks import reporte_stock

        try:
            r = reporte_stock.apply().get()
        except Exception as exc:
            r = {'estado': 'error', 'razon': str(exc)}
        if r.get('estado') == 'ok':
            self.message_user(
                request,
                f'Reporte de stock enviado a {r["destinatario"]}: {r["total"]} producto(s), '
                f'{r["total_bajos"]} con stock bajo.',
                messages.SUCCESS,
            )
        else:
            self.message_user(request, f'No se envió el reporte de stock: {r.get("razon")}.', messages.ERROR)
        return redirect('admin:productos_producto_changelist')

    @admin.action(description='📧 Enviar alerta de stock bajo al Admin')
    def enviar_alerta_stock_bajo(self, request, queryset):
        """Fuerza la ejecución de la tarea para enviar la alerta de stock bajo."""
        from django.contrib import messages
        from ventas.tasks import verificar_stock_bajo

        try:
            resultado = verificar_stock_bajo.apply(args=[5]).get()
            if resultado['total'] > 0 and resultado.get('correo_enviado'):
                self.message_user(
                    request,
                    f'✅ Alerta enviada a {resultado["destinatario"]}. Se encontraron '
                    f'{resultado["total"]} productos con stock bajo.',
                    messages.SUCCESS
                )
            elif resultado['total'] > 0:
                self.message_user(
                    request,
                    f'❌ Hay {resultado["total"]} productos con stock bajo, pero el correo NO salió '
                    f'(revisa ADMIN_EMAIL, la API key y el remitente; el detalle está en el log).',
                    messages.ERROR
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

    @admin.display(description='Imagen')
    def imagen_preview(self, obj: Producto) -> str:
        """Miniatura de la imagen en la lista del admin."""
        if obj.imagen:
            return format_html(
                '<img src="{}" style="height:48px;width:48px;'
                'object-fit:cover;border-radius:6px;">',
                obj.imagen.url
            )
        return '—'

    @admin.display(description='Vista previa')
    def imagen_preview_grande(self, obj: Producto) -> str:
        """Imagen ampliada en el formulario de edición del admin."""
        if obj.imagen:
            return format_html(
                '<img src="{}" style="max-height:200px;'
                'border-radius:8px;margin-top:.5rem;">',
                obj.imagen.url
            )
        return 'Sin imagen'