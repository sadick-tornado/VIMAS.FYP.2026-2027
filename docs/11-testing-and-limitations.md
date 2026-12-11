# Testing and verification status

Run `python -m pytest` from `backend/` for security, rule-geometry/schedule/cooldown, tracking, and API integration tests. Integration tests use in-memory SQLite via dependency injection and do not replace PostgreSQL migrations. Run frontend checks with `cd frontend && npm run build`.

This sandbox has no physical camera or operator-provided model weights. Therefore successful hardware connections, actual trained-weight inference, model-specific class quality, throughput/FPS, GPU operation, and output codec compatibility are not certified here. Ultralytics/PyTorch are optional and were not installed for the project build; model endpoints should fail visibly when that runtime is missing. The frontend production build passed during project creation.

Known scope limits: live video is not rendered as an authenticated camera stream inside the SPA; it reports API/monitor/WebSocket state and messages. Zone coordinates are entered numerically, not drawn on an image. Proximity, unattended-object semantics, email/desktop/webhook delivery, PDF report generation, and automatic retention deletion are not implemented as production services. Analysis job results are held in memory and not restart-persistent. Clip output is sampled, depends on OpenCV codecs, and is not a certified evidence chain. The project should be extended/tested on the target hardware before operational reliance.

For manual camera verification, register an actual source, click Test Connection, then enable it and start monitoring after activating a YOLO model. Confirm online status only after frames arrive; inspect `data/snapshots` and `data/recordings` for actual outputs.
