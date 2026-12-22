#!/usr/bin/env bash
# Backend de desarrollo contra SQLite (scratch/dev.db, no versionada), sin tocar el stack. Puerto 8111.
# Lo usa `npm run dev` de web/ (proxy de /api a :8111 por defecto). Credenciales solo de desarrollo.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p scratch
export DB_DSN=sqlite:///scratch/dev.db AUTH_SECRET=dev-secret-dev-secret-dev-secret AUTH_COOKIE_SECURE=false
# En un worktree .env es el real: nada que mande algo afuera (mails, WhatsApp, cobros, LiveKit). Las variables de
# entorno le ganan al .env; mismas claves que tests/conftest.py. Para probar voz: LIVEKIT_URL=... make dev-backend.
export RESEND_API_KEY= CONTACT_TO= BILLING_NOTIFY_TO= TURNSTILE_SECRET_KEY=
export MP_BILLING_ACCESS_TOKEN= MP_BILLING_PUBLIC_KEY= MP_BILLING_WEBHOOK_SECRET= MP_BILLING_TEST_PAYER_EMAIL=
export WA_ACCESS_TOKEN= WA_APP_ID= WA_APP_SECRET= WA_VERIFY_TOKEN= WA_REGISTRATION_PIN= WA_CONFIG_ID= WA_QR_TOKEN=
export LIVEKIT_SIP_SYNC=false LIVEKIT_URL="${LIVEKIT_URL-}"
export ADMIN_EMAIL=admin@oime.com.ar ADMIN_PASSWORD=admin12345 ANURA_DID=1152630861
.venv/bin/alembic upgrade head
.venv/bin/python -m app.cli seed
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8111}" "$@"
