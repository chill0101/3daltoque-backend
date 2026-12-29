# Guía de despliegue a producción · 3DAltoque

Esta guía cubre el pasaje limpio a producción de `api` (FastAPI), `worker` y `web` (Next.js + Better Auth), más el empaquetado de `3daltoque-mobile`. **No incluye datos demo ni secretos.**

## 1. Infraestructura externa requerida
- **PostgreSQL 16 + PostGIS 3.4** administrado con TLS/SSL, backups diarios (RPO 24 h / retención 30 días, RTO 4 h).
- **Bucket S3 privado** (AWS S3, Cloudflare R2 o MinIO productivo) con bloqueo de acceso público y CORS para el dominio Web (`PUT`, `GET`, `HEAD`, header `Content-Type`).
- **Dominio con HTTPS** terminado en proxy reverso (ej. `https://app.tudominio.com` para Web/Auth y `https://api.tudominio.com` para FastAPI).
- **Resend** con dominio verificado (`RESEND_API_KEY` y remitente autorizado).
- **Mercado Pago** cuenta receptora productiva (`ALTOQUE_MP_ACCESS_TOKEN` y `ALTOQUE_MP_WEBHOOK_SECRET`).

## 2. Variables de entorno

### Backend y worker (`.env.prod` en `3daltoque-backend`)
```env
ALTOQUE_ENTORNO=produccion
ALTOQUE_DATABASE_URL=postgresql+psycopg://USUARIO:CLAVE@HOST:5432/altoque?sslmode=require
ALTOQUE_DB_POOL_SIZE=10
ALTOQUE_DB_MAX_OVERFLOW=20
ALTOQUE_CURSOR_SECRET=<aleatorio-min-32-chars>
ALTOQUE_AUTH_URL=https://app.tudominio.com
ALTOQUE_AUTH_COOKIE_SEGURA=true
ALTOQUE_ORIGENES_PERMITIDOS=https://app.tudominio.com
ALTOQUE_PUBLIC_API_URL=https://api.tudominio.com
ALTOQUE_STORAGE_BACKEND=s3
ALTOQUE_S3_ENDPOINT=https://s3.proveedor.com
ALTOQUE_S3_PUBLIC_ENDPOINT=https://s3.proveedor.com
ALTOQUE_S3_BUCKET=altoque-privado-prod
ALTOQUE_S3_REGION=us-east-1
ALTOQUE_S3_ACCESS_KEY=<clave-bucket>
ALTOQUE_S3_SECRET_KEY=<secreto-bucket>
ALTOQUE_COBROS=reales
ALTOQUE_MP_ACCESS_TOKEN=<token-mp-produccion>
ALTOQUE_MP_WEBHOOK_SECRET=<secreto-webhook-mp>
ALTOQUE_MP_NOTIFICATION_URL=https://api.tudominio.com/api/v1/webhooks/mercadopago
ALTOQUE_MP_BACK_URL=https://app.tudominio.com/maker/membresia
RESEND_API_KEY=<clave-resend>
RESEND_FROM=avisos@tudominio.com
```

### Frontend / Better Auth (`.env.prod` en `3daltoque-frontend`)
Ver `3daltoque-frontend/.env.example`.

## 3. Secuencia inicial de despliegue
1. **Migraciones de Better Auth (Web):**
   ```bash
   cd 3daltoque-frontend
   DATABASE_URL="postgresql://..." DATABASE_SSL=true npm run db:migrate
   ```
2. **Migraciones de FastAPI / PostGIS (Backend):**
   ```bash
   cd 3daltoque-backend
   ALTOQUE_DATABASE_URL="postgresql+psycopg://..." alembic upgrade head
   ```
3. **Bootstrap de configuración real (sin datos demo):**
   ```bash
   ALTOQUE_DATABASE_URL="postgresql+psycopg://..." \
   ALTOQUE_TERMINOS_VERSION="1.0" \
   ALTOQUE_TERMINOS_URL="https://app.tudominio.com/terminos" \
   ALTOQUE_PLAN_IMPORTE="10000.00" \
   ALTOQUE_PLAN_MONEDA="ARS" \
   ALTOQUE_MP_CUENTA_ID="<id-cuenta-mp>" \
   python scripts/bootstrap-produccion.py
   ```
4. **Levantar contenedores:**
   ```bash
   docker compose -f compose.prod.yml up -d --build
   ```
5. **Promover administrador inicial (después de registrarse por `/registro`):**
   ```bash
   ALTOQUE_DATABASE_URL="postgresql+psycopg://..." \
   python scripts/promover-admin.py --email admin@tudominio.com --motivo "Alta inicial de operación"
   ```

## 4. Comprobaciones posteriores al despliegue
- `GET https://api.tudominio.com/health/live` → `200 {"status":"ok"}`
- `GET https://api.tudominio.com/health/ready` → `200 {"status":"ok"}` (verifica PostGIS + migraciones + S3)
- `GET https://app.tudominio.com/api/health` → `200 {"status":"ok"}` (verifica conexión Postgres de Better Auth)
- `GET https://app.tudominio.com/api/test/emails` → **`404`** (endpoint de pruebas bloqueado en producción)
- Confirmar en Mercado Pago que el webhook apunte a `/api/v1/webhooks/mercadopago` con firma activa.
- Confirmar SPF/DKIM/DMARC verificados en Resend.
- Ejecutar una copia de respaldo y prueba de restauración aislada antes de abrir tráfico público (PNF-008).

## 5. Mobile (`3daltoque-mobile`)
Compilar con EAS usando `eas.json` (`preview` o `production`) configurando `EXPO_PUBLIC_API_URL` y `EXPO_PUBLIC_AUTH_URL` en el perfil o en secretos de EAS.
