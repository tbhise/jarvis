"""The local FastAPI backend. The dashboard talks to this - never to SQLite
or ``ConfigService`` directly - so the browser process never needs filesystem
or database access.
"""
