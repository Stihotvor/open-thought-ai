"""Fixed values of the local compose stack, shared by ota-setup-env and the compose file."""

GATEWAY_IP = "172.29.77.1"
SPEACHES_IP = "172.29.77.10"
LLM_IP = "172.29.77.11"
DEVICE_ID = "kitchen"
DB_NAME = "ota"
DB_HOST = "postgres"
CHAT_MODEL = "qwen3.5-4b"
STT_MODEL = "Systran/faster-whisper-small"
# A Piper voice model id; T10 confirms the exact id against the speaches model list.
TTS_MODEL = "speaches-ai/piper-en_US-amy-medium"
TTS_MODEL_PL = "speaches-ai/piper-pl_PL-darkman-medium"
TTS_MODEL_UK = "speaches-ai/piper-uk_UA-ukrainian_tts-medium"
LOCAL_KEY = "local"
TURN_DEADLINE_S = 60
