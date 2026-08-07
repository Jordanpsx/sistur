# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do IAChatSessionService — histórico persistente do Assistente de IA.

Cobre as duas regras de retenção como invariantes de negócio, não só como
happy path:
    Regra A — no máximo 10 conversas recentes (não-favoritas); a mais antiga
        é descartada automaticamente ao criar a 11ª.
    Regra B — no máximo 5 favoritas; a 6ª tentativa de favoritar levanta
        ValueError("Limite de favoritos atingido.").
"""

from __future__ import annotations

import pytest

from app.core.audit import AuditAction, AuditLog
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_chat_session import IAChatSession
from app.models.role import Role
from app.services.ia_chat_session_service import IAChatSessionService


def _funcionario(cpf: str = "52998224725") -> Funcionario:
    role = Role(nome="op_" + cpf, ativo=True)
    db.session.add(role)
    db.session.flush()
    f = Funcionario(nome="Operador Chat", cpf=cpf, role_id=role.id, ativo=True)
    db.session.add(f)
    db.session.flush()
    return f


def _historico(pergunta: str = "Quais reservas de hoje?") -> list[dict]:
    return [
        {"role": "user", "content": pergunta},
        {"role": "assistant", "content": "Aqui está a resposta."},
    ]


# ---------------------------------------------------------------------------
# Criar / atualizar
# ---------------------------------------------------------------------------

def test_criar_sessao_deriva_titulo_da_primeira_mensagem(db):
    f = _funcionario()

    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Quais reservas pendentes temos hoje na Cachoeira?"),
        ator_id=f.id,
    )

    assert sessao.id is not None
    assert sessao.funcionario_id == f.id
    assert sessao.favorito is False
    assert sessao.titulo.startswith("Quais reservas pendentes")
    assert sessao.historico[0]["role"] == "user"


def test_criar_sessao_grava_audit_log(db):
    f = _funcionario()

    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico(), ator_id=f.id,
    )

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.create, module="ia_chat_sessions", entity_id=sessao.id,
    ).count()
    assert count == 1


def test_criar_sessao_historico_vazio_levanta_valueerror(db):
    f = _funcionario()
    with pytest.raises(ValueError):
        IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=[], ator_id=f.id)


def test_criar_sessao_historico_tipo_invalido_levanta_valueerror(db):
    f = _funcionario()
    with pytest.raises(ValueError):
        IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico="não é lista", ator_id=f.id)


def test_atualizar_sessao_existente_sobrescreve_historico(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Primeira pergunta"), ator_id=f.id,
    )

    novo_historico = _historico("Primeira pergunta") + [
        {"role": "user", "content": "Segunda pergunta"},
        {"role": "assistant", "content": "Segunda resposta"},
    ]
    atualizada = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=novo_historico, session_id=sessao.id, ator_id=f.id,
    )

    assert atualizada.id == sessao.id
    assert len(atualizada.historico) == 4

    log = db.session.query(AuditLog).filter_by(
        action=AuditAction.update, module="ia_chat_sessions", entity_id=sessao.id,
    ).count()
    assert log == 1


def test_atualizar_sessao_de_outro_operador_nao_encontrado(db):
    dono = _funcionario("11144477735")
    outro = _funcionario("07699220030")
    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=dono.id, historico=_historico(), ator_id=dono.id,
    )

    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.criar_ou_atualizar(
            funcionario_id=outro.id, historico=_historico(), session_id=sessao.id, ator_id=outro.id,
        )


def test_atualizar_sessao_id_inexistente_nao_encontrado(db):
    f = _funcionario()
    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.criar_ou_atualizar(
            funcionario_id=f.id, historico=_historico(), session_id=99999, ator_id=f.id,
        )


# ---------------------------------------------------------------------------
# Regra A — máximo 10 recentes
# ---------------------------------------------------------------------------

def test_regra_a_descarta_a_mais_antiga_ao_ultrapassar_dez_recentes(db):
    f = _funcionario()
    ids_criados = []
    for i in range(11):
        sessao = IAChatSessionService.criar_ou_atualizar(
            funcionario_id=f.id, historico=_historico(f"Pergunta {i}"), ator_id=f.id,
        )
        ids_criados.append(sessao.id)

    total = db.session.query(IAChatSession).filter_by(funcionario_id=f.id, favorito=False).count()
    assert total == IAChatSessionService.MAX_RECENTES

    # A primeira criada (mais antiga) foi descartada; as demais 10 continuam.
    assert db.session.get(IAChatSession, ids_criados[0]) is None
    for sid in ids_criados[1:]:
        assert db.session.get(IAChatSession, sid) is not None

    log_delete = db.session.query(AuditLog).filter_by(
        action=AuditAction.delete, module="ia_chat_sessions", entity_id=ids_criados[0],
    ).count()
    assert log_delete == 1


def test_regra_a_favoritas_nao_contam_para_o_limite_de_recentes(db):
    f = _funcionario()
    primeira = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Fixada"), ator_id=f.id,
    )
    IAChatSessionService.favoritar(session_id=primeira.id, funcionario_id=f.id, ator_id=f.id)

    for i in range(10):
        IAChatSessionService.criar_ou_atualizar(
            funcionario_id=f.id, historico=_historico(f"Pergunta {i}"), ator_id=f.id,
        )

    # A favoritada sobrevive mesmo com 10 novas recentes criadas depois dela.
    assert db.session.get(IAChatSession, primeira.id) is not None
    assert db.session.query(IAChatSession).filter_by(funcionario_id=f.id, favorito=False).count() == 10


# ---------------------------------------------------------------------------
# Regra B — máximo 5 favoritos
# ---------------------------------------------------------------------------

def test_favoritar_grava_audit_log(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=_historico(), ator_id=f.id)

    IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=f.id, ator_id=f.id)

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.update, module="ia_chat_sessions", entity_id=sessao.id,
    ).count()
    assert count == 1


def test_favoritar_alterna_e_desfavoritar_nunca_e_bloqueado(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=_historico(), ator_id=f.id)

    ligado = IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=f.id, ator_id=f.id)
    assert ligado.favorito is True

    desligado = IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=f.id, ator_id=f.id)
    assert desligado.favorito is False


def test_regra_b_sexto_favorito_levanta_limite_atingido(db):
    f = _funcionario()
    sessoes = [
        IAChatSessionService.criar_ou_atualizar(
            funcionario_id=f.id, historico=_historico(f"Pergunta {i}"), ator_id=f.id,
        )
        for i in range(6)
    ]
    for sessao in sessoes[:5]:
        IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=f.id, ator_id=f.id)

    with pytest.raises(ValueError, match="Limite de favoritos atingido"):
        IAChatSessionService.favoritar(session_id=sessoes[5].id, funcionario_id=f.id, ator_id=f.id)

    # Desfavoritar uma das 5 abre espaço para a 6ª.
    IAChatSessionService.favoritar(session_id=sessoes[0].id, funcionario_id=f.id, ator_id=f.id)
    liberada = IAChatSessionService.favoritar(session_id=sessoes[5].id, funcionario_id=f.id, ator_id=f.id)
    assert liberada.favorito is True


def test_favoritar_sessao_de_outro_operador_nao_encontrado(db):
    dono = _funcionario("11144477735")
    outro = _funcionario("07699220030")
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=dono.id, historico=_historico(), ator_id=dono.id)

    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=outro.id, ator_id=outro.id)


def test_favoritar_id_inexistente_nao_encontrado(db):
    f = _funcionario()
    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.favoritar(session_id=99999, funcionario_id=f.id, ator_id=f.id)


# ---------------------------------------------------------------------------
# Renomear
# ---------------------------------------------------------------------------

def test_renomear_altera_titulo_sem_tocar_no_historico(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Original"), ator_id=f.id,
    )
    historico_original = list(sessao.historico)

    renomeada = IAChatSessionService.renomear(
        session_id=sessao.id, funcionario_id=f.id, titulo="Nome escolhido pelo operador", ator_id=f.id,
    )

    assert renomeada.id == sessao.id
    assert renomeada.titulo == "Nome escolhido pelo operador"
    assert renomeada.historico == historico_original


def test_renomear_grava_audit_log(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=_historico(), ator_id=f.id)

    IAChatSessionService.renomear(session_id=sessao.id, funcionario_id=f.id, titulo="Novo nome", ator_id=f.id)

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.update, module="ia_chat_sessions", entity_id=sessao.id,
    ).count()
    assert count == 1


def test_renomear_titulo_vazio_levanta_valueerror(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=_historico(), ator_id=f.id)

    with pytest.raises(ValueError, match="vazio"):
        IAChatSessionService.renomear(session_id=sessao.id, funcionario_id=f.id, titulo="   ", ator_id=f.id)


def test_renomear_sessao_de_outro_operador_nao_encontrado(db):
    dono = _funcionario("11144477735")
    outro = _funcionario("07699220030")
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=dono.id, historico=_historico(), ator_id=dono.id)

    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.renomear(session_id=sessao.id, funcionario_id=outro.id, titulo="Roubado", ator_id=outro.id)


def test_renomear_id_inexistente_nao_encontrado(db):
    f = _funcionario()
    with pytest.raises(ValueError, match="não encontrada"):
        IAChatSessionService.renomear(session_id=99999, funcionario_id=f.id, titulo="X", ator_id=f.id)


def test_renomear_favorita_funciona_igual(db):
    f = _funcionario()
    sessao = IAChatSessionService.criar_ou_atualizar(funcionario_id=f.id, historico=_historico(), ator_id=f.id)
    IAChatSessionService.favoritar(session_id=sessao.id, funcionario_id=f.id, ator_id=f.id)

    renomeada = IAChatSessionService.renomear(
        session_id=sessao.id, funcionario_id=f.id, titulo="Favorita renomeada", ator_id=f.id,
    )

    assert renomeada.favorito is True
    assert renomeada.titulo == "Favorita renomeada"


# ---------------------------------------------------------------------------
# Listagem (sidebar)
# ---------------------------------------------------------------------------

def test_listar_sidebar_agrupa_favoritos_e_recentes_ordenado_por_mais_recente(db):
    f = _funcionario()
    antiga = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Antiga"), ator_id=f.id,
    )
    nova = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Nova"), ator_id=f.id,
    )
    fixada = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=_historico("Fixada"), ator_id=f.id,
    )
    IAChatSessionService.favoritar(session_id=fixada.id, funcionario_id=f.id, ator_id=f.id)

    resultado = IAChatSessionService.listar_sidebar(funcionario_id=f.id)

    assert [s.id for s in resultado["favoritos"]] == [fixada.id]
    assert [s.id for s in resultado["recentes"]] == [nova.id, antiga.id]


def test_listar_sidebar_nao_vaza_conversas_de_outro_operador(db):
    dono = _funcionario("11144477735")
    outro = _funcionario("07699220030")
    IAChatSessionService.criar_ou_atualizar(funcionario_id=dono.id, historico=_historico(), ator_id=dono.id)

    resultado = IAChatSessionService.listar_sidebar(funcionario_id=outro.id)

    assert resultado["favoritos"] == []
    assert resultado["recentes"] == []


# ---------------------------------------------------------------------------
# Truncamento de mensagens (prevenção de bloat)
# ---------------------------------------------------------------------------

def test_historico_longo_e_truncado_nas_mensagens_mais_recentes(db):
    f = _funcionario()
    historico_longo = []
    for i in range(80):
        papel = "user" if i % 2 == 0 else "assistant"
        historico_longo.append({"role": papel, "content": f"mensagem {i}"})

    sessao = IAChatSessionService.criar_ou_atualizar(
        funcionario_id=f.id, historico=historico_longo, ator_id=f.id,
    )

    assert len(sessao.historico) == IAChatSessionService._MAX_MENSAGENS_POR_SESSAO
    assert sessao.historico[-1]["content"] == "mensagem 79"
