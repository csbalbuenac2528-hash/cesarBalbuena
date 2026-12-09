"""Regresión 2026-12-08 — stock y alerta de stock bajo.

1. pago_exitoso descontaba stock en CADA visita (recargar la página o que
   llegara también el webhook de Stripe lo descontaba otra vez).
2. CELERY_BEAT_SCHEDULE usaba 'ventas.tasks.<tarea>', nombres que no existen
   (las tareas se registran con name='ventas.<tarea>'): Beat nunca ejecutaba
   la alerta horaria de stock ni el reporte diario.
3. La acción del admin decía "Alerta enviada" aunque el correo fallara.
"""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from clientes.models import Cliente
from configuracion.models import ConfiguracionERP
from productos.models import Categoria, Producto
from ventas.models import Pedido
from tests.test_w17_correo import EMAIL_SETTINGS


@override_settings(**EMAIL_SETTINGS)
class DescuentoStockUnaSolaVezTest(TestCase):

    def setUp(self):
        ConfiguracionERP.get_instance()
        cat = Categoria.objects.create(nombre='Cat')
        self.prod = Producto.objects.create(
            nombre='Teclado', precio=Decimal('100'), stock=10, categoria=cat)
        cli = Cliente.objects.create(nombre='C', correo='c@test.com')
        self.pedido = Pedido.objects.create(
            numero_pedido='PED-S-1', cliente=cli, estado='pendiente',
            total_pagado=Decimal('348.00'),
            items_snapshot=[{'producto_id': self.prod.pk, 'nombre': 'Teclado',
                             'cantidad': 3, 'precio': '100.00'}])
        self.url_exito = reverse('catalogo:pago_exitoso', args=[self.pedido.pk])

    def _webhook(self):
        evento = {'type': 'payment_intent.succeeded',
                  'data': {'object': {'metadata': {'pedido_id': str(self.pedido.pk)}}}}
        with patch('catalogo.webhook_views.stripe.Webhook.construct_event',
                   return_value=evento):
            return self.client.post(reverse('catalogo:webhook'), data=b'{}',
                                    content_type='application/json',
                                    HTTP_STRIPE_SIGNATURE='t=1,v1=ok')

    def _stock(self):
        self.prod.refresh_from_db()
        return self.prod.stock

    def test_recargar_pago_exitoso_no_descuenta_dos_veces(self):
        self.client.get(self.url_exito)
        self.client.get(self.url_exito)
        self.client.get(self.url_exito)
        self.assertEqual(self._stock(), 7)        # 10 − 3, una sola vez

    def test_pago_exitoso_y_luego_webhook_descuenta_una_vez(self):
        self.client.get(self.url_exito)
        self.assertEqual(self._webhook().status_code, 200)
        self.assertEqual(self._stock(), 7)

    def test_webhook_y_luego_pago_exitoso_descuenta_una_vez(self):
        self._webhook()
        self.client.get(self.url_exito)
        self.assertEqual(self._stock(), 7)


class BeatUsaNombresRegistradosTest(TestCase):

    def test_tareas_del_schedule_existen_en_celery(self):
        from django.conf import settings
        from core.celery import app
        app.loader.import_default_modules()
        for nombre, entrada in settings.CELERY_BEAT_SCHEDULE.items():
            self.assertIn(entrada['task'], app.tasks,
                          f'{nombre}: la tarea {entrada["task"]!r} no está registrada')


@override_settings(**EMAIL_SETTINGS)
class AccionAlertaStockAdminTest(TestCase):

    def setUp(self):
        admin = User.objects.create_superuser('admin', 'admin@test.com', 'x')
        self.client.force_login(admin)
        cat = Categoria.objects.create(nombre='Cat')
        self.prod = Producto.objects.create(
            nombre='Mouse', precio=Decimal('250'), stock=2, categoria=cat)

    def _accion(self):
        return self.client.post(reverse('admin:productos_producto_changelist'), {
            'action': 'enviar_alerta_stock_bajo',
            '_selected_action': [self.prod.pk],
        }, follow=True)

    def test_alerta_enviada_muestra_destinatario(self):
        r = self._accion()
        self.assertEqual(len(mail.outbox), 1)
        mensajes = [str(m) for m in r.context['messages']]
        self.assertTrue(any('Alerta enviada a admin@test.com' in m for m in mensajes), mensajes)

    def test_si_falla_el_correo_no_dice_enviada(self):
        with patch('django.core.mail.EmailMultiAlternatives.send',
                   side_effect=ConnectionError('Brevo caído')):
            r = self._accion()
        mensajes = [str(m) for m in r.context['messages']]
        self.assertFalse(any('Alerta enviada' in m for m in mensajes), mensajes)
        self.assertTrue(any('NO salió' in m for m in mensajes), mensajes)
