"""Enrutador principal del ERP Django — W15."""

from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from rest_framework.authtoken.views import obtain_auth_token
from . import views

# Importar las URLs de la API
from productos.api_urls   import urlpatterns as productos_api
from clientes.api_urls    import urlpatterns as clientes_api
from proveedores.api_urls import urlpatterns as proveedores_api
from ventas.api_urls      import urlpatterns as ventas_api

# Combinar todas las rutas de la API
api_urlpatterns = (
    productos_api +
    clientes_api  +
    proveedores_api +
    ventas_api
)

urlpatterns = [
    # Panel de administración
    path('admin/', admin.site.urls),

    # Página de inicio (bienvenida)
    path('', views.bienvenida, name='inicio'),

    # Autenticación (allauth)
    path('accounts/', include('allauth.urls')),

    # API REST
    path('api/', include((api_urlpatterns, 'api'))),
    path('api/auth/token/', obtain_auth_token, name='api_token'),

    # E-commerce público (Catálogo y Carrito)
    path('catalogo/', include('catalogo.urls', namespace='catalogo')),

    # Apps del ERP (interfaz interna)
    path('clientes/',    include('clientes.urls',    namespace='clientes')),
    path('proveedores/', include('proveedores.urls', namespace='proveedores')),
    path('productos/',   include('productos.urls',   namespace='productos')),
    path('ventas/',      include('ventas.urls',      namespace='ventas')),
    path('reportes/',    include('reportes.urls',    namespace='reportes')),
]

# ── SERVIDOR DE ARCHIVOS MEDIA (IMÁGENES) ──
# Forzamos que se sirvan incluso en producción (Solo para proyecto escolar)
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)