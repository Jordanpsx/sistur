# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Configuração isolada de cada instância local do Bot Intelligence."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.core.audit import AuditService
from app.extensions import db
from app.models.bot_venue_config import BotVenueConfig
from app.models.reservas import ReservaSource
from app.services.base import BaseService


class BotVenueConfigService(BaseService):
    """Consulta e altera configurações globais do bot por ReservaSource."""

    @staticmethod
    def obter_source(
        *,
        source_id: int | None = None,
        inbox_id: int | None = None,
    ) -> ReservaSource:
        """Resolve um local ativo por ID interno ou inbox do Chatwoot."""
        query = db.session.query(ReservaSource).filter(
            ReservaSource.deleted_at.is_(None),
            ReservaSource.is_active.is_(True),
        )
        if source_id is not None:
            query = query.filter(ReservaSource.id == source_id)
        elif inbox_id is not None:
            query = query.filter(ReservaSource.inbox_id == inbox_id)
        else:
            raise ValueError("Informe source_id ou inbox_id.")

        source = query.first()
        if source is None:
            reference = (
                f"source_id '{source_id}'"
                if source_id is not None
                else f"inbox_id '{inbox_id}'"
            )
            raise ValueError(f"Nenhum local ativo configurado para {reference}.")
        return source

    @staticmethod
    def obter_ou_criar(source_id: int) -> BotVenueConfig:
        """Retorna a configuração do local, criando defaults vazios se necessário."""
        source = BotVenueConfigService.obter_source(source_id=source_id)
        config = (
            db.session.query(BotVenueConfig)
            .filter(BotVenueConfig.source_id == source.id)
            .first()
        )
        if config is None:
            config = BotVenueConfig(source_id=source.id, is_active=True)
            db.session.add(config)
            db.session.commit()
        return config

    @staticmethod
    def listar_sources_com_config() -> list[tuple[ReservaSource, BotVenueConfig]]:
        """Lista locais ativos e garante uma configuração para cada um."""
        sources = (
            db.session.query(ReservaSource)
            .filter(
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.display_name, ReservaSource.name)
            .all()
        )
        result = []
        for source in sources:
            result.append((
                source,
                BotVenueConfigService.obter_ou_criar(source.id),
            ))
        return result

    @staticmethod
    def parse_json_list(raw_value: str | None) -> list[dict[str, Any]]:
        """Converte configuração JSON textual em lista de objetos."""
        if not raw_value:
            return []
        try:
            parsed = json.loads(raw_value)
        except (TypeError, json.JSONDecodeError):
            return []
        return parsed if isinstance(parsed, list) else []

    @staticmethod
    def parse_identity(raw_value: str | None) -> dict[str, Any]:
        """Converte identity_json textual em dicionário."""
        if not raw_value:
            return {}
        try:
            parsed = json.loads(raw_value)
        except (TypeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def parse_tools(raw_value: str | None) -> dict[str, Any]:
        """Converte tools_json textual em dicionário com ai_config."""
        if not raw_value:
            return {}
        try:
            parsed = json.loads(raw_value)
        except (TypeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @staticmethod
    def atualizar(
        source_id: int,
        *,
        identity_json: str | None = None,
        tools_json: str | None = None,
        global_rules_json: str | None = None,
        agent_routing_json: str | None = None,
        is_active: bool | None = None,
        ator_id: int | None = None,
    ) -> BotVenueConfig:
        """Atualiza campos informados e audita a configuração do local."""
        config = BotVenueConfigService.obter_ou_criar(source_id)
        fields = [
            "id",
            "source_id",
            "identity_json",
            "tools_json",
            "global_rules_json",
            "agent_routing_json",
            "is_active",
            "updated_at",
        ]
        previous_state = BaseService._snapshot(config, fields)

        if identity_json is not None:
            config.identity_json = identity_json or None
        if tools_json is not None:
            config.tools_json = tools_json or None
        if global_rules_json is not None:
            BotVenueConfigService.parse_json_list(global_rules_json)
            config.global_rules_json = global_rules_json or None
        if agent_routing_json is not None:
            BotVenueConfigService.parse_json_list(agent_routing_json)
            config.agent_routing_json = agent_routing_json or None
        if is_active is not None:
            config.is_active = bool(is_active)
        config.updated_at = datetime.now(timezone.utc)

        AuditService.log_update(
            "bot_venue_config",
            config.id,
            previous_state,
            BaseService._snapshot(config, fields),
            actor_id=ator_id,
        )
        db.session.commit()
        return config
