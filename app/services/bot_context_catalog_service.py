# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Catálogo compacto e resolução de múltiplos contextos do bot."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_

from app.extensions import db
from app.models.bot_context_topic import BotContextTopic
from app.models.bot_intelligence import BotIntelligence


class BotContextCatalogService:
    """Fornece contextos selecionáveis sem persistir estado de conversa."""

    MAX_SELECTED_CONTEXTS = 8
    BASE_CONTEXT_SLUG = "geral"

    @staticmethod
    def _json_list(raw_value: str | None) -> list[str]:
        """Converte um campo JSON textual em lista de strings normalizadas."""
        if not raw_value:
            return []
        try:
            parsed = json.loads(raw_value)
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(parsed, list):
            return []
        return [
            str(value).strip()
            for value in parsed
            if str(value).strip()
        ]

    @classmethod
    def _serialize_topic(
        cls,
        topic: BotContextTopic,
        *,
        include_content: bool,
    ) -> dict[str, Any]:
        """Serializa um contexto novo no contrato da API."""
        data: dict[str, Any] = {
            "id": topic.id,
            "slug": topic.slug,
            "title": topic.title,
            "selector_summary": topic.selector_summary,
            "topics": cls._json_list(topic.topics_json),
            "negative_topics": cls._json_list(topic.negative_topics_json),
            "sample_questions": cls._json_list(topic.sample_questions_json),
            "applies_to": cls._json_list(topic.applies_to_json),
            "dependencies": cls._json_list(topic.dependencies_json),
            "conflicts": cls._json_list(topic.conflicts_json),
            "priority": topic.priority,
            "version": topic.version,
            "source": "context_catalog",
        }
        if include_content:
            data["content"] = topic.content
        return data

    @staticmethod
    def _legacy_summary(registro: BotIntelligence) -> str:
        """Produz resumo compacto para um contexto legado."""
        rules = " ".join((registro.business_rules_text or "").split())
        if rules:
            return rules[:280]
        return f"Informações e regras gerais da categoria {registro.category}."

    @classmethod
    def _serialize_legacy(
        cls,
        registro: BotIntelligence,
        *,
        include_content: bool,
    ) -> dict[str, Any]:
        """Adapta BotIntelligence ao contrato do catálogo sem duplicar dados."""
        data: dict[str, Any] = {
            "id": registro.id,
            "slug": registro.category,
            "title": registro.category.replace("_", " ").replace("-", " ").title(),
            "selector_summary": cls._legacy_summary(registro),
            "topics": [registro.category],
            "negative_topics": [],
            "sample_questions": [],
            "applies_to": [],
            "dependencies": [],
            "conflicts": [],
            "priority": "informational",
            "version": 1,
            "source": "legacy_bot_intelligence",
        }
        if include_content:
            data["content"] = registro.business_rules_text or ""
        return data

    @classmethod
    def _active_catalog(
        cls,
        *,
        source_id: int,
        include_content: bool,
    ) -> list[dict[str, Any]]:
        """Carrega o catálogo vigente ou aplica o fallback legado."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        topics = (
            db.session.query(BotContextTopic)
            .filter(
                BotContextTopic.is_active.is_(True),
                BotContextTopic.source_id == source_id,
                or_(
                    BotContextTopic.valid_from.is_(None),
                    BotContextTopic.valid_from <= now,
                ),
                or_(
                    BotContextTopic.valid_until.is_(None),
                    BotContextTopic.valid_until > now,
                ),
            )
            .order_by(BotContextTopic.slug, BotContextTopic.version.desc())
            .all()
        )
        if topics:
            latest_by_slug: dict[str, BotContextTopic] = {}
            for topic in topics:
                latest_by_slug.setdefault(topic.slug.casefold(), topic)
            serialized = [
                cls._serialize_topic(topic, include_content=include_content)
                for topic in latest_by_slug.values()
            ]
            priority_order = {
                "critical": 0,
                "operational": 1,
                "informational": 2,
            }
            return sorted(
                serialized,
                key=lambda context: (
                    priority_order.get(context["priority"].casefold(), 99),
                    context["slug"],
                ),
            )

        legacy = (
            db.session.query(BotIntelligence)
            .filter(BotIntelligence.source_id == source_id)
            .order_by(BotIntelligence.category)
            .all()
        )
        return [
            cls._serialize_legacy(registro, include_content=include_content)
            for registro in legacy
        ]

    @staticmethod
    def _matches_applies_to(context: dict[str, Any], applies_to: str | None) -> bool:
        """Verifica modalidade, tratando lista vazia como contexto transversal."""
        if not applies_to:
            return True
        supported = {
            value.casefold()
            for value in context.get("applies_to", [])
        }
        return not supported or applies_to.casefold() in supported

    @classmethod
    def listar_catalogo(
        cls,
        *,
        source_id: int,
        applies_to: str | None = None,
        priorities: list[str] | None = None,
    ) -> dict[str, Any]:
        """Retorna metadados compactos para o seletor multilabel.

        Args:
            applies_to: Modalidade opcional, como ``day_use`` ou ``camping``.
            priorities: Prioridades opcionais aceitas no resultado.

        Returns:
            Dicionário com os contextos, a contagem e a origem dos dados.
        """
        contexts = cls._active_catalog(
            source_id=source_id,
            include_content=False,
        )
        normalized_priorities = {
            priority.strip().casefold()
            for priority in (priorities or [])
            if priority.strip()
        }
        contexts = [
            context
            for context in contexts
            if cls._matches_applies_to(context, applies_to)
            and (
                not normalized_priorities
                or context["priority"].casefold() in normalized_priorities
            )
        ]
        sources = sorted({context["source"] for context in contexts})
        return {
            "source_id": source_id,
            "contexts": contexts,
            "count": len(contexts),
            "source": sources[0] if len(sources) == 1 else "mixed",
        }

    @classmethod
    def resolver_contextos(
        cls,
        *,
        source_id: int,
        context_ids: list[int] | None = None,
        context_slugs: list[str] | None = None,
        applies_to: str | None = None,
        include_base: bool = True,
    ) -> dict[str, Any]:
        """Resolve seleção multilabel em blocos completos para o prompt.

        Args:
            context_ids: IDs selecionados pelo consumidor.
            context_slugs: Slugs selecionados pelo consumidor.
            applies_to: Modalidade usada para validar aplicabilidade.
            include_base: Inclui o contexto ``geral`` quando disponível.

        Returns:
            Contextos completos e texto combinado, com IDs e versões.

        Raises:
            ValueError: Se a seleção for inválida, desconhecida ou conflitante.
        """
        ids = context_ids or []
        slugs = context_slugs or []
        if applies_to is not None and not isinstance(applies_to, str):
            raise ValueError("'applies_to' deve ser uma string.")
        if not ids and not slugs:
            raise ValueError("Informe ao menos um context_id ou context_slug.")
        if any(isinstance(value, bool) or not isinstance(value, int) for value in ids):
            raise ValueError("'context_ids' deve conter apenas inteiros.")
        if any(not isinstance(value, str) or not value.strip() for value in slugs):
            raise ValueError("'context_slugs' deve conter apenas strings não vazias.")

        requested_slugs = {value.strip().casefold() for value in slugs}
        requested_ids = set(ids)
        catalog = cls._active_catalog(
            source_id=source_id,
            include_content=True,
        )
        by_slug = {context["slug"].casefold(): context for context in catalog}
        by_id = {context["id"]: context for context in catalog}

        unknown_ids = sorted(requested_ids - set(by_id))
        unknown_slugs = sorted(requested_slugs - set(by_slug))
        if unknown_ids or unknown_slugs:
            details = []
            if unknown_ids:
                details.append(f"IDs desconhecidos: {unknown_ids}")
            if unknown_slugs:
                details.append(f"slugs desconhecidos: {unknown_slugs}")
            raise ValueError("; ".join(details) + ".")

        selected_by_slug = {
            context["slug"].casefold(): context
            for context in (
                [by_id[value] for value in requested_ids]
                + [by_slug[value] for value in requested_slugs]
            )
        }
        if include_base and cls.BASE_CONTEXT_SLUG in by_slug:
            selected_by_slug.setdefault(
                cls.BASE_CONTEXT_SLUG,
                by_slug[cls.BASE_CONTEXT_SLUG],
            )

        pending_dependencies = [
            dependency.casefold()
            for context in selected_by_slug.values()
            for dependency in context["dependencies"]
        ]
        while pending_dependencies:
            dependency = pending_dependencies.pop()
            if dependency in selected_by_slug:
                continue
            dependency_context = by_slug.get(dependency)
            if dependency_context is None:
                raise ValueError(
                    f"Dependência '{dependency}' não está ativa no catálogo."
                )
            selected_by_slug[dependency] = dependency_context
            pending_dependencies.extend(
                value.casefold()
                for value in dependency_context["dependencies"]
            )

        if len(selected_by_slug) > cls.MAX_SELECTED_CONTEXTS:
            raise ValueError(
                f"A seleção excede o limite de {cls.MAX_SELECTED_CONTEXTS} contextos."
            )

        selected_slugs = set(selected_by_slug)
        for context in selected_by_slug.values():
            conflicts = {
                value.casefold()
                for value in context["conflicts"]
            } & selected_slugs
            if conflicts:
                raise ValueError(
                    f"Contexto '{context['slug']}' conflita com "
                    f"{', '.join(sorted(conflicts))}."
                )
            if not cls._matches_applies_to(context, applies_to):
                raise ValueError(
                    f"Contexto '{context['slug']}' não se aplica a '{applies_to}'."
                )

        priority_order = {"critical": 0, "operational": 1, "informational": 2}
        resolved = sorted(
            selected_by_slug.values(),
            key=lambda context: (
                context["slug"] != cls.BASE_CONTEXT_SLUG,
                priority_order.get(context["priority"].casefold(), 99),
                context["slug"],
            ),
        )
        merged_content = "\n\n".join(
            f"## CONTEXTO: {context['title']} "
            f"[{context['slug']}@v{context['version']}]\n{context['content']}"
            for context in resolved
            if context["content"].strip()
        )
        return {
            "source_id": source_id,
            "contexts": resolved,
            "count": len(resolved),
            "context_refs": [
                {
                    "id": context["id"],
                    "slug": context["slug"],
                    "version": context["version"],
                    "source": context["source"],
                }
                for context in resolved
            ],
            "merged_content": merged_content,
        }
