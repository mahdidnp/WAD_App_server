# WAD Web Application — HTTP/API architecture

This revision changes the device transport from MQTT to HTTPS and introduces an API layer shared by the browser application and a future Android application.

## Architecture

- Django REST Framework exposes the application and ESP APIs under `/api/`.
- Device B is the only ESP that communicates with the server. One `Device` row represents the complete Device A–Device B pair.
- Device A has no separate server-side record.
- Device registration is separate from configuration and End User assignment.
- The ESP bootstrap key is used only to register the device identity. Main Client configuration provisions a unique per-device secret. Subsequent ESP requests use HTTP Basic authentication over HTTPS, with the secret stored as a Django password hash.
- Device B posts event-driven telemetry to Django. Django stores the JSON event and queues Telegram fan-out through Celery.
- Device B polls for queued commands and acknowledges execution over HTTPS. There is no MQTT broker, listener or publisher in this revision.
- Application roles (`MAIN_USER`, `CARETAKER`, `END_USER`) are independent of Django Admin privileges (`is_staff` and `is_superuser`).

## Setup

1. Create a PostgreSQL database and Redis instance.
2. Create the environment file:

   ```bash
   cp .env.example .env
   ```

3. Set a new `DJANGO_SECRET_KEY`, database credentials, `DEVICE_REGISTRATION_KEY`, Telegram bot token/username, allowed hosts and trusted origins. Do not reuse credentials that were present in the previously uploaded archive; rotate them.
4. Install dependencies and migrate:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py createsuperuser
   ```

5. Create the application Main Client separately. Register a normal WAD user through `/signup/`, then run:

   ```bash
   python manage.py set_account_role <username> MAIN_USER
   ```

   The Main Client is not granted Django Admin access. The technical Django superuser remains the only account with Django Admin privileges.

6. Start the web server and Celery worker:

   ```bash
   python manage.py runserver
   celery -A WAD_App_Sever worker -l INFO
   ```

   The Redis cache is used by the Telegram bot management commands. Run the existing Telegram webhook/polling setup as appropriate for your deployment.

## Device provisioning flow

1. A newly powered Device B registers its factory identifier (normally its unique MAC/serial) using `POST /api/device/register/` with the shared `registration_key`. This creates an unconfigured record. `device_id` is unique.
2. Main Client calls `POST /api/admin/devices/provision/` with `device_id` and the one device name. The response contains `device_secret` exactly once. Provision the ESP securely with that secret.
3. Main Client assigns the configured device to an End User using `POST /api/admin/devices/{device_id}/assign/`.
4. Unconfigured devices cannot authenticate for telemetry or command polling. They must be powered and network-connected to receive an identification command; the physical LED/buzzer behavior is implemented by ESP firmware.

## ESP HTTP contract

All ESP endpoints use HTTPS and HTTP Basic authentication after provisioning. Basic username is the normalized device identifier (lowercase, with `:` and `-` separators removed); password is the unique `device_secret`.

- `POST /api/device/telemetry/` — JSON object containing one event/telemetry payload. Returns `202`.
- `GET /api/device/commands/poll/` — returns either `{"command": null}` or a command containing `command_id`, `command` and `payload`.
- `POST /api/device/commands/{command_id}/ack/` — JSON such as `{"success": true, "result": {}}` or `{"success": false, "error": "..."}`.

The ESP should not execute a command twice. A delivered command remains outstanding until acknowledged or expired; polling returns no second command while one is awaiting acknowledgement.

## Application API

User APIs accept DRF token authentication (`Authorization: Token <key>`) or same-origin Django session authentication.

- `POST /api/auth/token/` — obtain a token using `username` and `password`.
- `GET /api/auth/me/` — current WAD role.
- `GET /api/devices/` — devices visible to the current role.
- `GET /api/devices/{device_id}/telemetry/` — recent telemetry records.
- `GET|POST /api/devices/{device_id}/commands/` — command history / send an authorized command.
- `POST /api/device/voice-recordings/` — Device B uploads an audio file as multipart field `audio` (maximum 25 MB).
- `GET /api/devices/{device_id}/voice-recordings/` and `GET /api/voice-recordings/{id}/download/` — authorized users list and retrieve recordings.
- `POST /api/devices/{device_id}/panic/` — send a silent panic notification; End Users retain this permission even when a caretaker is assigned.
- `POST /api/admin/users/` and `GET /api/admin/users/` — Main Client user management (create End User or Caretaker).
- `GET /api/users/{account_id}/profile/` and Main Client `PATCH` — full name, addresses, phone numbers and email addresses.
- `POST /api/admin/devices/provision/` — configure/register a device and issue its unique secret.
- `POST /api/admin/devices/{device_id}/assign/` — assign or unassign a configured device.
- `PATCH /api/admin/devices/{device_id}/` — rename or set distance threshold.
- `POST /api/admin/caretaker-assignments/` and `DELETE /api/admin/caretaker-assignments/` — assign/unassign a caretaker to an End User.
- `POST /api/caretaker/shift/` with `{"action":"activate"}` or `{"action":"deactivate"}` — activate/deactivate a caretaker shift.
- `GET /api/admin/caretaker-deactivations/` and `POST /api/admin/caretaker-deactivations/{account_id}/review/` — review pending deactivation requests.
- `GET|POST /api/telegram/` — list linked Telegram accounts/requests and request ADD or REMOVE.
- `GET /api/admin/telegram-requests/` and `POST /api/admin/telegram-requests/{request_id}/review/` — Main Client approval.
- `GET /api/admin/threshold-requests/` and `POST /api/admin/threshold-requests/{request_id}/review/` — Main Client threshold approval.

## Caretaker coverage and notification routing

Caretaker assignments are to End Users, and therefore cover every device owned by that End User. A caretaker may deactivate immediately only when the union of other active caretakers' assignments covers every End User assigned to the leaving caretaker. Otherwise the deactivation becomes pending, the caretaker remains active, and Main Client is notified. When another caretaker activates and provides complete coverage, an eligible pending deactivation is completed automatically. Main Client can review/resolve pending deactivations.

Telegram routing is evaluated when the event is dispatched:

- No caretaker assigned: all linked End User Telegram accounts.
- One or more assigned caretakers active: all linked Telegram accounts of all active caretakers covering that End User.
- Caretaker assigned but none active: all linked Main Client Telegram accounts.

Each Telegram recipient is sent through an independent Celery task. A blocked or failed recipient does not cancel delivery to other recipients.

## Existing data migration

The migrations preserve existing account/device tables where possible, transfer any legacy single Telegram chat ID into the new multi-recipient table, supersede old pending CLAIM/UNCLAIM commands, and remove obsolete MQTT credentials, pairing-code/claim fields and legacy single-recipient fields. Existing devices become unconfigured after migration because their old broker credentials cannot authenticate to the HTTP API; Main Client must provision each device again and install its new unique HTTPS credential. Existing device ownership is retained. Back up PostgreSQL before applying migrations:

```bash
PGPASSWORD="$DB_PASSWORD" pg_dump -Fc -h "$DB_HOST" -U "$DB_USER" "$DB_NAME" > wad-before-http-refactor.dump
python manage.py migrate
```

## Important implementation boundary

This archive implements the API/backend foundation and updates the existing minimal dashboard to reflect the new account/device/Telegram model. It does not yet provide a complete polished Main Client, Caretaker and End User frontend for every API workflow. Those panels must call the APIs above; the API permission checks are authoritative and must not be replaced by frontend-only restrictions.

The ESP firmware must also be updated to implement the HTTPS bootstrap, per-device Basic credentials, telemetry POST, command polling and command acknowledgement contract. The Django project cannot make existing MQTT firmware speak HTTP by itself. Do not expose `MEDIA_ROOT` as a public static directory; voice recordings should be retrieved through the authenticated download API.
