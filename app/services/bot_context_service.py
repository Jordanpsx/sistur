# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
BotContextService — agregador de contexto dinâmico para o AI Bot (n8n/Gemini).

Design constraints (Antigravity Rule #2 + compatibilidade com Cython):
- SEM imports Flask (sem request, session, current_app, g).
- Recebe parâmetros explícitos; nunca acessa o contexto HTTP.
- Chama AuditService em toda mutação (Antigravity Rule #1).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from app.core.audit import AuditService
from app.extensions import db
from app.models.bot_intelligence import BotIntelligence
from app.services.base import BaseService

logger = logging.getLogger(__name__)

# Categorias suportadas. Novas categorias podem ser adicionadas sem alterar código.
CATEGORIAS_VALIDAS = {"reserva", "gastronomia", "vinhedo", "geral"}


class BotContextService(BaseService):
    """Serviço de contexto para o módulo de integração de AI Bot.

    Responsabilidades:
    - Leitura/escrita do contexto estático (BotIntelligence).
    - Agregação de dados em tempo real das tabelas de domínio.
    - Auditoria de toda mutação via AuditService.
    """

    # ------------------------------------------------------------------
    # LEITURA — Contexto Completo (estático + dados em tempo real)
    # ------------------------------------------------------------------

    @staticmethod
    def obter_contexto(category: str) -> dict[str, Any]:
        """Retorna o contexto completo para uma categoria, incluindo dados em tempo real.

        Consolida:
        - Identidade e regras de negócio da tabela sistur_bot_intelligence.
        - Dados dinâmicos das tabelas de domínio relevantes para a categoria.

        Args:
            category: Identificador da categoria ('reserva', 'vinhedo', 'gastronomia', 'geral').

        Returns:
            Dicionário com ``category``, ``bot_identity``, ``rules`` e ``live_info``.

        Raises:
            ValueError: Se a categoria for inválida.
            ValueError: Se não existir registro para a categoria.
        """
        if category not in CATEGORIAS_VALIDAS:
            raise ValueError(
                f"Categoria inválida: '{category}'. "
                f"Valores aceitos: {sorted(CATEGORIAS_VALIDAS)}."
            )

        registro = (
            db.session.query(BotIntelligence)
            .filter_by(category=category)
            .first()
        )
        if registro is None:
            raise ValueError(
                f"Contexto não encontrado para a categoria '{category}'. "
                "Configure-o em /admin/configuracoes/bot."
            )

        # Desserializa identity_json com fallback seguro
        identity: dict[str, Any] = {}
        if registro.identity_json:
            try:
                identity = json.loads(registro.identity_json)
            except json.JSONDecodeError:
                logger.warning("identity_json inválido para categoria '%s'.", category)

        live_info = BotContextService._coletar_dados_tempo_real(category)

        return {
            "category": category,
            "bot_identity": identity,
            "rules": registro.business_rules_text or "",
            "live_info": live_info,
        }

    @staticmethod
    def _coletar_dados_tempo_real(category: str) -> dict[str, Any]:
        """Agrega dados dinâmicos das tabelas de domínio conforme a categoria.

        Cada categoria consulta tabelas distintas:
        - 'reserva'     → fontes ativas, categorias e itens de reserva.
        - 'vinhedo'     → itens de reserva com slug de vinho + estoque ativo.
        - 'gastronomia' → produtos de estoque vinculados a receitas ativas.
        - 'geral'       → configurações de branding da empresa.

        Args:
            category: Identificador da categoria do bot.

        Returns:
            Dicionário com dados em tempo real relevantes para a categoria.
            Retorna dict vazio se os dados não estiverem disponíveis.
        """
        try:
            if category == "reserva":
                return BotContextService._live_reserva()
            if category == "vinhedo":
                return BotContextService._live_vinhedo()
            if category == "gastronomia":
                return BotContextService._live_gastronomia()
            if category == "geral":
                return BotContextService._live_geral()
        except Exception:
            logger.exception(
                "Erro ao coletar dados em tempo real para categoria '%s'.", category
            )
        return {}

    @staticmethod
    def _live_reserva() -> dict[str, Any]:
        """Retorna fontes de reserva ativas e suas categorias/itens disponíveis.

        Returns:
            Dicionário com lista de fontes ativas, cada uma com suas categorias
            e itens (nome, preço, tipo de cobrança).
        """
        from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource

        fontes = (
            db.session.query(ReservaSource)
            .filter(
                ReservaSource.is_active.is_(True),
                ReservaSource.deleted_at.is_(None),
            )
            .all()
        )

        resultado: list[dict[str, Any]] = []
        for fonte in fontes:
            categorias_data: list[dict[str, Any]] = []
            for cat in fonte.categories:
                if cat.deleted_at is not None:
                    continue
                itens_data: list[dict[str, Any]] = []
                for item in cat.items:
                    if item.deleted_at is not None:
                        continue
                    itens_data.append({
                        "id": item.id,
                        "name": item.name,
                        "price": float(item.price) if item.price is not None else None,
                        "billing_type": item.billing_type.value if item.billing_type else None,
                        "requires_deposit": item.requires_deposit,
                    })
                categorias_data.append({
                    "id": cat.id,
                    "name": cat.name,
                    "items": itens_data,
                })
            resultado.append({
                "source_id": fonte.id,
                "source_name": fonte.name,
                "categories": categorias_data,
            })

        return {"active_sources": resultado}

    @staticmethod
    def _live_vinhedo() -> dict[str, Any]:
        """Retorna itens de reserva com slug de vinho e lotes de estoque de vinhos ativos.

        Busca itens cujo ``internal_slug`` contém 'vinho' ou 'syrah' ou 'tour',
        complementados por lotes de estoque (produtos com categoria 'Vinho' ou 'Bebida').

        Returns:
            Dicionário com listas de tours disponíveis e vinhos em estoque.
        """
        from app.models.estoque import LoteEstoque, Produto, StatusLote
        from app.models.reservas import ReservaItem

        # Itens de reserva de tour/vinho
        tour_items = (
            db.session.query(ReservaItem)
            .filter(
                ReservaItem.deleted_at.is_(None),
                db.or_(
                    ReservaItem.internal_slug.ilike("%vinho%"),
                    ReservaItem.internal_slug.ilike("%tour%"),
                    ReservaItem.name.ilike("%vinho%"),
                    ReservaItem.name.ilike("%tour%"),
                ),
            )
            .all()
        )

        tours: list[dict[str, Any]] = [
            {
                "id": item.id,
                "name": item.name,
                "price": float(item.price) if item.price is not None else None,
                "billing_type": item.billing_type.value if item.billing_type else None,
            }
            for item in tour_items
        ]

        # Lotes de estoque de vinhos/bebidas em status ativo
        lotes = (
            db.session.query(LoteEstoque)
            .join(Produto, LoteEstoque.produto_id == Produto.id)
            .filter(
                LoteEstoque.status == StatusLote.ativo,
                LoteEstoque.quantidade_atual > 0,
                db.or_(
                    Produto.nome.ilike("%vinho%"),
                    Produto.nome.ilike("%syrah%"),
                    Produto.nome.ilike("%cabernet%"),
                    Produto.nome.ilike("%merlot%"),
                    Produto.nome.ilike("%chardonnay%"),
                ),
            )
            .all()
        )

        vinhos: list[dict[str, Any]] = [
            {
                "produto_id": lote.produto_id,
                "nome": lote.produto.nome if lote.produto else None,
                "stock_status": "active",
                "quantidade": lote.quantidade_atual,
            }
            for lote in lotes
        ]

        return {"tours_available": tours, "wine_stock": vinhos}

    @staticmethod
    def _live_gastronomia() -> dict[str, Any]:
        """Retorna produtos de estoque vinculados a receitas ativas.

        Returns:
            Dicionário com lista de receitas disponíveis, cada uma com seus
            ingredientes e custo estimado.
        """
        from app.models.estoque import Receita

        receitas = (
            db.session.query(Receita)
            .filter(Receita.ativo.is_(True))
            .all()
        )

        cardapio: list[dict[str, Any]] = []
        for receita in receitas:
            ingredientes: list[str] = []
            for ing in receita.ingredientes:
                if ing.produto:
                    ingredientes.append(ing.produto.nome)
            cardapio.append({
                "id": receita.id,
                "nome": receita.nome,
                "ingredientes": ingredientes,
                "custo_estimado": (
                    float(receita.custo_total) if hasattr(receita, "custo_total") and receita.custo_total else None
                ),
            })

        return {"cardapio": cardapio}

    @staticmethod
    def _live_geral() -> dict[str, Any]:
        """Retorna configurações de branding e totais gerais do sistema.

        Returns:
            Dicionário com nome da empresa, logo, e contagem de colaboradores ativos.
        """
        from app.models.funcionario import Funcionario
        from app.services.configuracao_service import (
            CHAVE_BRANDING_EMPRESA_NOME,
            ConfiguracaoService,
        )

        nome_empresa = ConfiguracaoService.get(CHAVE_BRANDING_EMPRESA_NOME, "")
        total_colaboradores = (
            db.session.query(Funcionario)
            .filter(Funcionario.ativo.is_(True))
            .count()
        )

        return {
            "empresa": nome_empresa,
            "total_colaboradores_ativos": total_colaboradores,
        }

    # ------------------------------------------------------------------
    # ESCRITA — Criar / Atualizar contexto
    # ------------------------------------------------------------------

    @staticmethod
    def upsert(
        category: str,
        identity_json: str | None,
        business_rules_text: str | None,
        *,
        ator_id: int | None = None,
    ) -> BotIntelligence:
        """Cria ou atualiza o contexto de bot para uma categoria.

        Se já existir um registro para a categoria, ele é atualizado;
        caso contrário, um novo registro é inserido.

        Args:
            category: Identificador da categoria (deve estar em CATEGORIAS_VALIDAS).
            identity_json: String JSON com a personalidade do bot. None mantém o valor atual.
            business_rules_text: Texto livre com as regras de negócio. None mantém o valor atual.
            ator_id: ID do funcionário que realizou a alteração (para auditoria).

        Returns:
            Instância de BotIntelligence persistida no banco de dados.

        Raises:
            ValueError: Se a categoria for inválida.
            ValueError: Se ``identity_json`` não for JSON válido.
        """
        if category not in CATEGORIAS_VALIDAS:
            raise ValueError(
                f"Categoria inválida: '{category}'. "
                f"Valores aceitos: {sorted(CATEGORIAS_VALIDAS)}."
            )

        if identity_json is not None:
            try:
                json.loads(identity_json)
            except json.JSONDecodeError as exc:
                raise ValueError(f"identity_json inválido: {exc}") from exc

        registro = (
            db.session.query(BotIntelligence)
            .filter_by(category=category)
            .first()
        )

        if registro is None:
            # Criação
            registro = BotIntelligence(
                category=category,
                identity_json=identity_json,
                business_rules_text=business_rules_text,
                last_updated=datetime.now(timezone.utc),
            )
            db.session.add(registro)
            db.session.flush()

            new_state = BaseService._snapshot(registro, ["id", "category", "last_updated"])
            AuditService.log_create(
                "bot_intelligence",
                registro.id,
                new_state,
                actor_id=ator_id,
            )
        else:
            # Atualização
            previous_state = BaseService._snapshot(
                registro, ["id", "category", "identity_json", "business_rules_text", "last_updated"]
            )

            if identity_json is not None:
                registro.identity_json = identity_json
            if business_rules_text is not None:
                registro.business_rules_text = business_rules_text
            registro.last_updated = datetime.now(timezone.utc)

            new_state = BaseService._snapshot(
                registro, ["id", "category", "identity_json", "business_rules_text", "last_updated"]
            )
            AuditService.log_update(
                "bot_intelligence",
                registro.id,
                previous_state,
                new_state,
                actor_id=ator_id,
            )

        db.session.commit()
        return registro

    @staticmethod
    def listar_todos() -> list[BotIntelligence]:
        """Retorna todos os registros de contexto de bot, ordenados por categoria.

        Returns:
            Lista de BotIntelligence ordenada alfabeticamente pela categoria.
        """
        return (
            db.session.query(BotIntelligence)
            .order_by(BotIntelligence.category)
            .all()
        )
