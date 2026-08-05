# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""IAConfigService — preço por modelo, política por função e teto de gasto.

Responde a três perguntas que o `LLMService` precisa fazer a cada chamada:

1. Qual modelo este operador deve usar? (`modelo_para_funcionario`)
2. Ele ainda tem orçamento hoje? (`verificar_limite`)
3. Quanto esta chamada custou? (`custo_estimado`)

Decisões que valem registro:

- **Custo congelado na gravação.** `IAUsageLog.custo_estimado` é calculado no
  momento da chamada e nunca recalculado. Preço de modelo muda; o histórico
  precisa continuar dizendo o que a chamada custou de fato quando aconteceu.
- **Limite por pessoa, não por função.** Duas pessoas na mesma função têm cada
  uma seu orçamento diário. Um teto compartilhado faria o primeiro operador do
  dia consumir a franquia dos colegas.
- **Modelo sem preço não bloqueia o uso.** Se não há `IAModelPrice` para o
  modelo, o custo vai NULL e o teto não é aplicável àquela chamada — errar para
  o lado de deixar a operação seguir é preferível a travar o assistente inteiro
  por uma linha de configuração faltando. A tela sinaliza esses modelos.

Sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any

from app.core.audit import AuditService
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_config import IAModelPrice, IARoleConfig
from app.models.ia_usage_log import IAUsageLog
from app.models.role import Role
from app.services.base import BaseService

_PRECO_AUDIT_FIELDS = [
    "id",
    "modelo",
    "preco_input_por_milhao",
    "preco_output_por_milhao",
    "ativo",
]
_ROLE_AUDIT_FIELDS = ["id", "role_id", "modelo", "limite_diario_brl"]

_UM_MILHAO = Decimal("1000000")


class LimiteDiarioExcedidoError(ValueError):
    """Operador atingiu o teto de gasto diário da sua função.

    Subclasse de ValueError para casar com o tratamento de erro já existente
    nas rotas, mas identificável para devolver uma mensagem específica.
    """


class IAConfigService(BaseService):
    """Configuração comercial da IA: preço, modelo e limite por função."""

    # ------------------------------------------------------------------
    # Tabela de preço
    # ------------------------------------------------------------------

    @staticmethod
    def listar_precos(*, apenas_ativos: bool = False) -> list[IAModelPrice]:
        """Lista os preços cadastrados, ordenados por nome de modelo.

        Args:
            apenas_ativos: Quando True, omite modelos desativados.

        Returns:
            Lista de `IAModelPrice`.
        """
        query = db.session.query(IAModelPrice)
        if apenas_ativos:
            query = query.filter_by(ativo=True)
        return query.order_by(IAModelPrice.modelo).all()

    @classmethod
    def definir_preco(
        cls,
        *,
        modelo: str,
        preco_input_por_milhao: Any,
        preco_output_por_milhao: Any,
        ativo: bool = True,
        ator_id: int | None = None,
    ) -> IAModelPrice:
        """Cria ou atualiza o preço de um modelo (upsert por `modelo`).

        Args:
            modelo: Identificador do modelo (ex.: ``gpt-4o-mini``).
            preco_input_por_milhao: R$ por 1M de tokens de entrada.
            preco_output_por_milhao: R$ por 1M de tokens de saída.
            ativo: Se o modelo aparece nos seletores.
            ator_id: Operador responsável, para o log de auditoria.

        Returns:
            A `IAModelPrice` persistida.

        Raises:
            ValueError: `modelo` vazio ou preço negativo/não numérico.
        """
        BaseService._require(modelo, "modelo")
        modelo_limpo = modelo.strip()

        entrada = cls._preco_decimal(preco_input_por_milhao, "preco_input_por_milhao")
        saida = cls._preco_decimal(preco_output_por_milhao, "preco_output_por_milhao")

        preco = db.session.query(IAModelPrice).filter_by(modelo=modelo_limpo).first()
        if preco is None:
            preco = IAModelPrice(
                modelo=modelo_limpo,
                preco_input_por_milhao=entrada,
                preco_output_por_milhao=saida,
                ativo=bool(ativo),
            )
            db.session.add(preco)
            db.session.flush()
            AuditService.log_create(
                "ia_config",
                entity_id=preco.id,
                new_state=BaseService._snapshot(preco, _PRECO_AUDIT_FIELDS),
                actor_id=ator_id,
            )
        else:
            anterior = BaseService._snapshot(preco, _PRECO_AUDIT_FIELDS)
            preco.preco_input_por_milhao = entrada
            preco.preco_output_por_milhao = saida
            preco.ativo = bool(ativo)
            db.session.flush()
            AuditService.log_update(
                "ia_config",
                entity_id=preco.id,
                previous_state=anterior,
                new_state=BaseService._snapshot(preco, _PRECO_AUDIT_FIELDS),
                actor_id=ator_id,
            )

        db.session.commit()
        return preco

    @classmethod
    def remover_preco(cls, *, modelo: str, ator_id: int | None = None) -> None:
        """Remove a linha de preço de um modelo (idempotente).

        Args:
            modelo: Identificador do modelo.
            ator_id: Operador responsável, para o log de auditoria.
        """
        preco = db.session.query(IAModelPrice).filter_by(modelo=(modelo or "").strip()).first()
        if not preco:
            return

        AuditService.log_delete(
            "ia_config",
            entity_id=preco.id,
            previous_state=BaseService._snapshot(preco, _PRECO_AUDIT_FIELDS),
            actor_id=ator_id,
        )
        db.session.delete(preco)
        db.session.commit()

    # ------------------------------------------------------------------
    # Política por função
    # ------------------------------------------------------------------

    @staticmethod
    def listar_config_roles() -> list[IARoleConfig]:
        """Lista as políticas por função cadastradas."""
        return (
            db.session.query(IARoleConfig)
            .join(Role, Role.id == IARoleConfig.role_id)
            .order_by(Role.nome)
            .all()
        )

    @classmethod
    def definir_config_role(
        cls,
        *,
        role_id: int,
        modelo: str | None = None,
        limite_diario_brl: Any = None,
        ator_id: int | None = None,
    ) -> IARoleConfig:
        """Define modelo e teto diário de uma função (upsert por `role_id`).

        Args:
            role_id: Função alvo.
            modelo: Modelo a usar. Vazio/None herda o padrão global.
            limite_diario_brl: Teto em R$ por operador/dia. Vazio/None = sem teto.
            ator_id: Operador responsável, para o log de auditoria.

        Returns:
            A `IARoleConfig` persistida.

        Raises:
            ValueError: Função não encontrada ou limite negativo/não numérico.
        """
        role = db.session.get(Role, int(role_id))
        if not role:
            raise ValueError("Função não encontrada.")

        modelo_limpo = (modelo or "").strip() or None
        limite = cls._limite_decimal(limite_diario_brl)

        config = db.session.query(IARoleConfig).filter_by(role_id=role.id).first()
        if config is None:
            config = IARoleConfig(
                role_id=role.id, modelo=modelo_limpo, limite_diario_brl=limite
            )
            db.session.add(config)
            db.session.flush()
            AuditService.log_create(
                "ia_config",
                entity_id=config.id,
                new_state=BaseService._snapshot(config, _ROLE_AUDIT_FIELDS),
                actor_id=ator_id,
            )
        else:
            anterior = BaseService._snapshot(config, _ROLE_AUDIT_FIELDS)
            config.modelo = modelo_limpo
            config.limite_diario_brl = limite
            db.session.flush()
            AuditService.log_update(
                "ia_config",
                entity_id=config.id,
                previous_state=anterior,
                new_state=BaseService._snapshot(config, _ROLE_AUDIT_FIELDS),
                actor_id=ator_id,
            )

        db.session.commit()
        return config

    # ------------------------------------------------------------------
    # Consultas usadas pelo LLMService
    # ------------------------------------------------------------------

    @staticmethod
    def modelo_para_funcionario(funcionario_id: int | None) -> str | None:
        """Retorna o modelo configurado para a função do operador.

        Args:
            funcionario_id: Operador da chamada. None (operação de sistema)
                não tem função e portanto herda o padrão global.

        Returns:
            Identificador do modelo, ou None para herdar o padrão global.
        """
        if not funcionario_id:
            return None

        funcionario = db.session.get(Funcionario, int(funcionario_id))
        if not funcionario or not funcionario.role_id:
            return None

        config = (
            db.session.query(IARoleConfig).filter_by(role_id=funcionario.role_id).first()
        )
        if not config or not config.modelo:
            return None
        return config.modelo

    @staticmethod
    def limite_diario_de(funcionario_id: int | None) -> Decimal | None:
        """Retorna o teto diário em R$ da função do operador, ou None se não houver."""
        if not funcionario_id:
            return None

        funcionario = db.session.get(Funcionario, int(funcionario_id))
        if not funcionario or not funcionario.role_id:
            return None

        config = (
            db.session.query(IARoleConfig).filter_by(role_id=funcionario.role_id).first()
        )
        if not config or config.limite_diario_brl is None:
            return None
        return Decimal(config.limite_diario_brl)

    @staticmethod
    def gasto_do_dia(funcionario_id: int, *, dia: date | None = None) -> Decimal:
        """Soma o custo estimado já gasto pelo operador no dia (UTC).

        Chamadas sem preço cadastrado entram como zero — não há valor
        monetário conhecido para somar.

        Args:
            funcionario_id: Operador.
            dia: Dia a considerar. None usa hoje em UTC.

        Returns:
            Total gasto em R$ no dia.
        """
        alvo = dia or datetime.now(timezone.utc).date()
        inicio = datetime.combine(alvo, time.min, tzinfo=timezone.utc)
        fim = datetime.combine(alvo, time.max, tzinfo=timezone.utc)

        total = (
            db.session.query(db.func.coalesce(db.func.sum(IAUsageLog.custo_estimado), 0))
            .filter(
                IAUsageLog.ator_id == funcionario_id,
                IAUsageLog.created_at >= inicio,
                IAUsageLog.created_at <= fim,
            )
            .scalar()
        )
        return Decimal(total or 0)

    @classmethod
    def verificar_limite(cls, funcionario_id: int | None) -> None:
        """Bloqueia a chamada se o operador já estourou o teto diário.

        Verificado **antes** de chamar a API — uma chamada que começaria
        acima do teto não deve ser feita nem cobrada.

        Args:
            funcionario_id: Operador da chamada. None (sistema) nunca é
                limitado: jobs internos não têm função nem orçamento.

        Raises:
            LimiteDiarioExcedidoError: Se o gasto do dia já alcançou o teto.
        """
        limite = cls.limite_diario_de(funcionario_id)
        if limite is None:
            return

        gasto = cls.gasto_do_dia(int(funcionario_id))
        if gasto >= limite:
            raise LimiteDiarioExcedidoError(
                f"Limite diário de IA atingido (R$ {gasto:.2f} de R$ {limite:.2f}). "
                "O acesso volta automaticamente amanhã, ou fale com um administrador "
                "para ajustar o limite da sua função."
            )

    @staticmethod
    def custo_estimado(
        modelo: str, prompt_tokens: int, completion_tokens: int
    ) -> Decimal | None:
        """Calcula o custo em R$ de uma chamada a partir da tabela de preço.

        Args:
            modelo: Modelo usado na chamada.
            prompt_tokens: Tokens de entrada consumidos.
            completion_tokens: Tokens de saída gerados.

        Returns:
            Custo em R$, ou None se o modelo não tiver preço cadastrado.
        """
        preco = db.session.query(IAModelPrice).filter_by(modelo=modelo).first()
        if not preco:
            return None

        entrada = (Decimal(prompt_tokens or 0) / _UM_MILHAO) * Decimal(
            preco.preco_input_por_milhao
        )
        saida = (Decimal(completion_tokens or 0) / _UM_MILHAO) * Decimal(
            preco.preco_output_por_milhao
        )
        return entrada + saida

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    @staticmethod
    def _preco_decimal(valor: Any, campo: str) -> Decimal:
        """Converte e valida um preço informado na tela."""
        try:
            convertido = Decimal(str(valor).replace(",", ".").strip())
        except Exception as exc:
            raise ValueError(f"{campo} deve ser um número.") from exc
        if convertido < 0:
            raise ValueError(f"{campo} não pode ser negativo.")
        return convertido

    @staticmethod
    def _limite_decimal(valor: Any) -> Decimal | None:
        """Converte e valida o teto diário; vazio vira None (sem teto)."""
        if valor is None or str(valor).strip() == "":
            return None
        try:
            convertido = Decimal(str(valor).replace(",", ".").strip())
        except Exception as exc:
            raise ValueError("limite_diario_brl deve ser um número.") from exc
        if convertido < 0:
            raise ValueError("limite_diario_brl não pode ser negativo.")
        return convertido
