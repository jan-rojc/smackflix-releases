"""Constants of the Smackflix Assistant; the Firebase project is the one the apps use."""

DOMAIN = "smackflix"

FIREBASE_WEB_API_KEY = "AIzaSyAlBz9Td4Rm_F-k6KsOVm-KlrLP76OJTgA"
FIREBASE_DATABASE_URL = "https://smackflix-990b2-default-rtdb.europe-west1.firebasedatabase.app"

# Google's sign-in for devices without a browser; the same OAuth client as
# the Smackflix Downloader (config_defaults.py in the Smackflix source).
GOOGLE_DEVICE_CLIENT_ID = "41032583178-b7ulga10ij0l016evutjgl4sn0d2an2r.apps.googleusercontent.com"
GOOGLE_DEVICE_CLIENT_SECRET = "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"

CONF_REFRESH_TOKEN = "refresh_token"
CONF_UID = "uid"
CONF_EMAIL = "email"
CONF_DEFAULT_PC = "default_pc"

# Fired on Home Assistant's event bus for every Smackflix event.
EVENT_SMACKFLIX = "smackflix_event"
PC_EVENT_TYPES = ["episode_started", "episode_finished", "about_to_sleep"]
DOWNLOADER_EVENT_TYPES = ["download_finished"]

SIGNAL_NEW_DEVICE = "smackflix_new_device_{entry_id}"
SIGNAL_UPDATE = "smackflix_update_{entry_id}_{agent_id}"
SIGNAL_EVENT = "smackflix_event_{entry_id}_{agent_id}"
