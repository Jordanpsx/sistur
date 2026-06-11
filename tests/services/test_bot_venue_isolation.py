# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do isolamento completo do Bot Intelligence por local."""

from __future__ import annotations

from app.models.bot_intelligence import BotIntelligence
from app.models.reservas import ReservaSource
from app.services.bot_context_service import BotContextService
from app.services.bot_venue_config_service import BotVenueConfigService


def _source(db, name: str, inbox_id: int) -> ReservaSource:
    source = ReservaSource(
        name=name,
        display_name=name,
        inbox_id=inbox_id,
        is_active=True,
    )
    db.session.add(source)
    db.session.flush()
    return source


def test_mesmo_slug_pode_existir_em_dois_locais(app, db):
    with app.app_context():
        cachoeira = _source(db, "Cachoeira", 2)
        vinhedo = _source(db, "Vinhedo", 3)
        db.session.add_all([
            BotIntelligence(
                source_id=cachoeira.id,
                category="geral",
                business_rules_text="Regra exclusiva da Cachoeira.",
            ),
            BotIntelligence(
                source_id=vinhedo.id,
                category="geral",
                business_rules_text="Regra exclusiva do Vinhedo.",
            ),
        ])
        db.session.commit()

        contexto_cachoeira = BotContextService.obter_contexto_v2(
            "geral",
            source_id=cachoeira.id,
        )
        contexto_vinhedo = BotContextService.obter_contexto_v2(
            "geral",
            source_id=vinhedo.id,
        )

    assert "Cachoeira" in contexto_cachoeira["context_block"]
    assert "Vinhedo" not in contexto_cachoeira["context_block"]
    assert "Vinhedo" in contexto_vinhedo["context_block"]
    assert "Cachoeira" not in contexto_vinhedo["context_block"]


def test_slug_ambiguo_sem_local_e_rejeitado(app, db):
    with app.app_context():
        cachoeira = _source(db, "Cachoeira", 2)
        vinhedo = _source(db, "Vinhedo", 3)
        db.session.add_all([
            BotIntelligence(source_id=cachoeira.id, category="geral"),
            BotIntelligence(source_id=vinhedo.id, category="geral"),
        ])
        db.session.commit()

        try:
            BotContextService.obter_contexto_v2("geral")
        except ValueError as exc:
            message = str(exc)
        else:
            raise AssertionError("Categoria ambígua deveria falhar.")

    assert "mais de um local" in message


def test_blocos_globais_sao_independentes(app, db):
    with app.app_context():
        cachoeira = _source(db, "Cachoeira", 2)
        vinhedo = _source(db, "Vinhedo", 3)
        db.session.add_all([
            BotIntelligence(source_id=cachoeira.id, category="geral"),
            BotIntelligence(source_id=vinhedo.id, category="geral"),
        ])
        db.session.commit()
        BotVenueConfigService.atualizar(
            cachoeira.id,
            global_rules_json="GLOBAL CACHOEIRA",
        )
        BotVenueConfigService.atualizar(
            vinhedo.id,
            global_rules_json="GLOBAL VINHEDO",
        )

        contexto_cachoeira = BotContextService.obter_contexto_v2(
            "geral",
            source_id=cachoeira.id,
        )
        contexto_vinhedo = BotContextService.obter_contexto_v2(
            "geral",
            source_id=vinhedo.id,
        )

    assert "GLOBAL CACHOEIRA" in contexto_cachoeira["global_block"]
    assert "GLOBAL VINHEDO" not in contexto_cachoeira["global_block"]
    assert "GLOBAL VINHEDO" in contexto_vinhedo["global_block"]


def test_resolucao_por_inbox_escolhe_local_correto(app, db):
    with app.app_context():
        cachoeira = _source(db, "Cachoeira", 2)
        vinhedo = _source(db, "Vinhedo", 3)
        db.session.add_all([
            BotIntelligence(
                source_id=cachoeira.id,
                category="geral",
                business_rules_text="Somente Cachoeira.",
            ),
            BotIntelligence(
                source_id=vinhedo.id,
                category="geral",
                business_rules_text="Somente Vinhedo.",
            ),
        ])
        db.session.commit()

        contexto = BotContextService.obter_contexto_v2_por_inbox(3)

    assert contexto["source_id"] == vinhedo.id
    assert "Somente Vinhedo" in contexto["context_block"]
    assert "Somente Cachoeira" not in contexto["context_block"]
