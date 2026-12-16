# KontaLab v2
Flask + SQLite. Home pública (`/`), login con roles (admin, vendedor, empresa) y panel (`/app`).

## Local (Windows / Ubuntu)
```
python -m venv .venv          # Windows: .venv\Scripts\Activate.ps1 | Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py                 # http://localhost:5000
```
Si ya tenías una `kontalab.db` de la versión anterior, BÓRRALA (el esquema cambió).
Administradores iniciales: `dyogonzalezd@poligran.edu.co` y `admin`, contraseña `admin` (o la de la variable `ADMIN_PASSWORD`). CÁMBIALAS desde el panel (Nueva clave) antes de publicar.
Opcional: `KONTALAB_DEMO=1` crea la cuenta demo@kontalab.com / demo1234 (no usar en producción).

## VPS (Ubuntu + nginx + HTTPS)
```
sudo apt install python3-venv nginx certbot python3-certbot-nginx
git/scp del proyecto a /opt/kontalab ; cd /opt/kontalab
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export ADMIN_EMAIL=tu@correo.com ADMIN_PASSWORD='una-clave-larga'   # solo la 1ª vez
.venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 app:app
```
- Ejecútalo como servicio (systemd) con `Environment=HTTPS=1 SECRET_KEY=... KONTALAB_DB=/var/lib/kontalab/kontalab.db`.
- nginx: `proxy_pass http://127.0.0.1:8000;` y luego `sudo certbot --nginx -d tudominio.com`.
- Copias: descarga la BD desde el panel de administrador o programa un `cp` con cron.

## Soporte
Los botones de WhatsApp están en `static/home.html` y en `static/index.html` (constante `WA`). Las redes sociales del pie son enlaces `#`: reemplázalos por las URL reales.

## Tickets y tasas
Los usuarios abren tickets en Ayuda; el administrador los atiende en la pestaña Tickets. Las tasas de cambio vienen de open.er-api.com (requiere internet y atribución, ya incluida).

## Correo (¿Olvidaste tu contraseña?)
Define estas variables antes de arrancar: `SMTP_HOST`, `SMTP_PORT` (587 por defecto; con `SMTP_SSL=1` usa 465), `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` y, en producción, `BASE_URL` (por ejemplo `https://tudominio.com`).
Sin SMTP configurado, el enlace de restablecimiento se imprime en la terminal del servidor (útil para pruebas).
Con Gmail: `SMTP_HOST=smtp.gmail.com`, `SMTP_USER=tucorreo@gmail.com` y una *contraseña de aplicación* como `SMTP_PASS`.
Tras actualizar: `pip install -r requirements.txt` (nueva dependencia: openpyxl para el Excel de Consolidados).
