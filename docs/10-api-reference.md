# API reference

FastAPI's generated OpenAPI/Swagger UI is available at `http://127.0.0.1:8000/docs`; schema at `/openapi.json`. Except `/`, `/api/health`, and registration/login, endpoints require `Authorization: Bearer <access_token>`. The local WebSocket endpoint is `/api/ws?token=<access_token>`.

| Area | Main endpoints |
|---|---|
| Authentication | `POST /api/auth/register` (initial setup or administrator), `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` |
| Security administration (admin only) | `GET /api/security/roles`, `GET/POST /api/security/users`, `PATCH/DELETE /api/security/users/{id}`, `GET /api/security/logs?type=audit|system`, `DELETE /api/security/logs/expired`; authenticated users record screen navigation with `POST /api/security/activity` |
| Cameras | `GET/POST /api/cameras`, `PUT/PATCH/DELETE /api/cameras/{id}`, `POST /api/cameras/{id}/test`, `GET /api/cameras/{id}/status` |
| Models | `GET /api/models`, `POST /api/models/register`, `POST /api/models/{id}/load`, `POST /api/models/{id}/unload`, `DELETE /api/models/{id}` |
| Rules/zones | `GET/POST /api/rules`, `PATCH/DELETE /api/rules/{id}`, `GET/POST /api/zones`, `PATCH/DELETE /api/zones/{id}` |
| Monitoring | `GET /api/monitoring`, `POST /api/monitoring/start`, `POST /api/monitoring/stop` |
| Events | `GET /api/events` with `search`, `camera_id`, `severity`, `status`, `from_date`, `to_date`, `limit`, `offset`; `GET/PATCH /api/events/{id}` |
| Video analysis | `POST /api/analysis` multipart `file`, `GET /api/analysis/{id}`, `DELETE /api/analysis/{id}`, `GET /api/analysis/{id}/export` |
| Diagnostics/config | `GET /api/health`, `GET /api/system/health`, `GET /api/settings`, admin-only `PUT /api/settings` |

Roles are Administrator (all permissions), Operator (camera/rule/monitoring/analysis operations and event status updates), and Viewer (read-only workspace). Security logs are separate from camera event records and retain the most recent 90 days.

Registration example:

```bash
curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"name":"Operator","email":"operator@example.com","password":"use-a-long-password"}'
```

Camera example (webcam 0):

```bash
curl -X POST http://127.0.0.1:8000/api/cameras \
  -H 'Authorization: Bearer TOKEN' -H 'Content-Type: application/json' \
  -d '{"name":"Desk webcam","source":"0","location":"Office"}'
```

Model registration expects an existing weight path under the configured model weights directory; actual validation requires the optional Ultralytics package. Analysis progress is backend-reported, not a timer. In-process job status and WebSocket connections are not shared across multiple backend processes; run one local API instance.
