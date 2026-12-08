"""Tests de los correos que se disparan desde el admin:
   - Pedidos  → botón "Reporte de hoy"
   - Productos → botón "Reporte de stock"
   - Pedidos  → acción "Enviar recibo al cliente"
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from productos.models import Categoria, Producto
from ventas.models import Pedido
from tests.test_w17_correo import EMAIL_SETTINGS, _crear_pedido_pagado


class _AdminLogueado(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@test.com', 'pass12345')
        self.client.force_login(self.admin)


@override_settings(**EMAIL_SETTINGS)
class ReporteHoyAdminTest(_AdminLogueado):

    def test_boton_visible_y_envia_reporte_al_admin(self):
        r = self.client.get(reverse('admin:ventas_pedido_changelist'))
        self.assertContains(r, 'Reporte de hoy')

        r = self.client.get(reverse('admin:ventas_pedido_reporte_hoy'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['admin@test.com'])
        self.assertIn(timezone.localdate().strftime('%d/%m/%Y'), mail.outbox[0].subject)

    def test_toma_solo_pedidos_pagados_de_hoy_sin_seleccionar(self):
        hoy = _crear_pedido_pagado()                      # cuenta
        ayer = _crear_pedido_pagado()                     # no cuenta (otro día)
        Pedido.objects.filter(pk=ayer.pk).update(
            fecha_pedido=timezone.now() - timedelta(days=1))
        pendiente = _crear_pedido_pagado()                # no cuenta (no pagado)
        Pedido.objects.filter(pk=pendiente.pk).update(estado='pendiente')

        r = self.client.get(reverse('admin:ventas_pedido_reporte_hoy'), follow=True)
        mensajes = [str(m) for m in r.context['messages']]
        self.assertTrue(any('1 pedido(s) pagado(s)' in m and '$116.00' in m for m in mensajes),
                        mensajes)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('116', mail.outbox[0].alternatives[0][0])
        self.assertTrue(hoy.pk)

    def test_requiere_staff(self):
        self.client.logout()
        r = self.client.get(reverse('admin:ventas_pedido_reporte_hoy'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)


@override_settings(**EMAIL_SETTINGS)
class ReporteStockAdminTest(_AdminLogueado):

    def setUp(self):
        super().setUp()
        cat = Categoria.objects.create(nombre='Cómputo')
        Producto.objects.create(nombre='Mouse', precio=Decimal('250'), stock=2, categoria=cat)
        Producto.objects.create(nombre='Laptop', precio=Decimal('9000'), stock=40, categoria=cat)
        Producto.objects.create(nombre='Descontinuado', precio=Decimal('1'), stock=0,
                                categoria=cat, activo=False)

    def test_boton_visible_y_envia_reporte_al_admin(self):
        r = self.client.get(reverse('admin:productos_producto_changelist'))
        self.assertContains(r, 'Reporte de stock')

        r = self.client.get(reverse('admin:productos_producto_reporte_stock'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['admin@test.com'])
        self.assertIn('2 productos, 1 con stock < 5', mail.outbox[0].subject)

    def test_lista_activos_y_marca_stock_bajo(self):
        self.client.get(reverse('admin:productos_producto_reporte_stock'))
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn('Mouse', html)
        self.assertIn('Laptop', html)
        self.assertNotIn('Descontinuado', html)      # inactivo: fuera del reporte
        self.assertIn('class="bajo"', html)          # Mouse marcado en rojo
        self.assertIn('* Mouse', mail.outbox[0].body)

    def test_se_envia_aunque_no_haya_stock_bajo(self):
        Producto.objects.filter(nombre='Mouse').update(stock=50)
        self.client.get(reverse('admin:productos_producto_reporte_stock'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('0 con stock < 5', mail.outbox[0].subject)
        self.assertIn('Ningún producto', mail.outbox[0].body)


@override_settings(**EMAIL_SETTINGS)
class ReciboPedidoAdminTest(_AdminLogueado):

    def _accion(self, *pedidos):
        return self.client.post(reverse('admin:ventas_pedido_changelist'), {
            'action': 'enviar_recibo',
            '_selected_action': [p.pk for p in pedidos],
        })

    def test_envia_recibo_al_cliente_sin_tocar_correo_enviado(self):
        pedido = _crear_pedido_pagado(correo_enviado=False)
        r = self._accion(pedido)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [pedido.cliente.correo])
        self.assertIn(f'Recibo del pedido {pedido.numero_pedido}', mail.outbox[0].subject)
        pedido.refresh_from_db()
        self.assertFalse(pedido.correo_enviado)

    def test_recibo_con_subtotal_iva_y_total(self):
        # snapshot: 2 × $100 = $200 de subtotal; total pagado $116 en el helper
        pedido = _crear_pedido_pagado()
        Pedido.objects.filter(pk=pedido.pk).update(total_pagado=Decimal('232.00'))
        otro = _crear_pedido_pagado(correo_enviado=True)
        self._accion(pedido, otro)
        self.assertEqual(len(mail.outbox), 2)      # un recibo por pedido seleccionado
        recibo = next(m for m in mail.outbox if pedido.numero_pedido in m.subject)
        self.assertIn('Subtotal: $200.00', recibo.body)
        self.assertIn('IVA:      $32.00', recibo.body)
        self.assertIn('TOTAL:    $232.00', recibo.body)

    def test_no_envia_si_cliente_sin_correo_real(self):
        pedido = _crear_pedido_pagado()
        pedido.cliente.correo = 'juan@erp.local'
        pedido.cliente.save()
        r = self.client.post(reverse('admin:ventas_pedido_changelist'), {
            'action': 'enviar_recibo', '_selected_action': [pedido.pk],
        }, follow=True)
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(any('NO enviado' in str(m) for m in r.context['messages']))
