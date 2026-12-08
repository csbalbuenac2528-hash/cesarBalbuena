"""Tests de los botones de correo en el admin de Pedidos."""
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from ventas.models import Pedido
from tests.test_w17_correo import EMAIL_SETTINGS, _crear_pedido_pagado


@override_settings(**EMAIL_SETTINGS)
class BotonesCorreoAdminTest(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@test.com', 'pass12345')
        self.client.force_login(self.admin)

    def test_lista_muestra_botones(self):
        _crear_pedido_pagado()
        r = self.client.get(reverse('admin:ventas_pedido_changelist'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Enviar correos pendientes')
        self.assertContains(r, 'Correo de prueba')
        self.assertContains(r, 'enviar-correo/')

    def test_enviar_pendientes(self):
        pedido = _crear_pedido_pagado()
        r = self.client.get(reverse('admin:ventas_pedido_enviar_pendientes'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        pedido.refresh_from_db()
        self.assertTrue(pedido.correo_enviado)

    def test_reenviar_un_pedido(self):
        pedido = _crear_pedido_pagado(correo_enviado=True)
        self.client.get(reverse('admin:ventas_pedido_enviar_correo', args=[pedido.pk]))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [pedido.cliente.correo])

    def test_correo_prueba(self):
        self.client.get(reverse('admin:ventas_pedido_correo_prueba'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['admin@test.com'])

    def test_no_envia_a_correo_erp_local(self):
        """Clientes sin email (usuario@erp.local) no deben 'enviarse' en silencio."""
        pedido = _crear_pedido_pagado()
        pedido.cliente.correo = 'juan@erp.local'
        pedido.cliente.save()
        self.client.get(reverse('admin:ventas_pedido_enviar_correo', args=[pedido.pk]))
        self.assertEqual(len(mail.outbox), 0)
        pedido.refresh_from_db()
        self.assertFalse(pedido.correo_enviado)

    def test_requiere_staff(self):
        self.client.logout()
        r = self.client.get(reverse('admin:ventas_pedido_correo_prueba'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)
