# Security and privacy

VIMAS binds to `127.0.0.1` by default. The frontend and API are intended for one local operator workstation; exposing the host or changing CORS/bind address requires deliberate network controls, TLS, authentication review, firewall rules, and deployment hardening. Do not expose the development Vite server or unaudited API to the public internet.

Passwords are hashed with scrypt. API requests use signed bearer tokens with a configurable lifetime. Camera passwords are encrypted using a Fernet key derived from `APP_SECRET`; never commit `.env`, and use a long random secret. Replacing the secret invalidates tokens and prevents decrypting prior camera credentials. RTSP credentials embedded in a URL are stripped before persistence; API responses redact userinfo.

The first registered account becomes the initial administrator. After setup, only an administrator can create accounts. The Administrator, Operator, and Viewer permission matrix is enforced by API dependencies; hidden navigation controls are not the security boundary. Deactivated users lose access immediately, and administrators cannot disable, demote, or delete their own account or the last active administrator. Permanent account deletion also removes that user's video-analysis history and media; camera/security event records are retained.

The User management screen manages account roles, activation, password resets, and deletion. Security & system logs is separate from camera Events: audit records include sign-ins, API write actions, and screen navigation, while backend 5xx and unhandled request exceptions are stored as system errors. Both log types are visible only to administrators and are pruned after 90 days. The retention window does not replace organization-specific backup and privacy policies.

Video may reveal people, homes, or workplace operations. Obtain appropriate authorization, post notices as required, restrict access to the host/files, configure retention manually, and delete data lawfully. Local event clips/snapshots are not encrypted at rest by the application. Backups must be protected separately. Seeded examples explicitly carry a DEMO DATA label and do not represent actual surveillance.

Uploads are extension/size checked and stored in the project data directory. Evidence paths are constrained to configured storage on retrieval. Rate limiting and external notification integrations are not currently provided.
