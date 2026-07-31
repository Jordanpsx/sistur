# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes das rotas do assistente de autoria de contexto (1.4).

Cobrem: gate de super admin, geração via JSON (happy path + IA desligada),
validação de entrada e publicação com redirect + persistência.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

from app.extensions import db as _db
from app.models.bot_context_topic import BotContextTopic
from app.models.funcionario import Funcionario
from app.models.reservas import ReservaSource
from app.models.role import Role
from app.services.configuracao_service import ConfiguracaoService
from app.services.llm_service import LLMService


_RASCUNHO_IA = {
    "slug": "visitas-ao-vinhedo",
    "title": "Visitas ao vinhedo",
    "selector_summary": "Horários e idade mínima das visitas guiadas ao vinhedo.",
    "content": "VISITAS AO VINHEDO:\n- Segunda a sexta, das 10h às 17h.",
    "topics": ["vinhedo", "visita guiada"],
    "negative_topics": [],
    "sample_questions": ["Que horas é a visita?"],
    "applies_to": [],
    "dependencies": [],
    "conflicts": [],
    "priority": "operational",
}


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


def _source() -> ReservaSource:
    source = _db.session.query(ReservaSource).first()
    if source is None:
        source = ReservaSource(name="Local Teste", display_name="Local Teste", is_active=True)
        _db.session.add(source)
        _db.session.flush()
    return source


def _ator(cpf: str, *, super_admin: bool) -> Funcionario:
    role = Role(nome=f"role_{cpf}", is_super_admin=super_admin, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    f = Funcionario(nome="Ator", cpf=cpf, role_id=role.id, ativo=True)
    _db.session.add(f)
    _db.session.commit()
    return f


def _login(client, funcionario_id: int) -> None:
    with client.session_transaction() as sess:
        sess["funcionario_id"] = funcionario_id


class TestAcesso:

    def test_gerar_sem_sessao_redireciona(self, app, db, client):
        resp = client.post("/admin/configuracoes/bot/assistente/gerar", json={})
        assert resp.status_code == 302

    def test_gerar_sem_super_admin_403(self, app, db, client):
        with app.app_context():
            fid = _ator("52998224725", super_admin=False).id
        _login(client, fid)
        resp = client.post("/admin/configuracoes/bot/assistente/gerar", json={})
        assert resp.status_code == 403

    def test_publicar_sem_super_admin_403(self, app, db, client):
        with app.app_context():
            fid = _ator("52998224725", super_admin=False).id
        _login(client, fid)
        resp = client.post("/admin/configuracoes/bot/assistente/publicar", data={})
        assert resp.status_code == 403


class TestGerar:

    def test_source_id_ausente_400(self, app, db, client):
        with app.app_context():
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        resp = client.post("/admin/configuracoes/bot/assistente/gerar", json={"texto": "oi"})
        assert resp.status_code == 400
        assert resp.get_json()["ok"] is False

    def test_texto_vazio_400(self, app, db, client):
        with app.app_context():
            sid = _source().id
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        resp = client.post(
            "/admin/configuracoes/bot/assistente/gerar",
            json={"source_id": sid, "texto": ""},
        )
        assert resp.status_code == 400

    def test_happy_path_devolve_rascunho_e_avisos(self, app, db, client):
        with app.app_context():
            sid = _source().id
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        fake = _FakeClient(json.dumps(_RASCUNHO_IA, ensure_ascii=False))
        with patch.object(LLMService, "_cliente", return_value=fake):
            resp = client.post(
                "/admin/configuracoes/bot/assistente/gerar",
                json={"source_id": sid, "texto": "visitas ao vinhedo de seg a sex"},
            )
        assert resp.status_code == 200
        dados = resp.get_json()
        assert dados["ok"] is True
        assert dados["rascunho"]["slug"] == "visitas-ao-vinhedo"
        assert dados["avisos"] == []
        # nada é persistido na geração — só ao publicar
        with app.app_context():
            assert _db.session.query(BotContextTopic).count() == 0

    def test_ia_desligada_devolve_503(self, app, db, client):
        with app.app_context():
            sid = _source().id
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        with patch.object(ConfiguracaoService, "get", return_value=False):
            resp = client.post(
                "/admin/configuracoes/bot/assistente/gerar",
                json={"source_id": sid, "texto": "qualquer coisa"},
            )
        assert resp.status_code == 503
        assert "kill switch" in resp.get_json()["erro"]


class TestPublicar:

    def test_publica_e_redireciona_para_catalogo(self, app, db, client):
        with app.app_context():
            sid = _source().id
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        form = {
            "source_id": str(sid),
            "slug": "visitas-ao-vinhedo",
            "title": "Visitas ao vinhedo",
            "selector_summary": "Horários das visitas.",
            "content": "VISITAS:\n- Seg a sex.",
            "priority": "operational",
            "topics": "vinhedo, visita guiada",
            "negative_topics": "",
            "sample_questions": "Que horas é a visita?",
            "applies_to": "",
            "dependencies": "",
            "conflicts": "",
        }
        resp = client.post("/admin/configuracoes/bot/assistente/publicar", data=form)
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("#catalogo")

        with app.app_context():
            topico = _db.session.query(BotContextTopic).one()
            assert topico.slug == "visitas-ao-vinhedo"
            assert topico.version == 1
            assert json.loads(topico.topics_json) == ["vinhedo", "visita guiada"]

    def test_source_id_invalido_flasheia_erro(self, app, db, client):
        with app.app_context():
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        resp = client.post(
            "/admin/configuracoes/bot/assistente/publicar",
            data={"source_id": "abc", "slug": "x"},
        )
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.query(BotContextTopic).count() == 0

    def test_campo_obrigatorio_vazio_nao_publica(self, app, db, client):
        with app.app_context():
            sid = _source().id
            fid = _ator("52998224725", super_admin=True).id
        _login(client, fid)
        resp = client.post(
            "/admin/configuracoes/bot/assistente/publicar",
            data={
                "source_id": str(sid), "slug": "novo", "title": "Novo",
                "selector_summary": "Resumo", "content": "",
            },
        )
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.query(BotContextTopic).count() == 0
