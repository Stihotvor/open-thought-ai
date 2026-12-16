"""Fixed values of the local compose stack, shared by ota-setup-env and the compose file."""

GATEWAY_IP = "172.29.77.1"
SPEACHES_IP = "172.29.77.10"
LLM_IP = "172.29.77.11"
DEVICE_ID = "kitchen"
DB_NAME = "ota"
DB_HOST = "postgres"
CHAT_MODEL = "nanbeige4.3-3b"
STT_MODEL = "Systran/faster-whisper-small"
# A Piper voice model id; T10 confirms the exact id against the speaches model list.
TTS_MODEL = "speaches-ai/piper-en_US-amy-medium"
LOCAL_KEY = "local"
TURN_DEADLINE_S = 30
