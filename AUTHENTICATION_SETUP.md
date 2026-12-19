# TraceMind AI — Authentication Setup Guide

## 1. Architecture Overview

TraceMind AI uses **Supabase Auth** as the identity provider and enforces strict **fail-closed authentication and authorization** on the FastAPI backend (`backend/app/auth/supabase_auth.py`).

- **Approved Permanent Investigators**: Authenticate with Supabase email/password. Access is authorized on the backend via `TRACEMIND_ALLOWED_USER_IDS` and/or the `workspace_members` database table (`is_active = TRUE`).
- **Live Anonymous Guests**: Authenticate via Supabase Anonymous Sign-In (`supabase.auth.signInAnonymously()`). Each visitor receives an isolated temporary workspace scoped strictly to their verified Supabase UUID (`sub`), with server-enforced quotas and 24-hour expiration.
- **Unapproved Permanent Accounts**: Accounts that sign in with email/password but are neither listed in `TRACEMIND_ALLOWED_USER_IDS` nor active in `workspace_members` receive `HTTP 403` (`INVESTIGATOR_NOT_APPROVED`) and are routed to `/access-denied`.
- **Fail-Closed Behaviour**: If Supabase authentication configuration is missing on the server (`settings.is_auth_configured == False`), protected endpoints return `HTTP 503` (`AUTH_NOT_CONFIGURED`) and **never** fall back to `local-default`.

---

## 2. Backend Token Verification

All protected routes require `Authorization: Bearer <access_token>`.

`verify_supabase_access_token` (`backend/app/auth/supabase_auth.py`) validates:
1. Non-empty token and server auth configuration.
2. JWT header inspection (rejects `alg=none` or missing `sub`).
3. Cryptographic signature verification:
   - **Asymmetric JWKS (`RS256`, `RS384`, `RS512`, `ES256`, `ES384`, `EdDSA`)**: Verified against `SUPABASE_JWKS_URL` (defaults to `${SUPABASE_URL}/auth/v1/.well-known/jwks.json`, cached with `PyJWKClient(cache_keys=True, lifespan=300)`).
   - **Legacy Symmetric (`HS256`)**: Verified locally with `SUPABASE_JWT_SECRET` when configured, or verified server-side against `${SUPABASE_URL}/auth/v1/user` using `SUPABASE_PUBLISHABLE_KEY` / `SUPABASE_SERVICE_ROLE_KEY`.
4. Standard claims: `exp` (expiry), `aud="authenticated"`, `iss="${SUPABASE_URL}/auth/v1"` (when `SUPABASE_URL` is configured), `sub`, and `role="authenticated"`.
5. Rejects reserved legacy identity `sub="local-default"`.

Anonymous identity detection evaluates verified server claims (`claims["is_anonymous"] is True` or `app_metadata.provider == "anonymous"`). Client-supplied flags, cookies, or `localStorage` values are never trusted for privilege or identity decisions.

---

## 3. Supabase Dashboard Configuration

Use a **separate Supabase development project** for local development. Never use production credentials locally.

### 3.1 Email/Password Authentication & Controlled Registration
1. In **Authentication -> Providers -> Email**:
   - Ensure **Enable Email provider** is enabled.
   - To keep permanent registration restricted while preparing accounts for the team:
     - **Option A (Recommended for evaluations)**: Disable **Enable Sign Ups** (or **Allow new users to sign up**) in **Authentication -> Providers -> Email** after creating the four team investigator accounts in **Authentication -> Users**, OR
     - Keep sign-ups gated on the backend via `TRACEMIND_ALLOWED_USER_IDS` / `workspace_members` (TraceMind AI backend always blocks unapproved non-anonymous accounts with `403 INVESTIGATOR_NOT_APPROVED`, and the frontend exposes no public registration form).

### 3.2 Anonymous Sign-Ins (Guest Mode)
1. In **Authentication -> Providers -> Anonymous Sign-Ins** (or **Authentication -> Settings**):
   - Toggle **Allow anonymous sign-ins** to **ON**.
2. Optional Bot Protection (Recommended before opening production ingress):
   - Enable **Attack Protection -> Enable Captcha protection** in Supabase Auth using **Cloudflare Turnstile** (free tier compatible) if anonymous registration spikes occur. Note: keep CAPTCHA disabled or use Cloudflare Turnstile test keys for automated local tests.

### 3.3 Password Reset & Redirect URLs
1. In **Authentication -> URL Configuration**:
   - Set **Site URL** to your frontend origin (`http://localhost:5173` locally, `https://tracemindai-cyan.vercel.app` in production).
   - Add **Redirect URLs**:
     - `http://localhost:5173/reset-password`
     - `http://127.0.0.1:5173/reset-password`
     - `https://tracemindai-cyan.vercel.app/reset-password`
2. Frontend flow:
   - `/forgot-password` calls `supabase.auth.resetPasswordForEmail(email, { redirectTo: "${window.location.origin}/reset-password" })`.
   - `/reset-password` establishes recovery session from the URL/hash and calls `supabase.auth.updateUser({ password })`.

---

## 4. Approving Permanent Investigators

### Method A: Environment Variable (Fastest for Initial 4 Team Members)
Add comma-separated Supabase User UUIDs (`Authentication -> Users -> User UID`) to `TRACEMIND_ALLOWED_USER_IDS`:

```env
TRACEMIND_ALLOWED_USER_IDS=11111111-1111-1111-1111-111111111111,22222222-2222-2222-2222-222222222222
```

### Method B: Database Membership Table (`workspace_members`)
Add additional investigators at runtime without redeploying backend environment variables:

```sql
INSERT INTO workspace_members (uid, email, display_name, member_role, is_active, approved_by, created_at, updated_at)
VALUES (
  '33333333-3333-3333-3333-333333333333',
  'teammate@example.edu',
  'Team Investigator',
  'INVESTIGATOR',
  TRUE,
  'admin-manual',
  NOW(),
  NOW()
)
ON CONFLICT (uid) DO UPDATE SET is_active = TRUE, updated_at = NOW();
```

To revoke an investigator account immediately:

```sql
UPDATE workspace_members SET is_active = FALSE, updated_at = NOW()
WHERE uid = '33333333-3333-3333-3333-333333333333';
```

*(Also remove their UUID from `TRACEMIND_ALLOWED_USER_IDS` if present.)*

---

## 5. Required Environment Variables

### Frontend (`frontend/.env.local` — browser-safe values only)
```env
VITE_API_BASE=http://127.0.0.1:8000
VITE_SUPABASE_URL=https://YOUR_DEV_PROJECT_REF.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=YOUR_DEV_PUBLISHABLE_KEY
```

### Backend (`backend/.env`)
```env
TRACEMIND_DB_URL=sqlite:///./tracemind.db
TRACEMIND_CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
SUPABASE_URL=https://YOUR_DEV_PROJECT_REF.supabase.co
SUPABASE_PUBLISHABLE_KEY=YOUR_DEV_PUBLISHABLE_KEY
# Optional for legacy HS256 projects only; asymmetric JWKS works automatically from SUPABASE_URL:
# SUPABASE_JWT_SECRET=
TRACEMIND_ALLOWED_USER_IDS=YOUR_APPROVED_USER_UUID
```

Never place `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `TRACEMIND_DB_URL`, or `TRACEMIND_ADMIN_CLEANUP_KEY` in `frontend/` or any `VITE_*` variable.

---

## 6. Local Windows PowerShell Development Instructions

### Backend Terminal
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env  # Edit with your dev Supabase project values
python -m uvicorn app.main:app --reload
```

*(Only `backend/requirements.txt` is needed for auth, routing, quotas, and API development. Install `requirements-full.txt` when running full local ML inference tests.)*

### Frontend Terminal
```powershell
cd frontend
npm.cmd ci
Copy-Item .env.example .env.local  # Edit with VITE_SUPABASE_URL & VITE_SUPABASE_PUBLISHABLE_KEY
npm.cmd run dev
```

Visit `http://localhost:5173` in your browser.
