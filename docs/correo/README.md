# Correo electrónico: Brevo o SendGrid

El ERP envía cuatro correos: **confirmación de pedido**, **recibo** (al cliente),
**reporte de hoy** y **reporte de stock** (al `ADMIN_EMAIL`). En producción
los manda `django-anymail`, que funciona con **SendGrid** y con **Brevo** sin
instalar nada más. Solo cambia **un archivo**: `core/settings_prod.py`.

| Proveedor | Estado | Archivo a usar |
|---|---|---|
| SendGrid | **Activo hoy** en `core/settings_prod.py` | [alternativa/sendgrid/core/settings_prod.py](alternativa/sendgrid/core/settings_prod.py) (respaldo del actual) |
| Brevo | Alternativa lista, sin activar | [alternativa/brevo/core/settings_prod.py](alternativa/brevo/core/settings_prod.py) |

> En local (`core/settings.py`) los correos solo se imprimen en la consola.
> Este cambio afecta **únicamente a Render**.

---

## Antes de empezar: el error más común

```
The from address does not match a verified Sender Identity
```

La API key **sí funciona**, pero el remitente (`DEFAULT_FROM_EMAIL`) no está
verificado en el proveedor. Los dos proveedores exigen verificar el remitente
antes de enviar. **El correo de `DEFAULT_FROM_EMAIL` tiene que ser
exactamente el que verificaste.**

---

## Opción A: Brevo (recomendada)

### 1. Cuenta
1. Crea la cuenta en **brevo.com**. El plan gratuito da 300 correos al día.
2. Completa el perfil que pide al entrar. Hasta terminarlo, algunas cuentas
   nuevas no pueden enviar.

### 2. Verificar el remitente
1. *Settings → Senders, Domains & Dedicated IPs → **Senders** → Add a sender*.
2. Nombre: por ejemplo `ERP Django`. Email: el que será `DEFAULT_FROM_EMAIL`.
3. Confirma con el código o enlace que llega a ese buzón. Necesitas
   acceso a ese correo.

### 3. Crear la API key
1. *Settings → **SMTP & API** → pestaña **API Keys** → Generate a new API key*.
   Nombre: `erp-render`.
2. Permisos:

   | Permiso | Valor |
   |---|---|
   | **Transactional email** | **All** (sin esto no puede enviar; "Read" no basta) |
   | Todo lo demás (SMS, WhatsApp, campañas…) | None |

3. Copia la key **en ese momento**, porque Brevo no la vuelve a mostrar.
   - ✅ La correcta empieza con **`xkeysib-`**.
   - ❌ La "SMTP key" (`xsmtpsib-`) **no sirve** para este proyecto.

### 4. Bloqueo por IP (Render cambia de IP)
*Security → **Authorised IPs***: desactiva el bloqueo de IPs para la API.
Si no lo haces, en los logs de Render verás `unrecognised IP address`.

### 5. Probar la key ANTES de tocar el proyecto (opcional, recomendado)
Desde la carpeta del proyecto, reemplazando los tres valores en MAYÚSCULAS:

```powershell
env_erp\Scripts\python.exe manage.py shell -c "from django.core.mail import get_connection, EmailMessage; c = get_connection('anymail.backends.brevo.EmailBackend', api_key='PEGA_AQUI_TU_KEY'); print(EmailMessage('Prueba Brevo', 'Si llega, la key y el remitente funcionan.', 'REMITENTE_VERIFICADO', ['TU_CORREO'], connection=c).send())"
```

- Imprime `1` y llega el correo: la key y el remitente funcionan.
- Error 401 `Key not found`: la key está mal copiada, o es la SMTP key.
- Error de remitente o *sender*: el remitente no está verificado (paso 2).
- `unrecognised IP address`: revisa el paso 4.

### 6. Activar Brevo en el proyecto
1. Copia el archivo alternativo encima del actual:
   ```powershell
   Copy-Item docs\correo\alternativa\brevo\core\settings_prod.py core\settings_prod.py
   ```
2. En **Render → servicio django → Environment** (ver [tabla](#variables-de-entorno)):
   - Agrega `BREVO_API_KEY` = `xkeysib-...`.
   - Cambia `DEFAULT_FROM_EMAIL` = `ERP Django <remitente-verificado@...>`.
3. Comprueba que los tests sigan pasando, y sube el cambio:
   ```powershell
   env_erp\Scripts\python.exe manage.py test
   git add core/settings_prod.py
   git commit -m "Correo: usar Brevo en produccion"
   git push
   ```
4. Cuando Render termine el deploy, ve a **Admin → Pedidos → "Correo de prueba"**.

---

## Opción B: SendGrid

### 1. Verificar el remitente
*Settings → **Sender Authentication** → **Single Sender Verification** → Create
New Sender*, con el correo que será `DEFAULT_FROM_EMAIL`. Confírmalo desde ese buzón.

### 2. Crear la API key
1. *Settings → **API Keys** → Create API Key*.
2. Tipo: **Restricted Access** → **Mail Send: Full Access**. El resto déjalo en No Access.
3. Copia la key (empieza con **`SG.`**). Solo se muestra una vez.

### 3. Activar SendGrid en el proyecto
- **Si `core/settings_prod.py` todavía es el de SendGrid** (el estado actual):
  solo actualiza en Render `SENDGRID_API_KEY` y `DEFAULT_FROM_EMAIL`.
  Render redespliega solo al guardar las variables.
- **Si antes cambiaste a Brevo y quieres volver:**
  ```powershell
  Copy-Item docs\correo\alternativa\sendgrid\core\settings_prod.py core\settings_prod.py
  git add core/settings_prod.py
  git commit -m "Correo: volver a SendGrid"
  git push
  ```

---

## Variables de entorno

Se configuran en **Render → servicio django → Environment**. Nunca van en git.

| Variable | Brevo | SendGrid | Ejemplo |
|---|---|---|---|
| `BREVO_API_KEY` | **Obligatoria** | No se usa | `xkeysib-...` |
| `SENDGRID_API_KEY` | No se usa (puede quedarse) | **Obligatoria** | `SG....` |
| `DEFAULT_FROM_EMAIL` | **Remitente verificado en Brevo** | **Remitente verificado en SendGrid** | `ERP Django <ventas@dominio.com>` |
| `ADMIN_EMAIL` | Recibe reportes y alertas | Igual | `tu-correo@gmail.com` |
| `DJANGO_SETTINGS_MODULE` | `core.settings_prod` | `core.settings_prod` | |

**`.env` local:** no hace falta cambiar nada, porque en local los correos se
imprimen en la consola. Si quieres guardar la key de Brevo junto a las demás,
agrega una línea `BREVO_API_KEY=xkeysib-...` (el `.env` está en `.gitignore`).

---

## Cómo comprobar que todo funciona (en Render)

| Dónde | Botón o acción | Llega a |
|---|---|---|
| Admin → Pedidos | **Correo de prueba** | El email de tu usuario admin |
| Admin → Pedidos | **Reporte de hoy** | `ADMIN_EMAIL` |
| Admin → Productos | **Reporte de stock** | `ADMIN_EMAIL` |
| Admin → Pedidos → selecciona → acción | **Enviar recibo al cliente** | Correo del cliente del pedido |

Si algo falla, el admin muestra el motivo y el detalle completo queda en los
**logs de Render** (líneas `[recibo]`, `[reporte_diario]`, `[reporte_stock]`,
`[correo_confirmacion]`).

## Errores frecuentes

| Mensaje en el log | Causa | Solución |
|---|---|---|
| `does not match a verified Sender Identity` (SendGrid) | Remitente no verificado | Opción B, paso 1 |
| `sender ... not valid` / `not verified` (Brevo) | Remitente no verificado | Opción A, paso 2 |
| `401` / `Key not found` / `unauthorized` | Key mal copiada, revocada o del tipo equivocado | Genera otra key (Brevo: `xkeysib-`) |
| `unrecognised IP address` (Brevo) | Bloqueo por IP | Opción A, paso 4 |
| `permission` / `403` sin mención al remitente | La key no tiene permiso de envío | Brevo: Transactional email = All. SendGrid: Mail Send = Full Access |
| El admin dice "EMAIL_BACKEND es console" | Render no usa `core.settings_prod` | `DJANGO_SETTINGS_MODULE=core.settings_prod` |
