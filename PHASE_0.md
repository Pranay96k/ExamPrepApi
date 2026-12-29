# Phase 0 decisions and local API

ExamPrep V1 is web-first. Next.js serves the responsive student experience and admin workspace. Python FastAPI owns authorization, business logic and the versioned HTTP contract. Native iOS and Android apps are future work and can use the same API.

Use Supabase Auth as the planned identity provider. Student sign-in will start with email OTP. Next.js will use server-side session handling, with CSRF protection for state-changing operations and MFA for administrators. Provision admin roles through a controlled server-side workflow. FastAPI will verify access-token signatures, issuer, audience and lifetime using a maintained JWT library, then enforce roles and resource ownership. Provider setup and sign-in are pending the identity milestone.

With Python 3.12, create and activate a venv, install with `python -m pip install -r requirements.txt`, then run `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. Open `http://127.0.0.1:8000/api/v1/health` for `{"status":"ok"}`. Run `python -m unittest discover -s tests/api` while the API is running. The public endpoint reports process liveness.
