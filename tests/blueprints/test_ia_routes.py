# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração do blueprint IA (assistente + cofre de segredos).

Cenários
--------
- Acesso sem sessão → redirect/401.
- Acesso sem super_admin → 403.
- Painel do assistente e tela de segredos abrem para super_admin.
- Salvar segredo grava no cofre (mascarado) e rejeita chave fora do catálogo.
- /perguntar exige sessão, valida mensagem e despacha ao LLMService (mockado).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role
from app.services.secret_service import SecretService


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

def _criar_funcionario(role: Role, cpf: str = "52998224725") -> Funcionario:
    f = Funcionario(nome="Operador IA", cpf=cpf, ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


@pytest.fixture
def client_super(app, client, db):
    """Cliente autenticado como super_admin."""
    with app.app_context():
        role = Role(nome="super_admin", descricao="Total", is_super_admin=True, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        fid = _criar_funcionario(role).id
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid
    return client


@pytest.fixture
def client_comum(app, client, db):
    """Cliente autenticado sem super_admin."""
    with app.app_context():
        role = Role(nome="funcionario", descricao="Básico", is_super_admin=False, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        fid = _criar_funcionario(role, cpf="07699220030").id
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid
    return client


# ---------------------------------------------------------------------------
# Acesso
# ---------------------------------------------------------------------------

def test_index_sem_sessao_redireciona(client):
    resp = client.get("/admin/ia/")
    assert resp.status_code == 302
    assert "/portal/login" in resp.headers["Location"]


def test_index_sem_super_admin_403(client_comum):
    assert client_comum.get("/admin/ia/").status_code == 403


def test_index_super_admin_200(client_super):
    resp = client_super.get("/admin/ia/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "msg-rich" in html
    assert "sources-title" in html


def test_segredos_super_admin_200(client_super):
    resp = client_super.get("/admin/ia/segredos")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Não configurado" in html
    assert "OpenAI API Key" in html
    assert "Mercado Pago Access Token" in html


def test_logs_sem_sessao_redireciona(client):
    resp = client.get("/admin/ia/logs")
    assert resp.status_code == 302
    assert "/portal/login" in resp.headers["Location"]


def test_logs_sem_super_admin_403(client_comum):
    assert client_comum.get("/admin/ia/logs").status_code == 403


def test_logs_super_admin_200_vazio(client_super):
    resp = client_super.get("/admin/ia/logs")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Nenhuma chamada registrada" in html


def test_logs_lista_e_resolve_operador(client_super):
    from datetime import datetime, timezone

    from app.models.ia_usage_log import IAUsageLog

    with client_super.application.app_context():
        _db.session.add(IAUsageLog(
            operacao="tool_call",
            modulo="assistente",
            ator_id=None,
            modelo="gpt-4o-mini",
            prompt_tokens=80,
            completion_tokens=20,
            total_tokens=100,
            latencia_ms=900,
            sucesso=True,
            created_at=datetime.now(timezone.utc),
        ))
        _db.session.commit()

    resp = client_super.get("/admin/ia/logs")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "assistente" in html
    assert "100" in html
    assert "sucesso" in html


def test_logs_filtra_por_status_erro(client_super):
    from datetime import datetime, timezone

    from app.models.ia_usage_log import IAUsageLog

    with client_super.application.app_context():
        _db.session.add(IAUsageLog(
            operacao="tool_call", modulo="assistente", ator_id=None, modelo="gpt-4o-mini",
            prompt_tokens=0, completion_tokens=0, total_tokens=0, latencia_ms=100,
            sucesso=False, erro="quota excedida", created_at=datetime.now(timezone.utc),
        ))
        _db.session.add(IAUsageLog(
            operacao="tool_call", modulo="assistente", ator_id=None, modelo="gpt-4o-mini",
            prompt_tokens=10, completion_tokens=5, total_tokens=15, latencia_ms=500,
            sucesso=True, created_at=datetime.now(timezone.utc),
        ))
        _db.session.commit()

    resp = client_super.get("/admin/ia/logs?status=erro")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "1 chamada registrada" in html
    assert "quota excedida" in html  # embutido no botão "Ver erro" (payload do modal)


def test_dashboard_super_admin_exibe_widget_chat_ia(client_super):
    resp = client_super.get("/portal/dashboard")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="iaChatToggle"' in html
    assert 'id="iaChatPanel"' in html
    assert "ia-chat-rich" in html
    assert "ia-chat-sources" in html
    assert "/admin/ia/perguntar" in html


def test_dashboard_usuario_comum_nao_exibe_widget_chat_ia(client_comum):
    resp = client_comum.get("/portal/dashboard")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="iaChatToggle"' not in html
    assert 'id="iaChatPanel"' not in html


# ---------------------------------------------------------------------------
# Cofre de segredos
# ---------------------------------------------------------------------------

def test_salvar_segredo_grava_no_cofre(client_super, monkeypatch):
    monkeypatch.setenv("SISTUR_SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    resp = client_super.post(
        "/admin/ia/segredos/salvar",
        data={"key": SecretService.OPENAI_API_KEY, "value": "sk-teste-1234"},
    )
    assert resp.status_code == 302
    assert SecretService.exists(SecretService.OPENAI_API_KEY)
    assert SecretService.masked(SecretService.OPENAI_API_KEY).endswith("1234")


def test_salvar_segredo_chave_invalida_nao_grava(client_super, monkeypatch):
    monkeypatch.setenv("SISTUR_SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    resp = client_super.post(
        "/admin/ia/segredos/salvar",
        data={"key": "chave.fantasma", "value": "x"},
    )
    assert resp.status_code == 302
    assert not SecretService.exists("chave.fantasma")


# ---------------------------------------------------------------------------
# Assistente (/perguntar)
# ---------------------------------------------------------------------------

def test_perguntar_sem_sessao_401(client):
    resp = client.post("/admin/ia/perguntar", json={"mensagem": "oi"})
    assert resp.status_code == 401
    assert resp.get_json()["ok"] is False


def test_perguntar_mensagem_vazia_400(client_super):
    resp = client_super.post("/admin/ia/perguntar", json={"mensagem": "   "})
    assert resp.status_code == 400


def test_perguntar_despacha_ao_llm(client_super):
    fake = {"resposta": "Encontrei 2 reservas.", "tool_calls":
            [{"nome": "buscar_reservas", "argumentos": {"q": "joão"}, "resultado": {}}],
            "rounds": 2}
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas",
        return_value=fake,
    ) as mock_call:
        resp = client_super.post(
            "/admin/ia/perguntar",
            json={"mensagem": "reservas do joão", "historico": []},
        )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["resposta"] == "Encontrei 2 reservas."
    assert data["tool_calls"][0]["nome"] == "buscar_reservas"
    assert data["fontes"] == []
    # Confere que o modulo de log foi 'assistente'.
    assert mock_call.call_args.kwargs["modulo"] == "assistente"


def test_perguntar_limite_de_rodadas_retorna_ok_false_com_erro_explicito(client_super):
    fake = {
        "resposta": "",
        "tool_calls": [{"nome": "buscar_reservas", "argumentos": {}, "resultado": {}}],
        "rounds": 5,
        "erro": "A operação atingiu o limite de etapas (muitas ferramentas encadeadas em sequência).",
    }
    with patch("app.blueprints.ia.routes.LLMService.chamar_com_ferramentas", return_value=fake):
        resp = client_super.post(
            "/admin/ia/perguntar",
            json={"mensagem": "pergunta muito complexa", "historico": []},
        )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is False
    assert "limite de etapas" in data["erro"].lower()
    assert "resposta" not in data  # nunca mistura resposta vazia com ok:false


def test_perguntar_retorna_fontes_clicaveis_de_reservas(client_super):
    fake = {
        "resposta": "**Reserva encontrada**.",
        "tool_calls": [
            {
                "nome": "buscar_reservas",
                "argumentos": {"q": "maria"},
                "resultado": {
                    "status": "success",
                    "trace": {
                        "filters": {"q": "maria", "page": 1, "per_page": 10},
                        "limit": 10,
                        "returned_count": 1,
                        "total_count": 1,
                        "redactions": ["financial", "payments"],
                        "permission_blocks": [],
                    },
                    "data": {
                        "total": 1,
                        "reservas": [
                            {
                                "id": 123,
                                "customer_name": "Maria",
                                "status": "PENDING",
                                "check_in_date": "2026-07-01T00:00:00+00:00",
                            }
                        ],
                    },
                },
            }
        ],
        "rounds": 2,
    }
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas",
        return_value=fake,
    ):
        resp = client_super.post(
            "/admin/ia/perguntar",
            json={"mensagem": "reserva da maria", "historico": []},
        )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["fontes"] == [
        {
            "type": "reserva",
            "title": "Reserva #123",
            "subtitle": "Maria · PENDING · 2026-07-01",
            "url": "/reservas/123",
        }
    ]
    assert data["tool_trace"] == [
        {
            "nome": "buscar_reservas",
            "status": "success",
            "filters": {"q": "maria", "page": 1, "per_page": 10},
            "limit": 10,
            "returned_count": 1,
            "total_count": 1,
            "source_count": None,
            "redactions": ["financial", "payments"],
            "permission_blocks": [],
        }
    ]


def test_perguntar_retorna_fontes_clicaveis_de_rh(client_super):
    fake = {
        "resposta": "Saldo encontrado.",
        "tool_calls": [
            {
                "nome": "saldo_banco_horas",
                "argumentos": {"funcionario_id": 45},
                "resultado": {
                    "status": "success",
                    "trace": {
                        "filters": {"funcionario_id": 45},
                        "returned_count": 1,
                        "redactions": ["cpf", "email"],
                        "permission_blocks": [],
                    },
                    "data": {
                        "funcionario": {
                            "id": 45,
                            "nome": "Ana Operacao",
                            "cargo": "Recepcionista",
                            "area": "Recepcao",
                        },
                        "saldo_formatado": "1h 35min",
                    },
                },
            }
        ],
        "rounds": 2,
    }
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas",
        return_value=fake,
    ):
        resp = client_super.post(
            "/admin/ia/perguntar",
            json={"mensagem": "saldo da Ana", "historico": []},
        )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["fontes"] == [
        {
            "type": "banco_horas",
            "title": "Banco de horas: Ana Operacao",
            "subtitle": "1h 35min",
            "url": "/rh/funcionarios/45/banco-horas",
        }
    ]
    assert data["tool_trace"][0]["nome"] == "saldo_banco_horas"
    assert data["tool_trace"][0]["redactions"] == ["cpf", "email"]


def test_perguntar_ignora_historico_malformado(client_super):
    fake = {"resposta": "Ok.", "tool_calls": [], "rounds": 1}
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas",
        return_value=fake,
    ) as mock_call:
        resp = client_super.post(
            "/admin/ia/perguntar",
            json={"mensagem": "reservas", "historico": "nao-e-lista"},
        )

    assert resp.status_code == 200
    mensagens = mock_call.call_args.args[0]
    assert mensagens[-1] == {"role": "user", "content": "reservas"}


# ---------------------------------------------------------------------------
# Histórico de Conversas (/admin/ia/chats)
# ---------------------------------------------------------------------------

_HISTORICO_EXEMPLO = [
    {"role": "user", "content": "Quais reservas de hoje?"},
    {"role": "assistant", "content": "Aqui está a resposta."},
]


def test_listar_chats_sem_sessao_401(client):
    resp = client.get("/admin/ia/chats")
    assert resp.status_code == 401


def test_listar_chats_sem_super_admin_403(client_comum):
    assert client_comum.get("/admin/ia/chats").status_code == 403


def test_listar_chats_vazio(client_super):
    resp = client_super.get("/admin/ia/chats")
    assert resp.status_code == 200
    assert resp.get_json() == {"favoritos": [], "recentes": []}


def test_salvar_chat_cria_e_retorna_sessao(client_super):
    resp = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["chat"]["titulo"] == "Quais reservas de hoje?"
    assert data["chat"]["favorito"] is False
    assert data["chat"]["historico"] == _HISTORICO_EXEMPLO

    listagem = client_super.get("/admin/ia/chats").get_json()
    assert len(listagem["recentes"]) == 1
    assert listagem["recentes"][0]["id"] == data["chat"]["id"]


def test_salvar_chat_historico_vazio_400(client_super):
    resp = client_super.post("/admin/ia/chats", json={"historico": []})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_salvar_chat_atualiza_sessao_existente(client_super):
    primeira = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO}).get_json()
    chat_id = primeira["chat"]["id"]

    novo_historico = _HISTORICO_EXEMPLO + [
        {"role": "user", "content": "E amanhã?"},
        {"role": "assistant", "content": "Também tem 2."},
    ]
    resp = client_super.post("/admin/ia/chats", json={"id": chat_id, "historico": novo_historico})
    data = resp.get_json()
    assert data["ok"] is True
    assert data["chat"]["id"] == chat_id
    assert len(data["chat"]["historico"]) == 4


def test_salvar_chat_id_inexistente_400(client_super):
    resp = client_super.post("/admin/ia/chats", json={"id": 99999, "historico": _HISTORICO_EXEMPLO})
    assert resp.status_code == 400
    assert "não encontrada" in resp.get_json()["erro"]


def test_favoritar_chat_toggle(client_super):
    criado = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO}).get_json()
    chat_id = criado["chat"]["id"]

    ligado = client_super.post(f"/admin/ia/chats/{chat_id}/favorite")
    assert ligado.status_code == 200
    assert ligado.get_json()["chat"]["favorito"] is True

    desligado = client_super.post(f"/admin/ia/chats/{chat_id}/favorite")
    assert desligado.get_json()["chat"]["favorito"] is False


def test_favoritar_chat_inexistente_404(client_super):
    resp = client_super.post("/admin/ia/chats/99999/favorite")
    assert resp.status_code == 404


def test_favoritar_chat_limite_atingido_400(client_super):
    ids = []
    for i in range(6):
        criado = client_super.post(
            "/admin/ia/chats",
            json={"historico": [{"role": "user", "content": f"pergunta {i}"}, {"role": "assistant", "content": "ok"}]},
        ).get_json()
        ids.append(criado["chat"]["id"])

    for cid in ids[:5]:
        assert client_super.post(f"/admin/ia/chats/{cid}/favorite").status_code == 200

    resp = client_super.post(f"/admin/ia/chats/{ids[5]}/favorite")
    assert resp.status_code == 400
    assert "Limite de favoritos" in resp.get_json()["erro"]


def test_listar_chats_agrupa_favoritos_e_recentes(client_super):
    criado1 = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO}).get_json()
    criado2 = client_super.post(
        "/admin/ia/chats",
        json={"historico": [{"role": "user", "content": "outra pergunta"}, {"role": "assistant", "content": "ok"}]},
    ).get_json()
    client_super.post(f"/admin/ia/chats/{criado1['chat']['id']}/favorite")

    listagem = client_super.get("/admin/ia/chats").get_json()
    assert [c["id"] for c in listagem["favoritos"]] == [criado1["chat"]["id"]]
    assert [c["id"] for c in listagem["recentes"]] == [criado2["chat"]["id"]]


# ---------------------------------------------------------------------------
# Renomear conversa (/admin/ia/chats/<id>/titulo)
# ---------------------------------------------------------------------------

def test_renomear_chat_sem_sessao_401(client):
    resp = client.patch("/admin/ia/chats/1/titulo", json={"titulo": "X"})
    assert resp.status_code == 401


def test_renomear_chat_sem_super_admin_403(client_comum):
    resp = client_comum.patch("/admin/ia/chats/1/titulo", json={"titulo": "X"})
    assert resp.status_code == 403


def test_renomear_chat_altera_titulo(client_super):
    criado = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO}).get_json()
    chat_id = criado["chat"]["id"]

    resp = client_super.patch(f"/admin/ia/chats/{chat_id}/titulo", json={"titulo": "Nome escolhido"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["chat"]["titulo"] == "Nome escolhido"
    assert data["chat"]["historico"] == _HISTORICO_EXEMPLO

    listagem = client_super.get("/admin/ia/chats").get_json()
    assert listagem["recentes"][0]["titulo"] == "Nome escolhido"


def test_renomear_chat_titulo_vazio_400(client_super):
    criado = client_super.post("/admin/ia/chats", json={"historico": _HISTORICO_EXEMPLO}).get_json()
    chat_id = criado["chat"]["id"]

    resp = client_super.patch(f"/admin/ia/chats/{chat_id}/titulo", json={"titulo": "   "})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_renomear_chat_inexistente_404(client_super):
    resp = client_super.patch("/admin/ia/chats/99999/titulo", json={"titulo": "X"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# RBAC: ia.usar libera o assistente para funções não-super-admin
# ---------------------------------------------------------------------------

@pytest.fixture
def client_ia_usar(app, client, db):
    """Cliente autenticado SEM super_admin, mas COM a permissão ia.usar."""
    from app.models.role import RolePermission

    with app.app_context():
        role = Role(nome="supervisor_com_ia", descricao="Usa IA", is_super_admin=False, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        _db.session.add(RolePermission(role_id=role.id, modulo="ia", acao="usar"))
        _db.session.flush()
        fid = _criar_funcionario(role, cpf="39053344705").id
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid
    return client


def test_chat_liberado_para_quem_tem_ia_usar(client_ia_usar):
    resp = client_ia_usar.get("/admin/ia/")
    assert resp.status_code == 200


def test_perguntar_liberado_para_quem_tem_ia_usar(client_ia_usar):
    fake = {"resposta": "Ok.", "tool_calls": [], "rounds": 1}
    with patch("app.blueprints.ia.routes.LLMService.chamar_com_ferramentas", return_value=fake):
        resp = client_ia_usar.post("/admin/ia/perguntar", json={"mensagem": "oi", "historico": []})
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True


def test_chats_liberados_para_quem_tem_ia_usar(client_ia_usar):
    assert client_ia_usar.get("/admin/ia/chats").status_code == 200


def test_config_continua_exclusiva_de_super_admin(client_ia_usar):
    """ia.usar dá acesso ao chat, mas NÃO à administração da IA."""
    assert client_ia_usar.get("/admin/ia/config").status_code == 403
    assert client_ia_usar.get("/admin/ia/logs").status_code == 403
    assert client_ia_usar.get("/admin/ia/segredos").status_code == 403


def test_widget_aparece_para_quem_tem_ia_usar(client_ia_usar):
    resp = client_ia_usar.get("/portal/dashboard")
    assert resp.status_code == 200
    assert 'id="iaChatToggle"' in resp.get_data(as_text=True)


def test_chat_bloqueado_para_quem_nao_tem_ia_usar(client_comum):
    assert client_comum.get("/admin/ia/").status_code == 403


def test_perguntar_retorna_429_quando_limite_diario_estourado(client_super):
    from app.services.ia_config_service import LimiteDiarioExcedidoError

    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas",
        side_effect=LimiteDiarioExcedidoError("Cota diária de IA esgotada (5000 de 5000 tokens)."),
    ):
        resp = client_super.post("/admin/ia/perguntar", json={"mensagem": "oi", "historico": []})

    assert resp.status_code == 429
    data = resp.get_json()
    assert data["ok"] is False
    assert "Cota diária" in data["erro"]


# ---------------------------------------------------------------------------
# Página de configuração da IA
# ---------------------------------------------------------------------------

def test_config_super_admin_200(client_super):
    resp = client_super.get("/admin/ia/config")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Multiplicador por modelo" in html
    assert "Modelos e cota por função" in html


def test_config_salvar_multiplicador_grava(client_super):
    from app.services.ia_config_service import IAConfigService

    resp = client_super.post(
        "/admin/ia/config/multiplicador",
        data={"modelo": "gpt-4o-mini", "multiplicador": "1.00", "ativo": "1"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with client_super.application.app_context():
        assert [m.modelo for m in IAConfigService.listar_multiplicadores()] == ["gpt-4o-mini"]


def test_config_salvar_multiplicador_invalido_mostra_erro(client_super):
    resp = client_super.post(
        "/admin/ia/config/multiplicador",
        data={"modelo": "x", "multiplicador": "abc"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "número" in resp.get_data(as_text=True)


def test_config_salvar_funcao_grava_modelos_e_cota(client_super):
    from app.services.ia_config_service import IAConfigService

    with client_super.application.app_context():
        role = Role(nome="funcao_alvo", is_super_admin=False, ativo=True)
        _db.session.add(role)
        _db.session.commit()
        role_id = role.id

    resp = client_super.post(
        "/admin/ia/config/funcao",
        data={"role_id": role_id, "modelos": ["gpt-4o", "gpt-4o-mini"], "limite_diario": "5000"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with client_super.application.app_context():
        configs = {c.role_id: c for c in IAConfigService.listar_config_roles()}
        assert configs[role_id].modelos_permitidos == ["gpt-4o", "gpt-4o-mini"]
        assert configs[role_id].limite_diario_tokens == 5000


def test_config_remover_multiplicador(client_super):
    from app.services.ia_config_service import IAConfigService

    client_super.post(
        "/admin/ia/config/multiplicador",
        data={"modelo": "gpt-4o", "multiplicador": "10", "ativo": "1"},
    )
    resp = client_super.post(
        "/admin/ia/config/multiplicador/remover", data={"modelo": "gpt-4o"}, follow_redirects=True
    )
    assert resp.status_code == 200

    with client_super.application.app_context():
        assert IAConfigService.listar_multiplicadores() == []


# ---------------------------------------------------------------------------
# Seletor de modelos da OpenAI (/admin/ia/config/modelos)
# ---------------------------------------------------------------------------

def test_modelos_disponiveis_sem_sessao_401(client):
    assert client.get("/admin/ia/config/modelos").status_code == 401


def test_modelos_disponiveis_sem_super_admin_403(client_comum):
    assert client_comum.get("/admin/ia/config/modelos").status_code == 403


def test_modelos_disponiveis_marca_quais_ja_tem_multiplicador(client_super):
    from app.services.ia_config_service import IAConfigService

    with client_super.application.app_context():
        IAConfigService.definir_multiplicador(
            modelo="gpt-4o-mini", multiplicador="1.00", ator_id=None
        )

    with patch(
        "app.blueprints.ia.routes.LLMService.listar_modelos_disponiveis",
        return_value=["gpt-4o", "gpt-4o-mini"],
    ):
        resp = client_super.get("/admin/ia/config/modelos")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["modelos"] == [
        {"id": "gpt-4o", "configurado": False},
        {"id": "gpt-4o-mini", "configurado": True},
    ]


def test_modelos_disponiveis_ia_indisponivel_retorna_503(client_super):
    from app.services.llm_service import LLMIndisponivelError

    with patch(
        "app.blueprints.ia.routes.LLMService.listar_modelos_disponiveis",
        side_effect=LLMIndisponivelError("SISTUR_OPENAI_API_KEY não configurada."),
    ):
        resp = client_super.get("/admin/ia/config/modelos")

    assert resp.status_code == 503
    assert resp.get_json()["ok"] is False


def test_config_exibe_botao_de_buscar_modelos(client_super):
    html = client_super.get("/admin/ia/config").get_data(as_text=True)
    assert "Buscar modelos da OpenAI" in html
    assert "btnBuscarModelos" in html


# ---------------------------------------------------------------------------
# Seletor de modelo no chat — validação server-side
# ---------------------------------------------------------------------------

def _liberar_modelos(app, role_nome: str, modelos: list[str]):
    """Concede ia.usar e libera modelos a uma função; devolve o funcionario_id."""
    from app.models.role import RolePermission
    from app.services.ia_config_service import IAConfigService

    with app.app_context():
        role = Role(nome=role_nome, is_super_admin=False, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        _db.session.add(RolePermission(role_id=role.id, modulo="ia", acao="usar"))
        _db.session.flush()
        fid = _criar_funcionario(role, cpf="39053344705").id
        IAConfigService.definir_config_role(
            role_id=role.id, modelos_permitidos=modelos, ator_id=None
        )
    return fid


def test_perguntar_usa_o_modelo_escolhido_quando_permitido(app, client, db):
    fid = _liberar_modelos(app, "func_modelos_ok", ["gpt-4o-mini", "gpt-4o"])
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid

    fake = {"resposta": "Ok.", "tool_calls": [], "rounds": 1}
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas", return_value=fake
    ) as mock_call:
        resp = client.post(
            "/admin/ia/perguntar",
            json={"mensagem": "oi", "historico": [], "modelo": "gpt-4o"},
        )

    assert resp.status_code == 200
    assert mock_call.call_args.kwargs["modelo"] == "gpt-4o"


def test_perguntar_rejeita_modelo_fora_da_lista_da_funcao(app, client, db):
    """Payload forjado pedindo modelo caro não pode passar."""
    fid = _liberar_modelos(app, "func_modelos_restritos", ["gpt-4o-mini"])
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid

    with patch("app.blueprints.ia.routes.LLMService.chamar_com_ferramentas") as mock_call:
        resp = client.post(
            "/admin/ia/perguntar",
            json={"mensagem": "oi", "historico": [], "modelo": "gpt-5-pro"},
        )

    assert resp.status_code == 403
    assert "não está liberado" in resp.get_json()["erro"]
    # E, crucialmente, a chamada à IA nunca aconteceu.
    mock_call.assert_not_called()


def test_perguntar_sem_modelo_deixa_resolucao_padrao(app, client, db):
    fid = _liberar_modelos(app, "func_sem_escolha", ["gpt-4o-mini"])
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid

    fake = {"resposta": "Ok.", "tool_calls": [], "rounds": 1}
    with patch(
        "app.blueprints.ia.routes.LLMService.chamar_com_ferramentas", return_value=fake
    ) as mock_call:
        resp = client.post("/admin/ia/perguntar", json={"mensagem": "oi", "historico": []})

    assert resp.status_code == 200
    assert mock_call.call_args.kwargs["modelo"] is None


def test_chat_exibe_seletor_quando_ha_modelos_liberados(app, client, db):
    fid = _liberar_modelos(app, "func_com_seletor", ["gpt-4o-mini", "gpt-4o"])
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid

    html = client.get("/admin/ia/").get_data(as_text=True)
    assert 'id="modeloChat"' in html
    assert "gpt-4o-mini" in html


def test_chat_sem_modelos_liberados_nao_exibe_seletor(client_super):
    html = client_super.get("/admin/ia/").get_data(as_text=True)
    assert 'id="modeloChat"' not in html
