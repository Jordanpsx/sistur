# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

# IMPORTANTE: eventlet monkey_patch deve ser executado antes de qualquer
# outro import. Necessário para Flask-SocketIO com gunicorn -k eventlet.
import eventlet
eventlet.monkey_patch()

from app import create_app  # noqa: E402

app = create_app("production")
