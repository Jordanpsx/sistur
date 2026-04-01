# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

from flask import Blueprint

bp = Blueprint("bot_api", __name__)

from app.blueprints.bot_api import routes  # noqa: E402, F401
