# Supabase Auth and student profiles

1. Use a Supabase project with asymmetric JWT signing (ES256 or RS256). Enable email authentication and sign-ups. Set the email sign-in template to display `{{ .Token }}` as a six-digit code. Configure SMTP and provider rate limits for shared environments.
2. Apply `migrations/versions/0001_student_profiles.sql` once to the target project using your migration process. The SQL creates an ownership-scoped table with RLS. Profile operations use the signed-in user's token and the project publishable key.
3. Copy `.env.example` to `.env` and set the Supabase project URL and publishable key. Run `python -m pip install -r requirements.txt` and `python -m uvicorn app.main:app --env-file .env`. Configure the same Supabase project in Next.js.
4. `POST /api/v1/auth/login` exchanges Supabase email/password credentials for access and refresh tokens. Clients use the access token as `Authorization: Bearer <token>` on protected routes. In local development only, set `APP_ENV=development` and configure `DEV_LOGIN_USERNAME` plus `DEV_LOGIN_EMAIL` to accept the existing username alias. Keep this configuration blank in shared and production environments. The web app retains its server-side Supabase flow, which uses email OTP plus the explicitly configured development password account.
5. To grant administrator access, use a trusted Supabase administrative workflow to set `app_metadata.app_role` to `admin` for a verified operator. Have that operator sign in again to refresh claims, open `/admin` and complete TOTP enrollment under your organization's account provisioning controls. Role changes take effect as issued access tokens expire or are refreshed. Keep the operator's recovery process separate from student support.

## Endpoints

- `GET /api/v1/students/me` returns `{"profile":null}` for a student who has not completed onboarding.
- `PUT /api/v1/students/me` saves the pilot exam, language, ISO target date and 15–480 daily study minutes. The API determines ownership from the verified token.
- `GET /api/v1/admin/me` requires a verified admin role and MFA (AAL2).
- `GET /api/v1/health` remains public.

Smoke-test with two student identities and an admin on staging. Verify email delivery, profile persistence after signing back in, disallowed cross-account access in PostgREST, student denial on the admin API and admin denial before TOTP. API CI tests the HTTP authorization boundary with signed test tokens and mocked profile storage.
