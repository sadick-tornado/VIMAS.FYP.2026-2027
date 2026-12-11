# Camera configuration

The API supports USB webcam device indices, RTSP/HTTP IP sources, and local video files. Add cameras in Camera Manager using `0`, an existing local file path, or a complete `rtsp://`/`http(s)://` URL. The backend infers source type from the value. The current simplified SPA form does not expose every advanced camera field; the API accepts `source_type`, `username`, `password`, `description`, and `enabled` in addition to source/name/location.

Use the Test Connection button to open the source and read one frame through OpenCV. A valid-looking URL is not treated as online. Monitoring status changes only after a worker opens and reads frames or reports an error. Do not run long camera-open requests through an untrusted network; RTSP connection timeouts vary by OpenCV backend.

For authenticated RTSP, supply username/password as separate API fields or paste credentials in the URL. The backend removes inline URL credentials before storing the URI and encrypts the password using `APP_SECRET`. Change `APP_SECRET` only with a plan to re-enter camera secrets; ciphertext cannot be decrypted after the key changes. API responses redact credentials.

Common issues include disabled OS camera permissions, wrong webcam index, device contention, RTSP path/codec mismatch, firewall/VLAN isolation, incorrect credentials, and unsupported codecs. Start with one stream, verify locally with a media player, and lower `FRAME_INTERVAL`/resolution or use a lightweight model when CPU is saturated. No physical camera was available for acceptance testing in this environment.
