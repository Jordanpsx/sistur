# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""AIToolsService — ferramentas internas para a IA do Sistur.

As ferramentas são wrappers finos sobre services/policies existentes e rodam
in-process. Elas não importam Flask, não leem sessão e sempre recebem
`ActorContext` explicitamente para garantir que a IA opere com permissões iguais
ou menores que as do operador.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import func

from app.core.access_policy import ActorContext, ReservaAccessPolicy
from app.extensions import db
from app.models.bot_intelligence import BotIntelligence
from app.models.funcionario import Funcionario
from app.models.reservas import Reserva, ReservaCategory, ReservaItem, ReservaSource
from app.services.calendar_service import CalendarService
from app.services.reserva_pricing_service import ReservaPricingService
from app.services.reserva_service import ReservaService
from app.services.rh_service import RHService
from app.services.timezone_service import TimezoneService


class AIToolsService:
    """Registro e execução de tools internas de IA.

    Nesta fase inicial, o service expõe ferramentas read-only de Reservas e RH.
    Mutações devem ser adicionadas em fases posteriores, com confirmação humana e
    auditoria explícita.
    """

    _RESERVAS_MAX_PER_PAGE = 20
    _RH_MAX_LIMIT = 20

    @staticmethod
    def _ok(data: dict[str, Any], trace: dict[str, Any]) -> dict[str, Any]:
        """Monta resposta de sucesso com trace operacional não sensível."""
        return {"status": "success", "data": data, "trace": trace}

    @staticmethod
    def _erro(message: str, trace: dict[str, Any] | None = None) -> dict[str, Any]:
        """Monta resposta de erro com trace operacional não sensível."""
        result = {"status": "error", "message": message}
        if trace is not None:
            result["trace"] = trace
        return result

    @classmethod
    def reservas_tool_schemas(cls) -> list[dict[str, Any]]:
        """Retorna schemas OpenAI das tools read-only de Reservas.

        Returns:
            Lista no formato aceito por `chat.completions.create(tools=...)`.
        """
        return [
            {
                "type": "function",
                "function": {
                    "name": "buscar_reservas",
                    "description": (
                        "Busca reservas visíveis ao operador logado. Respeita "
                        "escopo por venue e remove campos sensíveis sem permissão. "
                        "Cada reserva retornada inclui item_names (nomes dos itens/tarifas "
                        "ativos da reserva, sem preço) — use para responder perguntas "
                        "sobre qual tarifa/item cada reserva possui."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "q": {
                                "type": "string",
                                "description": "Busca por nome, documento ou telefone.",
                            },
                            "source_id": {
                                "type": "integer",
                                "description": "Filtra por ID da venue/fonte.",
                            },
                            "status": {
                                "type": "string",
                                "description": "Status da reserva, como PENDING ou PAID.",
                            },
                            "check_in_de": {
                                "type": "string",
                                "description": "Filtra reservas com check-in a partir desta data, formato YYYY-MM-DD.",
                            },
                            "check_in_ate": {
                                "type": "string",
                                "description": "Filtra reservas com check-in até esta data, formato YYYY-MM-DD.",
                            },
                            "item_nome": {
                                "type": "string",
                                "description": (
                                    "Filtra reservas que possuem ao menos um item/tarifa "
                                    "ativo cujo nome contém este texto (ex: 'Meia', 'Inteira')."
                                ),
                            },
                            "page": {"type": "integer", "minimum": 1},
                            "per_page": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "detalhar_reserva",
                    "description": (
                        "Obtém detalhes de uma reserva visível ao operador. "
                        "Campos de contato, financeiro e pagamento são redigidos "
                        "conforme as permissões do operador."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "reserva_id": {
                                "type": "integer",
                                "description": "ID da reserva no Sistur.",
                            },
                        },
                        "required": ["reserva_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "listar_itens_reserva",
                    "description": (
                        "Lista itens/catálogos de reserva por venue e categoria. "
                        "Preços aparecem somente quando o operador pode ver dados financeiros."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source_id": {
                                "type": "integer",
                                "description": "Filtra por ID da venue/fonte.",
                            },
                            "source_name": {
                                "type": "string",
                                "description": "Filtra por nome exato da venue/fonte.",
                            },
                            "category_name": {
                                "type": "string",
                                "description": "Filtra por nome exato da categoria.",
                            },
                            "include_hidden": {
                                "type": "boolean",
                                "description": "Inclui itens ocultos do bot quando permitido.",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "consultar_disponibilidade",
                    "description": (
                        "Consulta disponibilidade operacional dos itens de uma categoria "
                        "em um período. Não retorna preços."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "category_id": {
                                "type": "integer",
                                "description": "ID da categoria de reserva.",
                            },
                            "check_in": {
                                "type": "string",
                                "description": "Data inicial no formato YYYY-MM-DD.",
                            },
                            "check_out": {
                                "type": "string",
                                "description": "Data final no formato YYYY-MM-DD.",
                            },
                        },
                        "required": ["category_id", "check_in", "check_out"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cotar_reserva",
                    "description": (
                        "Calcula cotação read-only para itens de reserva usando a "
                        "precificação oficial do Sistur. Requer permissão financeira "
                        "na venue."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source_id": {
                                "type": "integer",
                                "description": "ID da venue/fonte.",
                            },
                            "source_name": {
                                "type": "string",
                                "description": "Nome exato da venue/fonte, usado se source_id não for informado.",
                            },
                            "category_id": {
                                "type": "integer",
                                "description": "ID da categoria.",
                            },
                            "category_name": {
                                "type": "string",
                                "description": "Nome exato da categoria, usado se category_id não for informado.",
                            },
                            "check_in_date": {
                                "type": "string",
                                "description": "Data de check-in no formato YYYY-MM-DD.",
                            },
                            "check_out_date": {
                                "type": "string",
                                "description": "Data de check-out no formato YYYY-MM-DD. Opcional para categoria de dia único.",
                            },
                            "items": {
                                "type": "array",
                                "description": "Itens da cotação.",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "item_id": {"type": "integer"},
                                        "quantity": {"type": "integer", "minimum": 1},
                                    },
                                    "required": ["item_id"],
                                },
                            },
                        },
                        "required": ["check_in_date", "items"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "consultar_regras_negocio",
                    "description": (
                        "Consulta as regras de negócio oficiais de uma venue por "
                        "categoria: horários, políticas de cancelamento, restrições "
                        "de idade, o que está incluso, etc. Use SEMPRE que a pergunta "
                        "for sobre política/regra/procedimento, em vez de responder "
                        "de memória. Sem o parâmetro categoria, retorna a lista de "
                        "categorias disponíveis para você escolher."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "categoria": {
                                "type": "string",
                                "description": (
                                    "Categoria da regra (ex.: 'reservas', 'churrasqueira', "
                                    "'restaurante', 'cardapio', 'copa', 'evento', 'geral'). "
                                    "Omita para listar as categorias existentes."
                                ),
                            },
                            "source_id": {
                                "type": "integer",
                                "description": "ID da venue/fonte. Omita para abranger todas as venues visíveis.",
                            },
                            "source_name": {
                                "type": "string",
                                "description": "Nome exato da venue/fonte, usado se source_id não for informado.",
                            },
                        },
                    },
                },
            },
        ]

    @classmethod
    def rh_tool_schemas(cls) -> list[dict[str, Any]]:
        """Retorna schemas OpenAI das tools read-only de RH.

        Returns:
            Lista no formato aceito por `chat.completions.create(tools=...)`.
        """
        return [
            {
                "type": "function",
                "function": {
                    "name": "listar_funcionarios_ativos",
                    "description": (
                        "Lista funcionários ativos visíveis ao operador. Não retorna CPF, "
                        "telefone, email nem outros dados pessoais sensíveis."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "q": {
                                "type": "string",
                                "description": "Filtro por nome/cargo. Use apenas quando o operador informar.",
                            },
                            "area_id": {
                                "type": "integer",
                                "description": "Filtra por ID da área, se informado.",
                            },
                            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "saldo_banco_horas",
                    "description": (
                        "Consulta o saldo atual de banco de horas de um funcionário. "
                        "Requer permissão de visualização de funcionários."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "funcionario_id": {
                                "type": "integer",
                                "description": "ID do funcionário no Sistur.",
                            },
                            "q": {
                                "type": "string",
                                "description": "Nome do funcionário quando o ID não for conhecido.",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "folha_ponto_resumo",
                    "description": (
                        "Resume a folha de ponto mensal de um funcionário, com totais, "
                        "saldo e dias que precisam de revisão."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "funcionario_id": {
                                "type": "integer",
                                "description": "ID do funcionário no Sistur.",
                            },
                            "q": {
                                "type": "string",
                                "description": "Nome do funcionário quando o ID não for conhecido.",
                            },
                            "mes": {"type": "integer", "minimum": 1, "maximum": 12},
                            "ano": {"type": "integer", "minimum": 2000, "maximum": 2100},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "funcionarios_de_folga",
                    "description": (
                        "Lista quem está de folga (ausência aprovada, escala ou jornada) "
                        "em uma data. Use para perguntas como 'quem folga sábado?'."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "data": {
                                "type": "string",
                                "description": "Data YYYY-MM-DD. Padrão: hoje.",
                            },
                            "area_id": {
                                "type": "integer",
                                "description": "Filtra por ID da área, se informado.",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "escala_do_dia",
                    "description": (
                        "Mostra quem está escalado em uma data e o status de presença "
                        "(presente, atrasado, ausente, a revisar), cruzando escala e ponto."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "data": {
                                "type": "string",
                                "description": "Data YYYY-MM-DD. Padrão: hoje.",
                            },
                            "area_id": {
                                "type": "integer",
                                "description": "Filtra por ID da área, se informado.",
                            },
                        },
                    },
                },
            },
        ]

    @classmethod
    def all_tool_schemas(cls) -> list[dict[str, Any]]:
        """Retorna schemas de todas as tools read-only disponíveis para o chat."""
        return cls.reservas_tool_schemas() + cls.rh_tool_schemas()

    @classmethod
    def reservas_dispatch(cls, actor: ActorContext) -> dict[str, Callable[..., dict[str, Any]]]:
        """Monta o mapa nome → callable para o `LLMService`.

        Args:
            actor: Contexto de autorização do operador logado.

        Returns:
            Dicionário com funções já fechadas sobre o `actor`.
        """
        return {
            "buscar_reservas": lambda **kwargs: cls.buscar_reservas(actor, **kwargs),
            "detalhar_reserva": lambda **kwargs: cls.detalhar_reserva(actor, **kwargs),
            "listar_itens_reserva": lambda **kwargs: cls.listar_itens_reserva(actor, **kwargs),
            "consultar_disponibilidade": lambda **kwargs: cls.consultar_disponibilidade(actor, **kwargs),
            "cotar_reserva": lambda **kwargs: cls.cotar_reserva(actor, **kwargs),
            "consultar_regras_negocio": lambda **kwargs: cls.consultar_regras_negocio(actor, **kwargs),
        }

    @classmethod
    def rh_dispatch(cls, actor: ActorContext) -> dict[str, Callable[..., dict[str, Any]]]:
        """Monta o mapa nome → callable para tools read-only de RH."""
        return {
            "listar_funcionarios_ativos": lambda **kwargs: cls.listar_funcionarios_ativos(actor, **kwargs),
            "saldo_banco_horas": lambda **kwargs: cls.saldo_banco_horas(actor, **kwargs),
            "folha_ponto_resumo": lambda **kwargs: cls.folha_ponto_resumo(actor, **kwargs),
            "funcionarios_de_folga": lambda **kwargs: cls.funcionarios_de_folga(actor, **kwargs),
            "escala_do_dia": lambda **kwargs: cls.escala_do_dia(actor, **kwargs),
        }

    @classmethod
    def all_dispatch(cls, actor: ActorContext) -> dict[str, Callable[..., dict[str, Any]]]:
        """Monta o mapa nome → callable de todas as tools read-only do chat."""
        dispatch = cls.reservas_dispatch(actor)
        dispatch.update(cls.rh_dispatch(actor))
        return dispatch

    @classmethod
    def listar_funcionarios_ativos(
        cls,
        actor: ActorContext,
        *,
        q: str | None = None,
        area_id: int | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Lista funcionários ativos com redação de campos pessoais.

        Args:
            actor: Contexto de autorização.
            q: Filtro opcional por nome/cargo.
            area_id: Área específica.
            limit: Quantidade máxima, limitada para evitar exportação.

        Returns:
            Dict serializável com funcionários redigidos e trace.
        """
        if not actor.has("funcionarios", "view"):
            return cls._erro(
                "Operador sem permissão para listar funcionários.",
                {
                    "tool": "listar_funcionarios_ativos",
                    "permission_blocks": ["funcionarios.view"],
                    "redactions": cls._rh_redactions(),
                },
            )

        limit = min(max(int(limit or 10), 1), cls._RH_MAX_LIMIT)
        escopo = cls._escopo_area_ator(actor)
        filtros = {
            "q": (q or "").strip() or None,
            "area_id": area_id,
            "status": "ativo",
            "limit": limit,
        }
        pag = RHService.listar_com_filtros(
            q=filtros["q"] or "",
            area_id=area_id,
            status="ativo",
            per_page=limit,
            escopo_area_id=escopo,
        )
        visible = pag.items
        return cls._ok(
            {
                "total": pag.total,
                "limit": limit,
                "funcionarios": [cls._serializar_funcionario_basico(f) for f in visible],
            },
            {
                "tool": "listar_funcionarios_ativos",
                "filters": filtros,
                "limit": limit,
                "returned_count": len(visible),
                "total_count": pag.total,
                "redactions": cls._rh_redactions(),
                "permission_blocks": [],
                "escopo_area_id": escopo,
            },
        )

    @classmethod
    def saldo_banco_horas(
        cls,
        actor: ActorContext,
        *,
        funcionario_id: int | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        """Consulta saldo de banco de horas de um funcionário.

        Args:
            actor: Contexto de autorização.
            funcionario_id: ID do funcionário.
            q: Busca por nome quando o ID não é informado.

        Returns:
            Dict serializável com o saldo redigido e trace.
        """
        if not actor.has("funcionarios", "view"):
            return cls._erro(
                "Operador sem permissão para ver funcionários.",
                {
                    "tool": "saldo_banco_horas",
                    "permission_blocks": ["funcionarios.view"],
                    "redactions": cls._rh_redactions(),
                },
            )

        funcionario, erro = cls._resolver_funcionario(
            funcionario_id=funcionario_id, q=q, actor=actor
        )
        filtros = {"funcionario_id": funcionario_id, "q": (q or "").strip() or None}
        if erro:
            return cls._erro(erro, {"tool": "saldo_banco_horas", "filters": filtros})

        saldo = int(funcionario.banco_horas_acumulado or 0)
        return cls._ok(
            {
                "funcionario": cls._serializar_funcionario_basico(funcionario),
                "saldo_minutos": saldo,
                "saldo_formatado": funcionario.saldo_banco_horas_formatado(),
            },
            {
                "tool": "saldo_banco_horas",
                "filters": filtros,
                "returned_count": 1,
                "redactions": cls._rh_redactions(),
                "permission_blocks": [],
            },
        )

    @classmethod
    def folha_ponto_resumo(
        cls,
        actor: ActorContext,
        *,
        funcionario_id: int | None = None,
        q: str | None = None,
        mes: int | None = None,
        ano: int | None = None,
    ) -> dict[str, Any]:
        """Resume a folha de ponto mensal de um funcionário.

        Args:
            actor: Contexto de autorização.
            funcionario_id: ID do funcionário.
            q: Busca por nome quando o ID não é informado.
            mes: Mês do período.
            ano: Ano do período.

        Returns:
            Dict serializável com totais mensais e dias de revisão.
        """
        if not actor.has("folha_ponto", "view"):
            return cls._erro(
                "Operador sem permissão para ver folha de ponto.",
                {
                    "tool": "folha_ponto_resumo",
                    "permission_blocks": ["folha_ponto.view"],
                    "redactions": cls._rh_redactions() + ["punch_details"],
                },
            )

        hoje = date.today()
        mes = int(mes or hoje.month)
        ano = int(ano or hoje.year)
        if mes < 1 or mes > 12:
            return cls._erro("mes deve estar entre 1 e 12.", {"tool": "folha_ponto_resumo"})

        funcionario, erro = cls._resolver_funcionario(
            funcionario_id=funcionario_id, q=q, actor=actor
        )
        filtros = {
            "funcionario_id": funcionario_id,
            "q": (q or "").strip() or None,
            "mes": mes,
            "ano": ano,
        }
        if erro:
            return cls._erro(erro, {"tool": "folha_ponto_resumo", "filters": filtros})

        try:
            dados = RHService.folha_ponto_mes(funcionario.id, ano, mes)
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "folha_ponto_resumo", "filters": filtros})

        linhas = []
        for linha in dados["linhas"]:
            linhas.append({
                "data": linha["shift_date"].isoformat(),
                "dia_semana": linha["dia_semana"],
                "minutos_trabalhados": int(linha["minutos_trabalhados"] or 0),
                "expected_minutes": int(linha["expected_minutes_snapshot"] or 0),
                "saldo_minutos": int(linha["saldo_calculado_minutos"] or 0),
                "status": linha["status"],
                "needs_review": bool(linha["needs_review"]),
                "batidas": cls._linha_batidas_resumo(linha),
            })

        return cls._ok(
            {
                "funcionario": cls._serializar_funcionario_basico(funcionario),
                "periodo": {"mes": mes, "ano": ano},
                "total_minutos_trabalhados": int(dados["total_minutos_trabalhados"] or 0),
                "total_saldo_minutos": int(dados["total_saldo_minutos"] or 0),
                "total_expected_minutos": int(dados["total_expected_minutos"] or 0),
                "dias_com_revisao": int(dados["dias_com_revisao"] or 0),
                "linhas": linhas,
            },
            {
                "tool": "folha_ponto_resumo",
                "filters": filtros,
                "returned_count": len(linhas),
                "redactions": cls._rh_redactions(),
                "permission_blocks": [],
            },
        )

    @classmethod
    def funcionarios_de_folga(
        cls,
        actor: ActorContext,
        *,
        data: str | None = None,
        area_id: int | None = None,
    ) -> dict[str, Any]:
        """Lista quem está de folga (ausência, escala ou jornada) numa data.

        Args:
            actor: Contexto de autorização.
            data: Data no formato YYYY-MM-DD. Padrão: hoje.
            area_id: Filtra por área específica, dentro do escopo do ator.

        Returns:
            Dict serializável com a lista de folgas e trace.
        """
        if not actor.has("funcionarios", "view"):
            return cls._erro(
                "Operador sem permissão para listar funcionários.",
                {
                    "tool": "funcionarios_de_folga",
                    "permission_blocks": ["funcionarios.view"],
                    "redactions": cls._rh_redactions(),
                },
            )

        try:
            dia = cls._parse_date(data, "data") if data else date.today()
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "funcionarios_de_folga"})

        escopo = cls._escopo_area_ator(actor)
        filtros = {"data": dia.isoformat(), "area_id": area_id}

        itens = RHService.funcionarios_de_folga(dia)
        if escopo is not None:
            itens = [i for i in itens if i["funcionario"].area_id == escopo]
        if area_id is not None:
            itens = [i for i in itens if i["funcionario"].area_id == area_id]

        return cls._ok(
            {
                "data": dia.isoformat(),
                "total": len(itens),
                "folgas": [
                    {
                        "funcionario": cls._serializar_funcionario_basico(i["funcionario"]),
                        "motivo": i["motivo"],
                        "fonte": i["fonte"],
                    }
                    for i in itens
                ],
            },
            {
                "tool": "funcionarios_de_folga",
                "filters": filtros,
                "returned_count": len(itens),
                "redactions": cls._rh_redactions(),
                "permission_blocks": [],
                "escopo_area_id": escopo,
            },
        )

    @classmethod
    def escala_do_dia(
        cls,
        actor: ActorContext,
        *,
        data: str | None = None,
        area_id: int | None = None,
    ) -> dict[str, Any]:
        """Mostra a presença esperada do dia: presente, atrasado, ausente, a revisar.

        Cruza a escala publicada (NORMAL) com o ponto batido. Depende de haver
        escala gerada para o período (2.3).

        Args:
            actor: Contexto de autorização.
            data: Data no formato YYYY-MM-DD. Padrão: hoje.
            area_id: Filtra por área específica, dentro do escopo do ator.

        Returns:
            Dict serializável com o status de presença por escalado e trace.
        """
        if not actor.has("funcionarios", "view"):
            return cls._erro(
                "Operador sem permissão para ver a escala.",
                {
                    "tool": "escala_do_dia",
                    "permission_blocks": ["funcionarios.view"],
                    "redactions": cls._rh_redactions(),
                },
            )

        try:
            dia = cls._parse_date(data, "data") if data else date.today()
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "escala_do_dia"})

        escopo = cls._escopo_area_ator(actor)
        area_efetiva = area_id if (area_id is not None and escopo is None) else escopo
        filtros = {"data": dia.isoformat(), "area_id": area_id}

        from app.services.escala_service import EscalaService

        itens = EscalaService.presenca_dia(dia, area_id=area_efetiva)

        return cls._ok(
            {
                "data": dia.isoformat(),
                "total": len(itens),
                "escalados": [
                    {
                        "funcionario": cls._serializar_funcionario_basico(i["funcionario"]),
                        "status": i["status"],
                        "primeira_batida": (
                            i["primeira_batida"].isoformat() if i["primeira_batida"] else None
                        ),
                        "labels": i["labels"],
                    }
                    for i in itens
                ],
            },
            {
                "tool": "escala_do_dia",
                "filters": filtros,
                "returned_count": len(itens),
                "redactions": cls._rh_redactions(),
                "permission_blocks": [],
                "escopo_area_id": escopo,
            },
        )

    @classmethod
    def buscar_reservas(
        cls,
        actor: ActorContext,
        *,
        q: str | None = None,
        source_id: int | None = None,
        status: str | None = None,
        check_in_de: str | None = None,
        check_in_ate: str | None = None,
        item_nome: str | None = None,
        page: int = 1,
        per_page: int = 10,
    ) -> dict[str, Any]:
        """Busca reservas visíveis ao operador.

        Args:
            actor: Contexto de autorização.
            q: Busca livre por cliente/documento/telefone.
            source_id: Fonte/venue específica.
            status: Status de reserva.
            check_in_de: Data mínima de check-in, formato ISO YYYY-MM-DD.
            check_in_ate: Data máxima de check-in, formato ISO YYYY-MM-DD.
            item_nome: Filtra por reservas com item/tarifa cujo nome contém este texto.
            page: Página de resultados.
            per_page: Quantidade por página, limitada para evitar exportação.

        Returns:
            Dict serializável com status, paginação e reservas redigidas.
        """
        page = max(int(page or 1), 1)
        per_page = min(max(int(per_page or 10), 1), cls._RESERVAS_MAX_PER_PAGE)
        filters = {
            "q": (q or "").strip() or None,
            "source_id": source_id,
            "status": status,
            "check_in_de": check_in_de,
            "check_in_ate": check_in_ate,
            "item_nome": (item_nome or "").strip() or None,
            "page": page,
            "per_page": per_page,
        }
        try:
            check_in_de_data = cls._parse_date(check_in_de, "check_in_de") if check_in_de else None
            check_in_ate_data = cls._parse_date(check_in_ate, "check_in_ate") if check_in_ate else None
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "buscar_reservas", "filters": filters})

        try:
            reservas, total = ReservaService.listar(
                source_id=source_id,
                status=status,
                q=filters["q"],
                check_in_de=check_in_de_data,
                check_in_ate=check_in_ate_data,
                item_nome=filters["item_nome"],
                page=page,
                per_page=per_page,
                actor=actor,
            )
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "buscar_reservas", "filters": filters})

        redactions = sorted({
            field
            for reserva in reservas
            for field in cls._reserva_redactions(actor, reserva.source_id)
        })
        return cls._ok(
            {
                "total": total,
                "page": page,
                "per_page": per_page,
                "reservas": [
                    cls._serializar_reserva(reserva, actor=actor, include_items=False)
                    for reserva in reservas
                ],
            },
            {
                "tool": "buscar_reservas",
                "filters": filters,
                "limit": per_page,
                "returned_count": len(reservas),
                "total_count": total,
                "redactions": redactions,
                "permission_blocks": [],
            },
        )

    @classmethod
    def detalhar_reserva(
        cls,
        actor: ActorContext,
        *,
        reserva_id: int,
    ) -> dict[str, Any]:
        """Detalha uma reserva, aplicando RBAC e redação de campos.

        Args:
            actor: Contexto de autorização.
            reserva_id: ID da reserva.

        Returns:
            Dict serializável com status e reserva redigida, ou erro.
        """
        reserva = db.session.get(Reserva, int(reserva_id))
        if not reserva or reserva.deleted_at is not None:
            return cls._erro(
                "Reserva não encontrada.",
                {"tool": "detalhar_reserva", "filters": {"reserva_id": reserva_id}},
            )
        if not ReservaAccessPolicy.can_view(actor, reserva):
            return cls._erro(
                "Operador sem permissão para ver esta reserva.",
                {
                    "tool": "detalhar_reserva",
                    "filters": {"reserva_id": reserva_id},
                    "permission_blocks": ["reservas.view"],
                },
            )
        return cls._ok(
            {
                "reserva": cls._serializar_reserva(reserva, actor=actor, include_items=True),
            },
            {
                "tool": "detalhar_reserva",
                "filters": {"reserva_id": reserva_id},
                "returned_count": 1,
                "redactions": cls._reserva_redactions(actor, reserva.source_id),
                "permission_blocks": [],
            },
        )

    @classmethod
    def listar_itens_reserva(
        cls,
        actor: ActorContext,
        *,
        source_id: int | None = None,
        source_name: str | None = None,
        category_name: str | None = None,
        include_hidden: bool = False,
    ) -> dict[str, Any]:
        """Lista itens de reserva respeitando escopo de venue.

        Args:
            actor: Contexto de autorização.
            source_id: Filtro por venue.
            source_name: Filtro por nome de venue.
            category_name: Filtro por nome de categoria.
            include_hidden: Se True, inclui itens ocultos do bot.

        Returns:
            Dict serializável com fontes e itens permitidos.
        """
        visible_source_ids = ReservaAccessPolicy.visible_source_ids(actor)
        if visible_source_ids == []:
            return cls._ok(
                {"sources": [], "items": []},
                {
                    "tool": "listar_itens_reserva",
                    "filters": {
                        "source_id": source_id,
                        "source_name": source_name,
                        "category_name": category_name,
                        "include_hidden": include_hidden,
                    },
                    "returned_count": 0,
                    "permission_blocks": ["reservas.view"],
                    "redactions": [],
                },
            )

        query = (
            db.session.query(ReservaItem)
            .join(ReservaCategory, ReservaItem.category_id == ReservaCategory.id)
            .join(ReservaSource, ReservaCategory.source_id == ReservaSource.id)
            .filter(
                ReservaItem.deleted_at.is_(None),
                ReservaCategory.deleted_at.is_(None),
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.name, ReservaCategory.name, ReservaItem.name)
        )
        if visible_source_ids is not None:
            query = query.filter(ReservaSource.id.in_(visible_source_ids))
        if source_id is not None:
            query = query.filter(ReservaSource.id == int(source_id))
        if source_name:
            query = query.filter(func.lower(ReservaSource.name) == source_name.strip().lower())
        if category_name:
            query = query.filter(func.lower(ReservaCategory.name) == category_name.strip().lower())
        if not include_hidden:
            query = query.filter(ReservaItem.visible_to_bot.is_(True))

        items_data: list[dict[str, Any]] = []
        sources_by_id: dict[int, dict[str, Any]] = {}
        for item in query.all():
            category = item.category
            source = category.source
            source_entry = sources_by_id.setdefault(
                source.id,
                {"id": source.id, "name": source.name, "categories": []},
            )
            if category.id not in {c["id"] for c in source_entry["categories"]}:
                source_entry["categories"].append({"id": category.id, "name": category.name})

            can_view_financial = actor.has("reservas", "view_financial", source.id)
            item_data = {
                "id": item.id,
                "name": item.name,
                "category": category.name,
                "source": source.name,
                "source_id": source.id,
                "category_id": category.id,
                "group_id": item.group_id,
                "group_name": item.group.name if item.group and item.group.deleted_at is None else None,
                "group_path": item.group.display_path if item.group and item.group.deleted_at is None else None,
                "uses_physical_resource": item.group_id is not None,
                "billing_type": item.billing_type.value if item.billing_type else None,
                "requires_deposit": item.requires_deposit,
                "is_entry_ticket": item.is_entry_ticket,
                "visible_to_bot": item.visible_to_bot,
                "bot_description": item.bot_description,
            }
            if can_view_financial:
                item_data.update({
                    "base_price": cls._decimal(item.price),
                    "price_weekday": cls._decimal(item.price_weekday),
                    "price_weekend": cls._decimal(item.price_weekend),
                    "price_holiday": cls._decimal(item.price_holiday),
                })
            items_data.append(item_data)

        return cls._ok(
            {
                "sources": list(sources_by_id.values()),
                "items": items_data,
            },
            {
                "tool": "listar_itens_reserva",
                "filters": {
                    "source_id": source_id,
                    "source_name": source_name,
                    "category_name": category_name,
                    "include_hidden": include_hidden,
                },
                "returned_count": len(items_data),
                "source_count": len(sources_by_id),
                "redactions": (
                    [] if any(
                        actor.has("reservas", "view_financial", sid)
                        for sid in sources_by_id
                    ) else ["price"]
                ),
                "permission_blocks": [],
            },
        )

    @classmethod
    def consultar_disponibilidade(
        cls,
        actor: ActorContext,
        *,
        category_id: int,
        check_in: str,
        check_out: str,
    ) -> dict[str, Any]:
        """Consulta disponibilidade dos itens de uma categoria.

        Args:
            actor: Contexto de autorização.
            category_id: ID da categoria.
            check_in: Data inicial no formato ISO ``YYYY-MM-DD``.
            check_out: Data final no formato ISO ``YYYY-MM-DD``.

        Returns:
            Dict serializável com os itens e consumo/disponibilidade do período,
            ou erro de autorização/validação.
        """
        try:
            category = db.session.get(ReservaCategory, int(category_id))
        except (TypeError, ValueError):
            return cls._erro("category_id deve ser um inteiro.", {"tool": "consultar_disponibilidade"})
        if not category or category.deleted_at is not None:
            return cls._erro("Categoria não encontrada.", {"tool": "consultar_disponibilidade"})

        source = category.source
        if not source or source.deleted_at is not None or not source.is_active:
            return cls._erro("Venue da categoria não está ativa.", {"tool": "consultar_disponibilidade"})
        if not actor.has("reservas", "view", source.id):
            return cls._erro(
                "Operador sem permissão para consultar esta venue.",
                {
                    "tool": "consultar_disponibilidade",
                    "filters": {"category_id": category_id},
                    "permission_blocks": ["reservas.view"],
                },
            )

        try:
            check_in_date = cls._parse_date(check_in, "check_in")
            check_out_date = cls._parse_date(check_out, "check_out")
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "consultar_disponibilidade"})

        try:
            items = ReservaService.verificar_disponibilidade(
                category_id=category.id,
                check_in=check_in_date,
                check_out=check_out_date,
            )
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "consultar_disponibilidade"})

        return cls._ok(
            {
                "source": {"id": source.id, "name": source.name},
                "category": {"id": category.id, "name": category.name},
                "check_in": check_in_date.isoformat(),
                "check_out": check_out_date.isoformat(),
                "items": items,
            },
            {
                "tool": "consultar_disponibilidade",
                "filters": {
                    "category_id": category.id,
                    "check_in": check_in_date.isoformat(),
                    "check_out": check_out_date.isoformat(),
                },
                "returned_count": len(items),
                "redactions": ["price"],
                "permission_blocks": [],
            },
        )

    @classmethod
    def cotar_reserva(
        cls,
        actor: ActorContext,
        *,
        items: list[dict[str, Any]],
        check_in_date: str,
        check_out_date: str | None = None,
        source_id: int | None = None,
        source_name: str | None = None,
        category_id: int | None = None,
        category_name: str | None = None,
    ) -> dict[str, Any]:
        """Calcula cotação read-only pela precificação oficial de Reservas.

        Args:
            actor: Contexto de autorização.
            items: Lista de ``{"item_id": int, "quantity": int}``.
            check_in_date: Data de entrada no formato ``YYYY-MM-DD``.
            check_out_date: Data de saída no formato ``YYYY-MM-DD``. Se omitida,
                usa a regra da categoria ou o dia seguinte.
            source_id: ID da venue.
            source_name: Nome da venue, usado quando `source_id` não for informado.
            category_id: ID da categoria.
            category_name: Nome da categoria, usado quando `category_id` não for informado.

        Returns:
            Dict serializável com cotação, ou erro quando o operador não possui
            permissão financeira na venue.
        """
        if not isinstance(items, list) or not items:
            return cls._erro("Informe ao menos um item para cotar.", {"tool": "cotar_reserva"})

        try:
            check_in = cls._parse_date(check_in_date, "check_in_date")
            requested_check_out = (
                cls._parse_date(check_out_date, "check_out_date")
                if check_out_date else None
            )
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "cotar_reserva"})

        source = cls._resolver_source(source_id=source_id, source_name=source_name)
        if not source:
            source = cls._resolver_source_from_items(items)
        if not source:
            return cls._erro("Venue não encontrada.", {"tool": "cotar_reserva"})
        if not actor.has("reservas", "view", source.id):
            return cls._erro(
                "Operador sem permissão para consultar esta venue.",
                {
                    "tool": "cotar_reserva",
                    "filters": {"source_id": source.id},
                    "permission_blocks": ["reservas.view"],
                },
            )
        if not actor.has("reservas", "view_financial", source.id):
            return cls._erro(
                "Operador sem permissão para ver valores desta venue.",
                {
                    "tool": "cotar_reserva",
                    "filters": {"source_id": source.id},
                    "permission_blocks": ["reservas.view_financial"],
                },
            )

        category = cls._resolver_category(
            source_id=source.id,
            category_id=category_id,
            category_name=category_name,
        )
        if (category_id is not None or category_name) and not category:
            return cls._erro("Categoria não encontrada nesta venue.", {"tool": "cotar_reserva"})

        items_list: list[dict[str, int]] = []
        for idx, item_spec in enumerate(items, start=1):
            if not isinstance(item_spec, dict):
                return cls._erro(f"Item #{idx}: formato inválido.", {"tool": "cotar_reserva"})
            try:
                item_id = int(item_spec.get("item_id"))
                quantity = int(item_spec.get("quantity", 1))
            except (TypeError, ValueError):
                return cls._erro(f"Item #{idx}: item_id e quantity devem ser inteiros.", {"tool": "cotar_reserva"})
            if quantity < 1:
                return cls._erro(f"Item #{idx}: quantity deve ser >= 1.", {"tool": "cotar_reserva"})

            item = db.session.get(ReservaItem, item_id)
            if not item or item.deleted_at is not None:
                return cls._erro(f"Item {item_id} não encontrado.", {"tool": "cotar_reserva"})
            if item.category.source_id != source.id:
                return cls._erro(f"Item {item_id} não pertence à venue informada.", {"tool": "cotar_reserva"})
            if category and item.category_id != category.id:
                return cls._erro(f"Item {item_id} não pertence à categoria informada.", {"tool": "cotar_reserva"})

            if category is None:
                category = item.category
            items_list.append({"item_id": item_id, "quantity": quantity})

        if category is None:
            return cls._erro("Não foi possível resolver a categoria da cotação.", {"tool": "cotar_reserva"})

        check_out, pricing_check_out = cls._effective_checkout(category, check_in, requested_check_out)
        if requested_check_out and requested_check_out < check_in:
            return cls._erro("check_out_date deve ser posterior ou igual ao check_in_date.", {"tool": "cotar_reserva"})

        try:
            pricing = ReservaPricingService.calculate(
                source_id=source.id,
                check_in_date=check_in,
                check_out_date=pricing_check_out,
                items=items_list,
                category_id=category.id,
            )
        except ValueError as exc:
            return cls._erro(str(exc), {"tool": "cotar_reserva"})

        return cls._ok(
            {
                "source": {"id": source.id, "name": source.name},
                "category": {"id": category.id, "name": category.name},
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat() if check_out else None,
                "day_type": cls._day_type(check_in),
                "pricing": pricing,
            },
            {
                "tool": "cotar_reserva",
                "filters": {
                    "source_id": source.id,
                    "category_id": category.id,
                    "check_in_date": check_in.isoformat(),
                    "check_out_date": check_out.isoformat() if check_out else None,
                    "items_count": len(items_list),
                },
                "returned_count": len(pricing.get("items_breakdown") or []),
                "redactions": [],
                "permission_blocks": [],
            },
        )

    @classmethod
    def consultar_regras_negocio(
        cls,
        actor: ActorContext,
        *,
        categoria: str | None = None,
        source_id: int | None = None,
        source_name: str | None = None,
    ) -> dict[str, Any]:
        """Consulta regras de negócio de uma venue por categoria (Bot Intelligence).

        Recuperação por chave, não semântica: `BotIntelligence` já tem
        `UNIQUE(source_id, category)`, então a categoria certa é encontrada por
        filtro exato — sem embedding e sem risco de trazer o trecho errado.
        Sem `categoria`, devolve a lista de categorias para o modelo escolher.

        Args:
            actor: Contexto de autorização.
            categoria: Categoria da regra. None lista as disponíveis.
            source_id: Filtro por venue.
            source_name: Filtro por nome de venue, se `source_id` não vier.

        Returns:
            Dict serializável com as regras da categoria, ou a lista de
            categorias disponíveis quando `categoria` não é informada.
        """
        filtros = {
            "categoria": (categoria or "").strip() or None,
            "source_id": source_id,
            "source_name": (source_name or "").strip() or None,
        }

        visible_source_ids = ReservaAccessPolicy.visible_source_ids(actor)
        if visible_source_ids == []:
            return cls._ok(
                {"categorias": [], "regras": []},
                {
                    "tool": "consultar_regras_negocio",
                    "filters": filtros,
                    "returned_count": 0,
                    "redactions": [],
                    "permission_blocks": ["reservas.view"],
                },
            )

        query = (
            db.session.query(BotIntelligence)
            .join(ReservaSource, BotIntelligence.source_id == ReservaSource.id)
            .filter(
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.name, BotIntelligence.category)
        )
        if visible_source_ids is not None:
            query = query.filter(ReservaSource.id.in_(visible_source_ids))
        if source_id is not None:
            query = query.filter(ReservaSource.id == int(source_id))
        if filtros["source_name"]:
            query = query.filter(ReservaSource.name == filtros["source_name"])

        registros = query.all()

        # Sem categoria: devolve o índice para o modelo escolher na próxima rodada.
        if not filtros["categoria"]:
            return cls._ok(
                {
                    "categorias": sorted({r.category for r in registros}),
                    "regras": [],
                },
                {
                    "tool": "consultar_regras_negocio",
                    "filters": filtros,
                    "returned_count": len({r.category for r in registros}),
                    "redactions": [],
                    "permission_blocks": [],
                },
            )

        alvo = filtros["categoria"].lower()
        encontrados = [r for r in registros if (r.category or "").lower() == alvo]

        if not encontrados:
            return cls._erro(
                f"Categoria '{filtros['categoria']}' não encontrada.",
                {
                    "tool": "consultar_regras_negocio",
                    "filters": filtros,
                    "categorias_disponiveis": sorted({r.category for r in registros}),
                },
            )

        return cls._ok(
            {
                "regras": [
                    {
                        "categoria": r.category,
                        "source_id": r.source_id,
                        "source_name": r.source.name if r.source else None,
                        "texto": r.business_rules_text or "",
                        "atualizado_em": (
                            r.last_updated.isoformat() if r.last_updated else None
                        ),
                    }
                    for r in encontrados
                ],
            },
            {
                "tool": "consultar_regras_negocio",
                "filters": filtros,
                "returned_count": len(encontrados),
                "redactions": [],
                "permission_blocks": [],
            },
        )

    @classmethod
    def _serializar_reserva(
        cls,
        reserva: Reserva,
        *,
        actor: ActorContext,
        include_items: bool,
    ) -> dict[str, Any]:
        """Serializa uma reserva para uso por tools de IA.

        Args:
            reserva: Reserva persistida.
            actor: Contexto de autorização.
            include_items: Se True, inclui linhas de itens da reserva.

        Returns:
            Dict redigido por `ReservaAccessPolicy`.
        """
        data: dict[str, Any] = {
            "id": reserva.id,
            "group_id": reserva.group_id,
            "version": reserva.version,
            "source_id": reserva.source_id,
            "category_id": reserva.category_id,
            "customer_name": reserva.customer_name,
            "customer_document": reserva.customer_document,
            "metadata_info": reserva.metadata_info or {},
            "origin": reserva.origin.value if reserva.origin else None,
            "status": reserva.status.value if hasattr(reserva.status, "value") else str(reserva.status),
            "check_in_date": reserva.check_in_date.isoformat() if reserva.check_in_date else None,
            "check_out_date": reserva.check_out_date.isoformat() if reserva.check_out_date else None,
            "subtotal_amount": cls._decimal(reserva.subtotal_amount),
            "discount_amount": cls._decimal(reserva.discount_amount),
            "service_fee_amount": cls._decimal(reserva.service_fee_amount),
            "total_amount": cls._decimal(reserva.total_amount),
            "payment_data": reserva.payment_data,
            "pix_data": reserva.pix_data,
            "expires_at": reserva.expires_at.isoformat() if reserva.expires_at else None,
            "criado_em": reserva.criado_em.isoformat() if reserva.criado_em else None,
            "item_names": sorted({
                link.item.name
                for link in reserva.items
                if link.deleted_at is None and link.item is not None
            }),
        }
        if include_items:
            data["items"] = [
                {
                    "item_id": link.item_id,
                    "item_name": link.item.name if link.item else None,
                    "quantity": link.quantity,
                    "unit_price": cls._decimal(link.unit_price),
                    "item_total": cls._decimal(link.item_total),
                    "locked_price": cls._decimal(link.locked_price),
                    "resource_id": link.resource_id,
                    "resource_name": link.resource.name if link.resource else None,
                }
                for link in reserva.items
                if link.deleted_at is None
            ]
        return ReservaAccessPolicy.redact_dict(actor, data)

    @staticmethod
    def _serializar_funcionario_basico(funcionario: Funcionario) -> dict[str, Any]:
        """Serializa funcionário para IA sem dados pessoais sensíveis."""
        return {
            "id": funcionario.id,
            "nome": funcionario.nome,
            "cargo": funcionario.cargo,
            "area_id": funcionario.area_id,
            "area": funcionario.area.name if funcionario.area else None,
            "ativo": bool(funcionario.ativo),
        }

    @staticmethod
    def _rh_redactions() -> list[str]:
        """Lista grupos de campos de RH nunca expostos neste MVP."""
        return ["cpf", "email", "telefone", "senha", "token_qr", "documentos_trabalhistas"]

    @staticmethod
    def _escopo_area_ator(actor: ActorContext) -> int | None:
        """Restrição de área do ator para as tools de RH (1.3 / D17).

        Mesmo padrão do audit viewer e da listagem de RH: super admin e quem
        tem `funcionarios.view_all` enxergam todas as áreas (None); qualquer
        outro operador fica restrito à própria área. A IA nunca vê mais do
        que o operador logado veria no painel.

        Args:
            actor: Contexto de autorização do operador.

        Returns:
            area_id para restringir a consulta, ou None se sem restrição.
        """
        if actor.is_super_admin or actor.has("funcionarios", "view_all"):
            return None
        return actor.area_id

    @staticmethod
    def _resolver_funcionario(
        *,
        funcionario_id: int | None = None,
        q: str | None = None,
        actor: ActorContext | None = None,
    ) -> tuple[Funcionario | None, str | None]:
        """Resolve um funcionário por ID ou busca textual curta, dentro do escopo do ator.

        Args:
            funcionario_id: PK do funcionário, quando conhecido.
            q: Busca textual por nome, usada quando o ID não é informado.
            actor: Contexto de autorização — restringe a área visível (D17).
                None mantém o comportamento sem escopo (uso interno confiável).

        Returns:
            Tupla (funcionário, mensagem de erro). Fora do escopo do ator
            responde "não encontrado" — mesma mensagem de inexistente, para
            não vazar a existência do registro (padrão IDOR-safe do projeto).
        """
        escopo = AIToolsService._escopo_area_ator(actor) if actor is not None else None

        if funcionario_id is not None:
            try:
                funcionario = db.session.get(Funcionario, int(funcionario_id))
            except (TypeError, ValueError):
                return None, "funcionario_id deve ser um inteiro."
            if not funcionario or not funcionario.ativo:
                return None, "Funcionário não encontrado."
            if escopo is not None and funcionario.area_id != escopo:
                return None, "Funcionário não encontrado."
            return funcionario, None

        termo = (q or "").strip()
        if not termo:
            return None, "Informe funcionario_id ou q."

        pag = RHService.listar_com_filtros(
            q=termo, status="ativo", per_page=50, escopo_area_id=escopo
        )
        if not pag.items:
            return None, "Funcionário não encontrado."
        if pag.total > 1:
            return None, "Mais de um funcionário encontrado. Refine a busca ou informe funcionario_id."
        return pag.items[0], None

    @staticmethod
    def _linha_batidas_resumo(linha: dict[str, Any]) -> dict[str, str | None]:
        """Resume horários de batidas de uma linha da folha em HH:MM local."""
        result: dict[str, str | None] = {}
        for key in ("clock_in", "lunch_start", "lunch_end", "clock_out"):
            entry = linha.get(key)
            if not entry:
                result[key] = None
                continue
            local_value = TimezoneService.datetime_local_input(entry.punch_time)
            result[key] = local_value[11:16] if local_value else None
        return result

    @staticmethod
    def _decimal(value: Decimal | None) -> str | None:
        """Serializa Decimal como string preservando precisão monetária."""
        return str(value) if value is not None else None

    @staticmethod
    def _reserva_redactions(actor: ActorContext, source_id: int | None) -> list[str]:
        """Lista grupos de campos redigidos para uma reserva naquele escopo."""
        redactions: list[str] = []
        if not actor.has("reservas", "view_contact", source_id):
            redactions.append("contact")
        if not actor.has("reservas", "view_financial", source_id):
            redactions.append("financial")
        if not actor.has("reservas", "view_payments", source_id):
            redactions.append("payments")
        return redactions

    @staticmethod
    def _parse_date(value: str | None, field_name: str) -> date:
        """Converte uma string ISO em `date`.

        Args:
            value: Valor textual esperado em ``YYYY-MM-DD``.
            field_name: Nome do campo para mensagens de erro.

        Returns:
            Data convertida.

        Raises:
            ValueError: Se o valor estiver ausente ou inválido.
        """
        if not value:
            raise ValueError(f"{field_name} é obrigatório.")
        try:
            return date.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise ValueError(f"{field_name} inválido. Use YYYY-MM-DD.") from exc

    @staticmethod
    def _resolver_source(
        *,
        source_id: int | None = None,
        source_name: str | None = None,
    ) -> ReservaSource | None:
        """Resolve uma venue por ID ou nome exato."""
        query = db.session.query(ReservaSource).filter(
            ReservaSource.deleted_at.is_(None),
            ReservaSource.is_active.is_(True),
        )
        if source_id is not None:
            return query.filter(ReservaSource.id == int(source_id)).first()
        if source_name:
            return query.filter(func.lower(ReservaSource.name) == source_name.strip().lower()).first()
        return None

    @staticmethod
    def _resolver_source_from_items(items: list[dict[str, Any]]) -> ReservaSource | None:
        """Resolve a venue a partir do primeiro item da cotação."""
        if not items or not isinstance(items[0], dict):
            return None
        try:
            item_id = int(items[0].get("item_id"))
        except (TypeError, ValueError):
            return None
        item = db.session.get(ReservaItem, item_id)
        if not item or item.deleted_at is not None or not item.category:
            return None
        source = item.category.source
        if not source or source.deleted_at is not None or not source.is_active:
            return None
        return source

    @staticmethod
    def _resolver_category(
        *,
        source_id: int,
        category_id: int | None = None,
        category_name: str | None = None,
    ) -> ReservaCategory | None:
        """Resolve uma categoria por ID ou nome exato dentro da venue."""
        query = db.session.query(ReservaCategory).filter(
            ReservaCategory.source_id == int(source_id),
            ReservaCategory.deleted_at.is_(None),
        )
        if category_id is not None:
            return query.filter(ReservaCategory.id == int(category_id)).first()
        if category_name:
            return query.filter(func.lower(ReservaCategory.name) == category_name.strip().lower()).first()
        return None

    @staticmethod
    def _effective_checkout(
        category: ReservaCategory,
        check_in: date,
        requested_check_out: date | None,
    ) -> tuple[date | None, date]:
        """Normaliza checkout conforme a regra da categoria."""
        if getattr(category, "single_day_only", False):
            return None, check_in
        check_out = requested_check_out or (check_in + timedelta(days=1))
        if check_out == check_in:
            check_out = check_in + timedelta(days=1)
        return check_out, check_out

    @staticmethod
    def _day_type(day: date) -> str:
        """Classifica a data para transparência da cotação."""
        if CalendarService.eh_feriado(day):
            return "holiday"
        if day.weekday() >= 5:
            return "weekend"
        return "weekday"
