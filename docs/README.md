# Documentación del ERP Django (UTEC Celaya)

| Carpeta | Contenido |
|---|---|
| [guias/](guias/) | Guías de laboratorio semanales W01–W18 (contexto completo del proyecto) |
| [scrum/](scrum/) | Product backlog, planeación de sprints y retrospectivas |
| [../fichas/](../fichas/) | Fichas por espiral (se quedan en la raíz: los tests de W03 las buscan ahí) |
| [correo/](correo/) | Cómo sacar la API key de Brevo o SendGrid, variables de entorno y archivos alternativos para cambiar de proveedor |
| [diagramas/](diagramas/) | Decisiones de diseño y diagramas |
| [evidencias/](evidencias/) | Evidencias por espiral |

## Despliegue (Render)
- El **Start Command** del servicio en Render es `bash start.sh` (worker Celery + Beat y Gunicorn).
- `start.sh` debe conservar finales de línea **LF** (lo garantiza `.gitattributes`).
- Las claves (`SENDGRID_API_KEY`, `STRIPE_*`, `SECRET_KEY`) viven solo en el panel de Render y en tu `.env` local, nunca en git.
