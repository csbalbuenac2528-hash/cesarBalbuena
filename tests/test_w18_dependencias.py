"""Regresión 2026-11-20 — compatibilidad kombu ↔ redis-py.

En Render el webhook fallaba con:
    kombu.exceptions.VersionMismatch: Redis transport requires
    redis-py versions 6.1.0 or later. You have 5.0.1
porque requirements.txt tenía kombu==5.7.0 con redis==5.0.1.
En el laboratorio no se notaba: sin REDIS_URL todo corre en modo EAGER.

Esta prueba abre el transporte Redis contra un puerto cerrado: debe
fallar por CONEXIÓN (no hay Redis local), nunca por versión.
"""
from django.test import SimpleTestCase
from kombu import Connection
from kombu.exceptions import VersionMismatch


class KombuRedisCompatibilidadTest(SimpleTestCase):

    def test_transporte_redis_acepta_version_de_redis_py(self):
        conexion = Connection('redis://127.0.0.1:6399/0', connect_timeout=1)
        try:
            conexion.ensure_connection(max_retries=1, interval_start=0, interval_step=0)
            conexion.default_channel
        except VersionMismatch as exc:
            self.fail(f'kombu y redis-py incompatibles: {exc}')
        except Exception:
            pass   # esperado: no hay Redis en el laboratorio
        finally:
            conexion.release()


from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings

from clientes.models      import Cliente
from configuracion.models import ConfiguracionERP
from ventas.models        import Pedido


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    CELERY_TASK_ALWAYS_EAGER=True,
)
class AccionReenviarConfirmacionTest(TestCase):
    """Acción del admin: enviar correo a pagados con correo_enviado=False."""

    def setUp(self):
        ConfiguracionERP.get_instance()
        self.admin = get_user_model().objects.create_superuser(
            'root', 'root@test.com', 'x')
        self.client.force_login(self.admin)
        cli = Cliente.objects.create(nombre='C', correo='c@test.com')
        self.pagado = Pedido.objects.create(
            numero_pedido='PED-A-1', cliente=cli, estado='pagado',
            total_pagado=Decimal('30.16'))
        self.pendiente = Pedido.objects.create(
            numero_pedido='PED-A-2', cliente=cli, estado='pendiente')

    def test_envia_solo_pagados_sin_correo(self):
        resp = self.client.post('/admin/ventas/pedido/', {
            'action': 'reenviar_confirmacion',
            '_selected_action': [self.pagado.pk, self.pendiente.pk],
        })
        self.assertEqual(resp.status_code, 302)   # la acción redirige a la lista
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('PED-A-1', mail.outbox[0].subject)
        self.pagado.refresh_from_db()
        self.assertTrue(self.pagado.correo_enviado)


# ── Regresión 2026-12-07 — fallo de SendGrid no debe romper el webhook ──────
from unittest.mock import patch

from django.urls import reverse


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class FalloCorreoNoRompeWebhookTest(TestCase):
    """Si SendGrid falla, Stripe debe recibir 200 y el pedido queda pendiente
    de correo (correo_enviado=False) para reenviarlo desde el admin."""

    def setUp(self):
        ConfiguracionERP.get_instance()
        cli = Cliente.objects.create(nombre='C', correo='c@test.com')
        self.pedido = Pedido.objects.create(
            numero_pedido='PED-F-1', cliente=cli, estado='pendiente',
            total_pagado=Decimal('100.00'))

    def test_celery_no_fuerza_eager(self):
        """core/celery.py no debe anular CELERY_TASK_ALWAYS_EAGER de settings."""
        from django.conf import settings
        from core.celery import app
        self.assertEqual(app.conf.task_always_eager,
                         settings.CELERY_TASK_ALWAYS_EAGER)

    @patch('django.core.mail.EmailMultiAlternatives.send',
           side_effect=ConnectionError('SendGrid caído'))
    @patch('catalogo.webhook_views.stripe.Webhook.construct_event')
    def test_webhook_devuelve_200_si_falla_correo(self, mock_construct, _send):
        mock_construct.return_value = {
            'type': 'payment_intent.succeeded',
            'data': {'object': {'metadata': {'pedido_id': str(self.pedido.pk)}}},
        }
        r = self.client.post(reverse('catalogo:webhook'), data=b'{}',
                             content_type='application/json',
                             HTTP_STRIPE_SIGNATURE='t=1,v1=ok')
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, 'pagado')
        self.assertFalse(self.pedido.correo_enviado)

    @patch('django.core.mail.EmailMultiAlternatives.send',
           side_effect=ConnectionError('SendGrid caído'))
    def test_tarea_eager_devuelve_error_sin_lanzar_retry(self, _send):
        from ventas.tasks import enviar_confirmacion_pedido
        r = enviar_confirmacion_pedido.delay(self.pedido.pk)
        self.assertEqual(r.result['estado'], 'error')
        self.pedido.refresh_from_db()
        self.assertFalse(self.pedido.correo_enviado)