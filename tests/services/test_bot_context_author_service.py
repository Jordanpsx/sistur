# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes do BotContextAuthorService (1.4) — autoria assistida de contextos.

Cobrem: normalização do JSON devolvido pela IA, análise contra o catálogo
(redundância, nova versão, referência inexistente), publicação (criar vs.
nova_versao) e o AuditLog marcando origem=ia_assistida.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.core.models import AuditAction, AuditLog
from app.models.bot_context_topic import BotContextTopic
from app.models.reservas import ReservaSource
from app.services.bot_context_author_service import BotContextAuthorService
from app.services.configuracao_service import ConfiguracaoService
from app.services.llm_service import LLMDesabilitadoError, LLMService


def _source(db) -> ReservaSource:
    source = db.session.query(ReservaSource).first()
    if source is None:
        source = ReservaSource(name="Local Teste", display_name="Local Teste", is_active=True)
        db.session.add(source)
        db.session.flush()
    return source


def _topic(db, slug: str, **overrides) -> BotContextTopic:
    source = _source(db)
    values = {
        "source_id": source.id,
        "slug": slug,
        "title": slug.replace("-", " ").title(),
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


def _chat_resp(content):
    msg = SimpleNamespace(content=content, tool_calls=None)
    msg.model_dump = lambda exclude_none=False: {"role": "assistant", "content": content}
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


class _FakeClient:
    def __init__(self, content):
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kw: _chat_resp(content))
        )


_RASCUNHO_IA = {
    "slug": "Visitas ao Vinhedo",
    "title": "Visitas ao vinhedo",
    "selector_summary": "Horários e idade mínima das visitas guiadas ao vinhedo.",
    "content": "VISITAS AO VINHEDO:\n- Segunda a sexta, das 10h às 17h.\n- Degustação a partir de 18 anos.",
    "topics": ["vinhedo", "visita guiada", "degustação"],
    "negative_topics": ["camping"],
    "sample_questions": ["Que horas é a visita?", "Menor pode degustar?"],
    "applies_to": [],
    "dependencies": [],
    "conflicts": [],
    "priority": "operational",
}


class TestGerarRascunho:

    def test_texto_vazio_levanta_erro(self, app, db):
        with app.app_context():
            sid = _source(db).id
            with pytest.raises(ValueError):
                BotContextAuthorService.gerar_rascunho("", source_id=sid, ator_id=1)

    def test_happy_path_normaliza_slug_e_listas(self, app, db):
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient(json.dumps(_RASCUNHO_IA, ensure_ascii=False))
            with patch.object(LLMService, "_cliente", return_value=fake):
                rascunho = BotContextAuthorService.gerar_rascunho(
                    "visitas ao vinhedo seg a sex 10h-17h, 18+", source_id=sid, ator_id=1
                )

        # slug transliterado e kebab-case (sem "_" no lugar de acento)
        assert rascunho["slug"] == "visitas-ao-vinhedo"
        assert rascunho["priority"] == "operational"
        assert rascunho["topics"] == ["vinhedo", "visita guiada", "degustação"]
        assert rascunho["applies_to"] == []

    def test_slug_com_acento_e_transliterado(self, app, db):
        bruto = dict(_RASCUNHO_IA, slug="Preços do Day Use")
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient(json.dumps(bruto, ensure_ascii=False))
            with patch.object(LLMService, "_cliente", return_value=fake):
                rascunho = BotContextAuthorService.gerar_rascunho("preços", source_id=sid, ator_id=1)
        assert rascunho["slug"] == "precos-do-day-use"

    def test_virgula_em_item_de_lista_vira_ponto_e_virgula(self, app, db):
        # Vírgula dentro do item quebraria a serialização do catálogo (que junta por vírgula).
        bruto = dict(_RASCUNHO_IA, sample_questions=["Posso levar cachorro, gato ou pássaro?"])
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient(json.dumps(bruto, ensure_ascii=False))
            with patch.object(LLMService, "_cliente", return_value=fake):
                rascunho = BotContextAuthorService.gerar_rascunho("pets", source_id=sid, ator_id=1)
        assert rascunho["sample_questions"] == ["Posso levar cachorro; gato ou pássaro?"]

    def test_resposta_em_cerca_markdown_e_aceita(self, app, db):
        conteudo = "```json\n" + json.dumps(_RASCUNHO_IA, ensure_ascii=False) + "\n```"
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient(conteudo)
            with patch.object(LLMService, "_cliente", return_value=fake):
                rascunho = BotContextAuthorService.gerar_rascunho("x", source_id=sid, ator_id=1)
        assert rascunho["slug"] == "visitas-ao-vinhedo"

    def test_resposta_nao_json_levanta_erro(self, app, db):
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient("desculpe, não entendi o pedido")
            with patch.object(LLMService, "_cliente", return_value=fake):
                with pytest.raises(ValueError, match="JSON válido"):
                    BotContextAuthorService.gerar_rascunho("x", source_id=sid, ator_id=1)

    def test_prioridade_invalida_cai_no_padrao(self, app, db):
        bruto = dict(_RASCUNHO_IA, priority="urgentissimo")
        with app.app_context():
            sid = _source(db).id
            fake = _FakeClient(json.dumps(bruto, ensure_ascii=False))
            with patch.object(LLMService, "_cliente", return_value=fake):
                rascunho = BotContextAuthorService.gerar_rascunho("x", source_id=sid, ator_id=1)
        assert rascunho["priority"] == "informational"

    def test_kill_switch_propaga_erro(self, app, db):
        with app.app_context():
            sid = _source(db).id
            with patch.object(ConfiguracaoService, "get", return_value=False):
                with pytest.raises(LLMDesabilitadoError):
                    BotContextAuthorService.gerar_rascunho("x", source_id=sid, ator_id=1)


class TestAnalisarRascunho:

    def test_slug_existente_avisa_nova_versao(self, app, db):
        with app.app_context():
            sid = _source(db).id
            _topic(db, "day-use")
            rascunho = {"slug": "day-use", "topics": [], "dependencies": [], "conflicts": []}
            avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=sid)
        tipos = [a["tipo"] for a in avisos]
        assert "versao" in tipos

    def test_topicos_sobrepostos_avisam_redundancia(self, app, db):
        with app.app_context():
            sid = _source(db).id
            _topic(db, "precos", topics_json=json.dumps(["preços", "tarifas", "ingressos"]))
            rascunho = {
                "slug": "valores",
                "topics": ["Preços", "Tarifas"],
                "dependencies": [], "conflicts": [],
            }
            avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=sid)
        redundancias = [a for a in avisos if a["tipo"] == "redundancia"]
        assert len(redundancias) == 1
        assert "precos" in redundancias[0]["mensagem"]

    def test_um_topico_em_comum_nao_avisa(self, app, db):
        with app.app_context():
            sid = _source(db).id
            _topic(db, "precos", topics_json=json.dumps(["preços", "tarifas"]))
            rascunho = {"slug": "outro", "topics": ["preços"], "dependencies": [], "conflicts": []}
            avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=sid)
        assert [a for a in avisos if a["tipo"] == "redundancia"] == []

    def test_dependencia_inexistente_avisa(self, app, db):
        with app.app_context():
            sid = _source(db).id
            rascunho = {
                "slug": "novo", "topics": [],
                "dependencies": ["nao-existe"], "conflicts": [],
            }
            avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=sid)
        referencias = [a for a in avisos if a["tipo"] == "referencia"]
        assert len(referencias) == 1
        assert "nao-existe" in referencias[0]["mensagem"]

    def test_catalogo_vazio_sem_avisos(self, app, db):
        with app.app_context():
            sid = _source(db).id
            rascunho = {"slug": "novo", "topics": ["x"], "dependencies": [], "conflicts": []}
            avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=sid)
        assert avisos == []


class TestPublicar:

    def test_slug_novo_cria_versao_1(self, app, db):
        with app.app_context():
            sid = _source(db).id
            topico = BotContextAuthorService.publicar(_RASCUNHO_IA, source_id=sid, ator_id=5)
            assert topico.slug == "visitas-ao-vinhedo"
            assert topico.version == 1
            assert topico.is_active is True
            assert topico.priority == "operational"
            # listas serializadas como JSON array
            assert json.loads(topico.topics_json) == ["vinhedo", "visita guiada", "degustação"]

    def test_slug_existente_cria_nova_versao_e_desativa_anterior(self, app, db):
        with app.app_context():
            sid = _source(db).id
            antigo = _topic(db, "visitas-ao-vinhedo")
            antigo_id = antigo.id

            nova = BotContextAuthorService.publicar(_RASCUNHO_IA, source_id=sid, ator_id=5)
            assert nova.version == 2
            assert nova.is_active is True
            assert db.session.get(BotContextTopic, antigo_id).is_active is False

    def test_audit_log_marca_origem_ia_assistida(self, app, db):
        with app.app_context():
            sid = _source(db).id
            topico = BotContextAuthorService.publicar(_RASCUNHO_IA, source_id=sid, ator_id=5)
            log = (
                db.session.query(AuditLog)
                .filter_by(action=AuditAction.create, module="bot_intelligence", entity_id=topico.id)
                .one()
            )
            assert log.new_state["origem"] == "ia_assistida"
            assert log.new_state["slug"] == "visitas-ao-vinhedo"
            assert log.user_id == 5

    def test_nova_versao_audita_como_update(self, app, db):
        with app.app_context():
            sid = _source(db).id
            _topic(db, "visitas-ao-vinhedo")
            topico = BotContextAuthorService.publicar(_RASCUNHO_IA, source_id=sid, ator_id=5)
            count = (
                db.session.query(AuditLog)
                .filter_by(action=AuditAction.update, module="bot_intelligence", entity_id=topico.id)
                .count()
            )
            assert count == 1

    def test_campo_obrigatorio_vazio_levanta_erro(self, app, db):
        with app.app_context():
            sid = _source(db).id
            with pytest.raises(ValueError, match="content"):
                BotContextAuthorService.publicar(
                    dict(_RASCUNHO_IA, content=""), source_id=sid, ator_id=5
                )

    def test_aceita_rascunho_com_listas_como_string(self, app, db):
        # A rota manda o formulário revisado pelo humano: listas viram string.
        rascunho = dict(_RASCUNHO_IA, topics="vinhedo, visita guiada", applies_to="")
        with app.app_context():
            sid = _source(db).id
            topico = BotContextAuthorService.publicar(rascunho, source_id=sid, ator_id=5)
            assert json.loads(topico.topics_json) == ["vinhedo", "visita guiada"]
            assert topico.applies_to_json is None
