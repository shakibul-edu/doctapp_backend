# DocTapp backend

The backend runs Django REST Framework with email-based authentication and
rotating, blacklistable SimpleJWT refresh tokens.

## Run with Docker

Docker development uses the Neon database configured by `neon init` in `.env`;
the local PostgreSQL container is not started. Keep `DATABASE_URL` set to the
pooled Neon connection string for app traffic.

```shell
docker compose up --build --remove-orphans
docker compose exec backend python manage.py migrate
docker compose exec backend pytest
```

## Deploy to Heroku

The repository includes a Heroku container build (`Dockerfile`) and release
configuration (`heroku.yml`). Authenticate, create an app, provision
Postgres, set the required environment variables, and push the container:

```shell
heroku login
heroku create doctapp-backend
heroku addons:create heroku-postgresql:essential-0 -a doctapp-backend
heroku stack:set container -a doctapp-backend
heroku config:set DJANGO_SECRET_KEY="<long-random-secret>" -a doctapp-backend
heroku config:set DJANGO_ALLOWED_HOSTS="doctapp-backend.herokuapp.com" -a doctapp-backend
heroku config:set DJANGO_SECURE_SSL_REDIRECT="True" -a doctapp-backend
heroku config:set DJANGO_SETTINGS_MODULE="config.settings.production" -a doctapp-backend
git push heroku feat-Doctor-Scheduling:main
```

Local development uses Cloudinary when credentials are configured; otherwise,
uploads are stored in the local `media/` directory. Add your Cloudinary
`CLOUDINARY_URL` to `.env` (or set `CLOUDINARY_CLOUD_NAME`,
`CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET`) to enable Cloudinary locally.
Production media uploads use Cloudinary.

Heroku runs migrations automatically during each release. Verify deployment
at `https://doctapp-backend.herokuapp.com/api/v1/health/`.

## Authentication API

Registering publicly always creates an active `PATIENT`; `DOCTOR` and
`ASSISTANT` accounts must be created or approved by an administrator.

```shell
curl -X POST http://localhost:8000/api/v1/accounts/register/ \
  -H "Content-Type: application/json" \
  -d '{"email":"patient@example.com","password":"SecurePass123!","first_name":"Ada","last_name":"Patient"}'
```

```json
{
  "id": "uuid",
  "email": "patient@example.com",
  "first_name": "Ada",
  "last_name": "Patient",
  "phone_number": "",
  "role": "PATIENT",
  "account_status": "ACTIVE",
  "profile_image": null,
  "created_at": "2026-11-14T20:48:12+0600"
}
```

Login returns `access` and `refresh` tokens:

```shell
curl -X POST http://localhost:8000/api/v1/accounts/login/ \
  -H "Content-Type: application/json" \
  -d '{"email":"patient@example.com","password":"SecurePass123!"}'
```

Send the access token as `Authorization: Bearer <access>` to `GET /api/v1/accounts/me/`,
`PATCH /api/v1/accounts/me/`, and `POST /api/v1/accounts/change-password/`.
Refreshing at `/api/v1/accounts/token/refresh/` rotates the refresh token.
Posting the refresh token to `/api/v1/accounts/logout/` blacklists it.

Password recovery uses `/api/v1/accounts/password-reset/` and
`/api/v1/accounts/password-reset/confirm/`. The request endpoint returns the
same response whether or not the email exists.

OpenAPI is available at `/api/schema/`, with Swagger UI at `/api/docs/`.

## Patient, doctor, and hospital APIs

- `GET/PATCH /api/v1/patients/me/`
- `GET /api/v1/patients/{id}/` (own profile only)
- `GET /api/v1/doctors/`
- `GET /api/v1/doctors/{id}/`
- `GET/PATCH /api/v1/doctors/me/`
- `GET /api/v1/doctors/specialties/`
- `GET /api/v1/doctors/filter-options/`
- `GET/POST /api/v1/doctors/me/assistants/`
- `DELETE /api/v1/doctors/me/assistants/{id}/`
- `GET /api/v1/assistants/me/doctors/`
- `GET/POST /api/v1/hospitals/`
- `GET/PATCH/DELETE /api/v1/hospitals/{id}/`
- `GET/POST /api/v1/chambers/`
- `GET/PATCH/DELETE /api/v1/chambers/{id}/`

Doctor listings expose only profiles with `APPROVED` verification. Patient
profiles are private and object ownership is enforced server-side. Doctor
assistant relationships are active-only and scoped to the associated doctor;
revoking a relationship removes the assistant's access immediately.

## Symptom triage chat

Set `OPENROUTER_API_KEY` in `.env` or the deployment environment. Authenticated
patients can stream a triage conversation with:

- `POST /api/v1/doctors/triage/chat/`
- JSON body: `{"message":"...", "history":[{"role":"user","content":"..."}]}`
- `history` is optional and accepts up to 10 recent `user`/`assistant` messages.

The endpoint returns Server-Sent Events (`token`, `done`, or `error`). The
catalog is read from active specialties and approved doctors with bookable
appointment slots during the next seven days; the next three slots are shown
per doctor. Suggested specialties and doctors are revalidated against the
database before the `done` event. Common personal identifiers are redacted
before user messages and history are sent to OpenRouter.

## Appointment scheduling

- `GET /api/v1/doctors/{id}/availability/?date=YYYY-MM-DD&chamber={chamber_id}`
- `POST /api/v1/appointments/`
- `GET /api/v1/appointments/me/`
- `GET /api/v1/appointments/{id}/`
- `POST /api/v1/appointments/{id}/cancel/`
- `POST /api/v1/appointments/{id}/confirm/`
- `POST /api/v1/appointments/{id}/complete/`
- `GET/POST /api/v1/doctors/me/schedules/`
- `PATCH/DELETE /api/v1/doctors/me/schedules/{id}/`
- `GET/POST /api/v1/doctors/me/exceptions/`
- `PATCH/DELETE /api/v1/doctors/me/exceptions/{id}/`

Schedules are chamber-specific. Availability is calculated server-side from
active recurring schedules, breaks, schedule exceptions, active reserved
appointments, and future-time rules. Appointment timestamps are accepted as
timezone-aware datetimes and stored in UTC.

Booking uses a `SELECT FOR UPDATE` doctor row lock, rechecks overlapping
`PENDING`/`CONFIRMED` appointments inside a transaction, and is also enforced
by a PostgreSQL GiST exclusion constraint on each doctor's
`[start_at, end_at)` range. The migration enables `btree_gist`; PostgreSQL
must therefore use the supplied `postgres:16-alpine` Docker database image.

Doctor specialties are managed as catalog entries in the Django admin. The
specialty endpoint returns active entries as `{id, name}` objects. Public doctor
profiles expose a `specialties` array of those objects; the legacy
`specialty`/`specialization` response fields and `/specializations/` endpoint
remain available for compatibility. `GET /api/v1/doctors/filter-options/`
returns both `specialties` and the legacy `specializations` key.

To edit a doctor's specialties, send their catalog IDs to
`PATCH /api/v1/doctors/me/`, for example:

```json
{"specialties": ["<specialty-uuid-1>", "<specialty-uuid-2>"]}
```

Doctor search supports `search`, `ordering`, and filters such as `specialty`
(one or more specialty UUIDs; specialty names are also accepted for
compatibility), `experience_years`, `consultation_fee`, `hospital`, and
`location`. Doctor and hospital/chamber writes cannot select or change
ownership or verification fields outside the authorized workflow.

Doctors can list patients who have appointments with them:

- `GET /api/v1/patients/managed/`

Assistants can use the same endpoint with a doctor profile ID:

- `GET /api/v1/patients/managed/?doctor_id={doctor_profile_id}`

The assistant must have an active doctor relationship with
`can_view_patient_profiles` enabled. The response is paginated, contains each
patient once, and includes the patient user `id` and `patient_profile_id` when
a profile exists. Use either ID to open that patient's medical reports.

## Patient medical reports

Doctors and their active assistants can upload and update labeled patient
reports; each report can contain one or more images. The patient can view their
own reports but cannot create or update them. Providers can access a patient's
reports only when that doctor has an appointment with the patient.

- `GET/POST /api/v1/medical-records/patients/{patient_id}/reports/`
- `GET/PATCH /api/v1/medical-records/patients/{patient_id}/reports/{report_id}/`

Send report uploads as `multipart/form-data` with a `label` field and one or
more image parts using the same `files`, `images`, or `image` field name. A
`PATCH` can change the label or append more image files. The patient path ID
can be either the patient profile ID from `GET /api/v1/patients/me/` or the
patient user ID from an appointment. Report responses include an `images`
array of image URLs.

## React Native connectivity

The backend listens on port `8000` and Docker publishes it to the host. Set
the React Native app's API base URL according to the device target:

```text
# iOS Simulator
http://localhost:8000/api/v1

# Android Emulator
http://10.0.2.2:8000/api/v1

# Physical device on the same Wi-Fi network
http://<your-computer-LAN-IP>:8000/api/v1
```

Use `GET /health/` to verify connectivity. Native React Native requests do
not require browser CORS configuration; Expo/Web requests are covered by the
development CORS settings. For a physical device, include the computer's LAN
IP in `DJANGO_ALLOWED_HOSTS` and ensure port `8000` is allowed through the
local firewall.

Recommended client token behavior:

1. Store the access and refresh tokens in secure device storage.
2. Send `Authorization: Bearer <access-token>` on protected requests.
3. On a `401`, call `/accounts/token/refresh/`, replace both stored tokens,
   and retry the original request once.
4. If refresh fails, clear tokens and navigate to login.
5. On sign-out, call `/accounts/logout/` with the current refresh token, then
   clear local storage regardless of the response.
