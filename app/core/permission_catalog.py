# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Catálogo central de permissões RBAC do Sistur.

Este módulo é a fonte única para permissões exibidas no editor de roles,
seeds, dashboard e policies de IA/tools. Permissões continuam armazenadas em
`RolePermission(modulo, acao)`, mas o catálogo evita listas divergentes.
"""

from __future__ import annotations

PERMISSOES_DO_SISTEMA: dict[str, list[str]] = {
    "dashboard": ["view"],
    # view_all = enxerga funcionários de todas as áreas (padrão audit.view/view_all);
    # sem view_all, supervisor não-super-admin fica restrito à própria área (D17)
    "funcionarios": ["view", "view_all", "create", "edit", "desativar"],
    "ponto": ["view", "create", "edit_admin"],
    "estoque": ["view", "create", "edit", "delete", "registrar_entrada"],
    "restaurante": ["view", "create", "edit", "delete"],
    "cmv": ["view", "gerenciar_receitas"],
    "audit": ["view", "view_all"],
    "leads": ["view", "create", "edit"],
    "rh": ["view", "edit"],
    "folha_ponto": ["view", "edit", "deducao", "imprimir"],
    "qrcode": ["view", "regenerar"],
    "equipes": ["view", "create", "edit", "delete"],
    "funcoes": ["view", "create", "edit", "delete"],
    "escala": ["view", "edit"],
    "ajuste_ponto": ["aprovar"],
    "avisos": ["view", "receber_alertas"],
    # view = quadro escopado (equipes do usuário + responsável + criadas por ele);
    # view_all = enxerga todos os quadros (padrão audit.view/view_all)
    # gerenciar_rotinas = criar/editar rotina recorrente de EQUIPE (2.14b). Ato
    # maior que criar uma tarefa: gera trabalho para os outros toda semana, sem
    # fim. Rotina **pessoal** não passa por aqui — é autogerenciamento (2.13b) e
    # exige só `create`, senão o D35 nasceria travado para o funcionário-base.
    "tarefas": [
        "view", "view_all", "create", "edit", "atribuir", "concluir", "delete",
        "gerenciar_rotinas",
    ],
    # view = gera relatórios de si/da própria área/equipe; view_all = qualquer equipe/área;
    # imprimir = baixar PDF (distinto de só pré-visualizar em tela)
    "relatorios": ["view", "view_all", "imprimir"],
    "roles": [
        "manage_reservas",
        "manage_rh",
        "manage_estoque",
        "manage_restaurante",
        "manage_bot_intelligence",
    ],
    # configurar = administrar o MÓDULO (telas /reservas/admin/config/*): status,
    # banimentos, ajustes de preço, avisos e o calendário de datas especiais.
    # Distinta de `edit`, que é mexer numa reserva de um cliente. Quem opera o
    # balcão não deveria poder mudar a tabela de preços do venue inteiro.
    "reservas": [
        "view",
        "view_contact",
        "view_financial",
        "view_payments",
        "create",
        "edit",
        "delete",
        "export",
        "configurar",
    ],
    "bot_intelligence": ["view", "test", "draft", "publish", "version"],
    "pdv": ["operate", "manage_shift", "view_reports"],
    # usar = abrir o assistente interno e fazer perguntas. As tools continuam
    # aplicando o RBAC do próprio operador (ActorContext), então conceder `usar`
    # não amplia o que a pessoa enxerga — só muda o canal de consulta.
    # configurar = tabela de preço, modelo e limite de gasto por função.
    "ia": ["usar", "configurar"],
    # Landing CMS. `edit` mexe no rascunho; `publish` é o que coloca no ar e
    # dispara a revalidação do site público — separados de propósito, porque
    # errar um preço na tela é reversível e publicá-lo não é.
    "landing": ["view", "edit", "publish"],
}

_LABELS_ACAO: dict[str, str] = {
    "view": "Visualizar",
    "view_all": "Visualizar Tudo",
    "view_contact": "Ver Contatos",
    "view_financial": "Ver Valores",
    "view_payments": "Ver Pagamentos",
    "create": "Criar",
    "edit": "Editar",
    "delete": "Excluir",
    "desativar": "Desativar",
    "edit_admin": "Editar (Admin)",
    "deducao": "Registrar Dedução",
    "imprimir": "Imprimir / Exportar PDF",
    "registrar_entrada": "Registrar Entrada",
    "gerenciar_receitas": "Gerenciar Receitas",
    "gerenciar_rotinas": "Gerenciar Rotinas Recorrentes",
    "aprovar": "Aprovar",
    "regenerar": "Regenerar QR Code",
    "receber_alertas": "Receber Alertas",
    "manage_reservas": "Gerenciar Permissões de Reservas",
    "manage_rh": "Gerenciar Permissões de RH",
    "manage_estoque": "Gerenciar Permissões de Estoque",
    "manage_restaurante": "Gerenciar Permissões de Restaurante",
    "manage_bot_intelligence": "Gerenciar Permissões de Bot Intelligence",
    "export": "Exportar",
    "test": "Testar",
    "draft": "Rascunhar",
    "publish": "Publicar",
    "version": "Versionar",
    "operate": "Operar Caixa",
    "manage_shift": "Abrir/Fechar Turno",
    "view_reports": "Ver Relatórios de Caixa",
    "usar": "Usar Assistente",
    "configurar": "Configurar Módulo",
}

# Rótulos que dependem do módulo. O slug de ação é compartilhado entre grupos
# (ex.: `configurar` existe em `ia` e em `reservas`), então quando o texto
# genérico de `_LABELS_ACAO` não descreve bem o caso, a especialização entra aqui.
_LABELS_ACAO_POR_MODULO: dict[tuple[str, str], str] = {
    ("ia", "configurar"): "Configurar IA (preço, modelo, limite)",
    ("reservas", "configurar"): "Configurar Módulo (preços, status, calendário)",
    ("landing", "edit"): "Editar conteúdo (rascunho)",
    ("landing", "publish"): "Publicar no site",
}

_LABELS_MODULO: dict[str, str] = {
    "dashboard": "Dashboard",
    "funcionarios": "Funcionários",
    "ponto": "Ponto Eletrônico",
    "estoque": "Estoque",
    "restaurante": "Restaurante",
    "cmv": "CMV / Receitas",
    "audit": "Auditoria",
    "leads": "Leads",
    "rh": "RH",
    "folha_ponto": "Folha de Ponto",
    "qrcode": "QR Code de Ponto",
    "equipes": "Equipes",
    "funcoes": "Funções",
    "ajuste_ponto": "Ajuste de Ponto",
    "avisos": "Avisos",
    "tarefas": "Tarefas",
    "relatorios": "Relatórios",
    "roles": "Administração de Permissões",
    "reservas": "Reservas",
    "bot_intelligence": "Bot Intelligence",
    "pdv": "PDV (Balcão)",
    "ia": "Assistente de IA",
    "landing": "Site / Landing Pages",
}


def label_modulo(modulo: str) -> str:
    """Retorna o rótulo legível de um módulo de permissão.

    Args:
        modulo: Slug do módulo (ex.: ``reservas``).

    Returns:
        Rótulo legível para UI; fallback para o próprio slug.
    """
    return _LABELS_MODULO.get(modulo, modulo)


def label_acao(acao: str, modulo: str | None = None) -> str:
    """Retorna o rótulo legível de uma ação de permissão.

    Quando `modulo` é informado, um rótulo específico do módulo tem precedência
    sobre o genérico — necessário porque o mesmo slug de ação aparece em grupos
    diferentes com significados diferentes (ex.: ``configurar``).

    Args:
        acao: Slug da ação (ex.: ``view_financial``).
        modulo: Slug do módulo, para desambiguar ações homônimas.

    Returns:
        Rótulo legível para UI; fallback para o próprio slug.
    """
    if modulo is not None:
        especifico = _LABELS_ACAO_POR_MODULO.get((modulo, acao))
        if especifico:
            return especifico
    return _LABELS_ACAO.get(acao, acao)


def permissoes_dashboard() -> dict[str, list[str]]:
    """Retorna as permissões relevantes para o mapa do dashboard do portal.

    Returns:
        Cópia superficial do catálogo para montagem de ``perms`` no template.
    """
    return {modulo: list(acoes) for modulo, acoes in PERMISSOES_DO_SISTEMA.items()}
