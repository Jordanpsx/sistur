# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do catálogo e da resolução multilabel de contextos do bot."""

from __future__ import annotations

import json

import pytest

from app.models.bot_context_topic import BotContextTopic
from app.models.bot_intelligence import BotIntelligence
from app.models.reservas import ReservaSource
from app.services.bot_context_catalog_service import BotContextCatalogService


def _topic(db, slug: str, **overrides) -> BotContextTopic:
    """Cria um contexto de teste com valores padrão."""
    source = db.session.query(ReservaSource).first()
    if source is None:
        source = ReservaSource(
            name="Local Teste",
            display_name="Local Teste",
            is_active=True,
        )
        db.session.add(source)
        db.session.flush()
    values = {
        "source_id": source.id,
        "slug": slug,
        "title": slug.replace("_", " ").title(),
        "selector_summary": f"Resumo de {slug}",
        "content": f"Regras completas de {slug}.",
        "topics_json": json.dumps([slug]),
        "negative_topics_json": "[]",
        "sample_questions_json": "[]",
        "applies_to_json": "[]",
        "dependencies_json": "[]",
        "conflicts_json": "[]",
        "priority": "informational",
        "version": 1,
        "is_active": True,
    }
    values.update(overrides)
    topic = BotContextTopic(**values)
    db.session.add(topic)
    db.session.commit()
    return topic


def test_catalogo_compacto_omite_conteudo(app, db):
    with app.app_context():
        _topic(
            db,
            "churrasqueira",
            sample_questions_json=json.dumps(["Posso levar churrasqueira?"]),
        )
        result = BotContextCatalogService.listar_catalogo(source_id=1)

    assert result["count"] == 1
    assert result["source"] == "context_catalog"
    assert result["contexts"][0]["sample_questions"] == [
        "Posso levar churrasqueira?"
    ]
    assert "content" not in result["contexts"][0]


def test_catalogo_filtra_modalidade_e_prioridade(app, db):
    with app.app_context():
        _topic(
            db,
            "day_use",
            applies_to_json=json.dumps(["day_use"]),
            priority="critical",
        )
        _topic(
            db,
            "camping",
            applies_to_json=json.dumps(["camping"]),
            priority="informational",
        )
        result = BotContextCatalogService.listar_catalogo(
            source_id=1,
            applies_to="day_use",
            priorities=["critical"],
        )

    assert [context["slug"] for context in result["contexts"]] == ["day_use"]


def test_catalogo_retorna_apenas_versao_ativa_mais_recente(app, db):
    with app.app_context():
        _topic(db, "comida", content="Versão anterior.", version=1)
        _topic(db, "comida", content="Versão atual.", version=2)
        result = BotContextCatalogService.resolver_contextos(
            source_id=1,
            context_slugs=["comida"],
            include_base=False,
        )

    assert result["count"] == 1
    assert result["contexts"][0]["version"] == 2
    assert result["contexts"][0]["content"] == "Versão atual."


def test_resolve_multiplos_contextos_com_base_e_dependencia(app, db):
    with app.app_context():
        geral = _topic(db, "geral", content="Regra base.", version=2)
        comida = _topic(db, "comida", content="Não levar alimentos.")
        churrasqueira = _topic(
            db,
            "churrasqueira",
            content="Não levar churrasqueira portátil.",
            dependencies_json=json.dumps(["comida"]),
            priority="critical",
        )
        result = BotContextCatalogService.resolver_contextos(
            source_id=1,
            context_ids=[churrasqueira.id],
            context_slugs=["churrasqueira"],
        )

    assert [context["slug"] for context in result["contexts"]] == [
        "geral",
        "churrasqueira",
        "comida",
    ]
    assert result["count"] == 3
    assert result["context_refs"][0] == {
        "id": geral.id,
        "slug": "geral",
        "version": 2,
        "source": "context_catalog",
    }
    assert result["merged_content"].count("Não levar churrasqueira portátil.") == 1
    assert comida.id in {ref["id"] for ref in result["context_refs"]}


def test_resolve_comida_e_restaurante_mantem_assuntos_separados(app, db):
    with app.app_context():
        _topic(db, "geral", content="Regra base.")
        _topic(
            db,
            "comida",
            content=(
                "É permitido levar alimentos e bebidas. Vidro é proibido. "
                "Existe restaurante dentro do empreendimento."
            ),
        )
        _topic(
            db,
            "restaurante",
            content="MENU DO RESTAURANTE: prato executivo e bebidas.",
        )

        somente_comida = BotContextCatalogService.resolver_contextos(
            source_id=1,
            context_slugs=["comida"],
        )
        comida_e_restaurante = BotContextCatalogService.resolver_contextos(
            source_id=1,
            context_slugs=["comida", "restaurante"],
        )

    assert "Existe restaurante dentro do empreendimento." in somente_comida["merged_content"]
    assert "MENU DO RESTAURANTE" not in somente_comida["merged_content"]
    assert [context["slug"] for context in comida_e_restaurante["contexts"]] == [
        "geral",
        "comida",
        "restaurante",
    ]
    assert "MENU DO RESTAURANTE" in comida_e_restaurante["merged_content"]


def test_resolve_rejeita_conflito(app, db):
    with app.app_context():
        _topic(db, "day_use", conflicts_json=json.dumps(["camping"]))
        _topic(db, "camping")

        with pytest.raises(ValueError, match="conflita"):
            BotContextCatalogService.resolver_contextos(
                source_id=1,
                context_slugs=["day_use", "camping"],
                include_base=False,
            )


def test_resolve_rejeita_contexto_incompativel_com_modalidade(app, db):
    with app.app_context():
        _topic(db, "camping", applies_to_json=json.dumps(["camping"]))

        with pytest.raises(ValueError, match="não se aplica"):
            BotContextCatalogService.resolver_contextos(
                source_id=1,
                context_slugs=["camping"],
                applies_to="day_use",
                include_base=False,
            )


def test_resolve_rejeita_selecao_vazia_e_slug_desconhecido(app, db):
    with app.app_context():
        _topic(db, "geral")
        with pytest.raises(ValueError, match="ao menos"):
            BotContextCatalogService.resolver_contextos(source_id=1)
        with pytest.raises(ValueError, match="desconhecidos"):
            BotContextCatalogService.resolver_contextos(
                source_id=1,
                context_slugs=["inexistente"]
            )
        with pytest.raises(ValueError, match="applies_to"):
            BotContextCatalogService.resolver_contextos(
                source_id=1,
                context_slugs=["geral"],
                applies_to=123,
            )


def test_fallback_deriva_catalogo_do_bot_intelligence(app, db):
    with app.app_context():
        legacy = BotIntelligence(
            source_id=1,
            category="comida",
            business_rules_text="Não é permitido entrar com alimentos.",
        )
        db.session.add(legacy)
        db.session.commit()

        catalog = BotContextCatalogService.listar_catalogo(source_id=1)
        resolved = BotContextCatalogService.resolver_contextos(
            source_id=1,
            context_slugs=["comida"],
            include_base=False,
        )

    assert catalog["source"] == "legacy_bot_intelligence"
    assert catalog["contexts"][0]["topics"] == ["comida"]
    assert resolved["contexts"][0]["content"] == (
        "Não é permitido entrar com alimentos."
    )
