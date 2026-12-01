# Path 3: stateless signed cookie
HMAC-signed cookie, secret OTA_WEB_SESSION_SECRET. In-memory revocation set and lockout. Restart loses revocation, so a logged-out cookie works again up to 8 h unless a boot epoch binds the signature (then it is not stateless any more). New secret to manage. Effort M. Weakest for E9 logout.
