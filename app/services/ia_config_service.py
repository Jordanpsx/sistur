# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""IAConfigService — modelos liberados, multiplicadores e cota diária por função.

Responde ao que o `LLMService` e a rota do chat precisam saber a cada chamada:

1. Quais modelos este operador pode escolher? (`modelos_permitidos_para`)
2. O modelo que ele pediu é permitido? (`validar_modelo`)
3. Ele ainda tem cota hoje? (`verificar_limite`)
4. Quanto esta chamada consumiu de cota? (`tokens_ponderados`)

Decisões que valem registro:

- **Cota única por função, com multiplicador por modelo.** Um teto separado
  por modelo seria burlável: esgota-se a cota do modelo barato, troca-se para
  o caro e ganha-se orçamento novo. Com cota única, trocar de modelo nunca
  devolve crédito gasto — só muda a velocidade de queima.
- **Validação do modelo é server-side, sempre.** O seletor no chat manda o
  modelo escolhido pelo cliente; confiar nele deixaria qualquer operador pedir
  o modelo mais caro por requisição forjada.
- **Consumo congelado na gravação.** Multiplicador muda; o histórico precisa
  continuar dizendo o que a chamada consumiu quando aconteceu.
- **Modelo sem multiplicador não bloqueia.** Usa 1.00 (consumo de face) — a
  tela sinaliza os que faltam. Travar o assistente por uma linha de
  configuração ausente seria pior que medir de menos.

Sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any

from app.core.audit import AuditService
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_config import IAModelMultiplier, IARoleConfig
from app.models.ia_usage_log import IAUsageLog
from app.models.role import Role
from app.services.base import BaseService

_MULT_AUDIT_FIELDS = ["id", "modelo", "multiplicador", "ativo"]
_ROLE_AUDIT_FIELDS = ["id", "role_id", "modelos_permitidos", "limite_diario_tokens"]

# Modelo sem linha cadastrada consome de face.
MULTIPLICADOR_PADRAO = Decimal("1.00")


class LimiteDiarioExcedidoError(ValueError):
    """Operador atingiu a cota diária de tokens da sua função."""


class ModeloNaoPermitidoError(ValueError):
    """Operador pediu um modelo que a função dele não libera."""


class IAConfigService(BaseService):
    """Modelos liberados, multiplicadores de consumo e cota diária por função."""

    # ------------------------------------------------------------------
    # Multiplicadores
    # ------------------------------------------------------------------

    @staticmethod
    def listar_multiplicadores(*, apenas_ativos: bool = False) -> list[IAModelMultiplier]:
        """Lista os multiplicadores cadastrados, ordenados por nome de modelo."""
        query = db.session.query(IAModelMultiplier)
        if apenas_ativos:
            query = query.filter_by(ativo=True)
        return query.order_by(IAModelMultiplier.modelo).all()

    @classmethod
    def definir_multiplicador(
        cls,
        *,
        modelo: str,
        multiplicador: Any,
        ativo: bool = True,
        ator_id: int | None = None,
    ) -> IAModelMultiplier:
        """Cria ou atualiza o multiplicador de um modelo (upsert por `modelo`).

        Args:
            modelo: Identificador do modelo (ex.: ``gpt-4o-mini``).
            multiplicador: Quantos tokens de cota cada token real consome.
            ativo: Se o modelo aparece nos seletores.
            ator_id: Operador responsável, para o log de auditoria.

        Returns:
            O `IAModelMultiplier` persistido.

        Raises:
            ValueError: `modelo` vazio, ou multiplicador não numérico/não positivo.
        """
        BaseService._require(modelo, "modelo")
        modelo_limpo = modelo.strip()
        valor = cls._multiplicador_decimal(multiplicador)

        registro = (
            db.session.query(IAModelMultiplier).filter_by(modelo=modelo_limpo).first()
        )
        if registro is None:
            registro = IAModelMultiplier(
                modelo=modelo_limpo, multiplicador=valor, ativo=bool(ativo)
            )
            db.session.add(registro)
            db.session.flush()
            AuditService.log_create(
                "ia_config",
                entity_id=registro.id,
                new_state=BaseService._snapshot(registro, _MULT_AUDIT_FIELDS),
                actor_id=ator_id,
            )
        else:
            anterior = BaseService._snapshot(registro, _MULT_AUDIT_FIELDS)
            registro.multiplicador = valor
            registro.ativo = bool(ativo)
            db.session.flush()
            AuditService.log_update(
                "ia_config",
                entity_id=registro.id,
                previous_state=anterior,
                new_state=BaseService._snapshot(registro, _MULT_AUDIT_FIELDS),
                actor_id=ator_id,
            )

        db.session.commit()
        return registro

    @classmethod
    def remover_multiplicador(cls, *, modelo: str, ator_id: int | None = None) -> None:
        """Remove o multiplicador de um modelo (idempotente)."""
        registro = (
            db.session.query(IAModelMultiplier)
            .filter_by(modelo=(modelo or "").strip())
            .first()
        )
        if not registro:
            return

        AuditService.log_delete(
            "ia_config",
            entity_id=registro.id,
            previous_state=BaseService._snapshot(registro, _MULT_AUDIT_FIELDS),
            actor_id=ator_id,
        )
        db.session.delete(registro)
        db.session.commit()

    @staticmethod
    def multiplicador_de(modelo: str) -> Decimal:
        """Retorna o multiplicador de um modelo, ou 1.00 se não cadastrado."""
        registro = db.session.query(IAModelMultiplier).filter_by(modelo=modelo).first()
        if not registro:
            return MULTIPLICADOR_PADRAO
        return Decimal(registro.multiplicador)

    @classmethod
    def tokens_ponderados(cls, modelo: str, total_tokens: int) -> Decimal:
        """Converte tokens reais em consumo de cota para o modelo informado.

        Args:
            modelo: Modelo usado na chamada.
            total_tokens: Tokens reais consumidos (entrada + saída).

        Returns:
            Consumo de cota, com duas casas decimais de precisão.
        """
        return Decimal(total_tokens or 0) * cls.multiplicador_de(modelo)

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
        modelos_permitidos: list[str] | None = None,
        limite_diario_tokens: Any = None,
        ator_id: int | None = None,
    ) -> IARoleConfig:
        """Define modelos liberados e cota diária de uma função (upsert).

        Args:
            role_id: Função alvo.
            modelos_permitidos: Ids de modelo que a função pode escolher. O
                primeiro é o padrão da função. Vazio = só o padrão global.
            limite_diario_tokens: Cota diária em tokens ponderados por
                operador. Vazio/None = sem cota.
            ator_id: Operador responsável, para o log de auditoria.

        Returns:
            O `IARoleConfig` persistido.

        Raises:
            ValueError: Função não encontrada, ou cota negativa/não numérica.
        """
        role = db.session.get(Role, int(role_id))
        if not role:
            raise ValueError("Função não encontrada.")

        modelos = cls._normalizar_modelos(modelos_permitidos)
        limite = cls._limite_inteiro(limite_diario_tokens)

        config = db.session.query(IARoleConfig).filter_by(role_id=role.id).first()
        if config is None:
            config = IARoleConfig(
                role_id=role.id,
                modelos_permitidos=modelos,
                limite_diario_tokens=limite,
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
            config.modelos_permitidos = modelos
            config.limite_diario_tokens = limite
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
    # Consultas usadas pelo chat e pelo LLMService
    # ------------------------------------------------------------------

    @staticmethod
    def _config_do_funcionario(funcionario_id: int | None) -> IARoleConfig | None:
        """Carrega a política da função do operador, ou None."""
        if not funcionario_id:
            return None
        funcionario = db.session.get(Funcionario, int(funcionario_id))
        if not funcionario or not funcionario.role_id:
            return None
        return db.session.query(IARoleConfig).filter_by(role_id=funcionario.role_id).first()

    @classmethod
    def modelos_permitidos_para(cls, funcionario_id: int | None) -> list[str]:
        """Lista os modelos que o operador pode escolher no chat.

        Returns:
            Lista de ids. Vazia significa "só o padrão global do sistema" —
            o operador não escolhe modelo.
        """
        config = cls._config_do_funcionario(funcionario_id)
        if not config or not config.modelos_permitidos:
            return []
        return [str(m) for m in config.modelos_permitidos]

    @classmethod
    def modelo_padrao_para(cls, funcionario_id: int | None) -> str | None:
        """Retorna o primeiro modelo permitido da função, ou None."""
        permitidos = cls.modelos_permitidos_para(funcionario_id)
        return permitidos[0] if permitidos else None

    @classmethod
    def validar_modelo(cls, funcionario_id: int | None, modelo: str | None) -> str | None:
        """Valida, no servidor, um modelo escolhido pelo cliente.

        O seletor do chat envia o modelo escolhido; confiar nesse valor
        deixaria qualquer operador pedir o modelo mais caro por requisição
        forjada. Aqui ele é conferido contra a lista da função.

        Args:
            funcionario_id: Operador da chamada.
            modelo: Modelo pedido. None/vazio devolve None (usa o padrão).

        Returns:
            O modelo validado, ou None para deixar a resolução padrão agir.

        Raises:
            ModeloNaoPermitidoError: Se o modelo não estiver liberado à função.
        """
        pedido = (modelo or "").strip()
        if not pedido:
            return None

        permitidos = cls.modelos_permitidos_para(funcionario_id)
        if pedido not in permitidos:
            raise ModeloNaoPermitidoError(
                f"O modelo '{pedido}' não está liberado para a sua função."
            )
        return pedido

    @classmethod
    def limite_diario_de(cls, funcionario_id: int | None) -> int | None:
        """Retorna a cota diária de tokens ponderados da função, ou None."""
        config = cls._config_do_funcionario(funcionario_id)
        if not config or config.limite_diario_tokens is None:
            return None
        return int(config.limite_diario_tokens)

    @staticmethod
    def consumo_do_dia(funcionario_id: int, *, dia: date | None = None) -> Decimal:
        """Soma os tokens ponderados já consumidos pelo operador no dia (UTC).

        Args:
            funcionario_id: Operador.
            dia: Dia a considerar. None usa hoje em UTC.

        Returns:
            Total de tokens ponderados consumidos no dia.
        """
        alvo = dia or datetime.now(timezone.utc).date()
        inicio = datetime.combine(alvo, time.min, tzinfo=timezone.utc)
        fim = datetime.combine(alvo, time.max, tzinfo=timezone.utc)

        total = (
            db.session.query(
                db.func.coalesce(db.func.sum(IAUsageLog.tokens_ponderados), 0)
            )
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
        """Bloqueia a chamada se o operador já esgotou a cota diária.

        Verificado **antes** de chamar a API — uma chamada que começaria acima
        da cota não deve ser feita.

        Args:
            funcionario_id: Operador. None (sistema) nunca é limitado.

        Raises:
            LimiteDiarioExcedidoError: Se o consumo do dia já alcançou a cota.
        """
        limite = cls.limite_diario_de(funcionario_id)
        if limite is None:
            return

        consumo = cls.consumo_do_dia(int(funcionario_id))
        if consumo >= limite:
            raise LimiteDiarioExcedidoError(
                f"Cota diária de IA esgotada ({consumo:.0f} de {limite} tokens). "
                "O acesso volta automaticamente amanhã, ou fale com um administrador "
                "para ajustar a cota da sua função."
            )

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    @staticmethod
    def _multiplicador_decimal(valor: Any) -> Decimal:
        """Converte e valida um multiplicador informado na tela."""
        try:
            convertido = Decimal(str(valor).replace(",", ".").strip())
        except Exception as exc:
            raise ValueError("multiplicador deve ser um número.") from exc
        if convertido <= 0:
            raise ValueError("multiplicador deve ser maior que zero.")
        return convertido

    @staticmethod
    def _limite_inteiro(valor: Any) -> int | None:
        """Converte e valida a cota diária; vazio vira None (sem cota)."""
        if valor is None or str(valor).strip() == "":
            return None
        try:
            convertido = int(str(valor).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("limite_diario_tokens deve ser um número inteiro.") from exc
        if convertido < 0:
            raise ValueError("limite_diario_tokens não pode ser negativo.")
        return convertido

    @staticmethod
    def _normalizar_modelos(modelos: list[str] | None) -> list[str]:
        """Limpa a lista de modelos preservando a ordem (o 1º é o padrão)."""
        if not modelos:
            return []
        vistos: set[str] = set()
        limpos: list[str] = []
        for modelo in modelos:
            nome = str(modelo or "").strip()
            if nome and nome not in vistos:
                vistos.add(nome)
                limpos.append(nome)
        return limpos
