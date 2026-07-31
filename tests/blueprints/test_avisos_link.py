# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Link do aviso de menção para o trecho da conversa (módulo Avisos)."""

from __future__ import annotations

from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role, RolePermission
from app.services.tarefa_service import TarefaService


def _cenario():
    _db.session.add(Role(nome="root", descricao="x", is_super_admin=True, ativo=True))
    role = Role(nome="op", descricao="op", is_super_admin=False, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    for acao in ("view", "create"):
        _db.session.add(RolePermission(role_id=role.id, modulo="tarefas", acao=acao))
    _db.session.add(RolePermission(role_id=role.id, modulo="avisos", acao="view"))

    autor = Funcionario(nome="Autor Um", cpf="52998224725", ativo=True, role_id=role.id)
    alvo = Funcionario(nome="Ana Gonçalves", cpf="11144477735", ativo=True, role_id=role.id)
    _db.session.add_all([autor, alvo])
    _db.session.flush()

    t = TarefaService.criar("Tarefa Alfa", ator_id=autor.id)
    c = TarefaService.comentar(t.id, "olha isso @Ana", autor_id=autor.id)
    _db.session.commit()
    return alvo.id, t.id, c.id


def _login(client, fid):
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid


def test_aviso_de_mencao_vira_link_para_o_comentario(app, db, client):
    with app.app_context():
        alvo_id, t_id, c_id = _cenario()
    _login(client, alvo_id)

    corpo = client.get("/avisos/").get_data(as_text=True)
    assert "Ir para a conversa" in corpo
    assert f"tarefa={t_id}&amp;comentario={c_id}" in corpo


def test_aviso_de_tarefa_apagada_nao_vira_link(app, db, client):
    with app.app_context():
        alvo_id, t_id, _ = _cenario()
        TarefaService.deletar(t_id, ator_id=None)
    _login(client, alvo_id)

    corpo = client.get("/avisos/").get_data(as_text=True)
    assert "Ir para a conversa" not in corpo
