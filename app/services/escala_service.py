# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
EscalaService — Calendário mensal de turnos e folgas.

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime

from sqlalchemy import func

from app.core.audit import AuditAction, AuditService
from app.extensions import db
from app.models.escala import EscalaEntrada
from app.models.funcionario import Funcionario
from app.services.base import BaseService

_TURNOS_VALIDOS = {"MANHA", "TARDE", "NOITE", "PLANTAO", "FOLGA"}


class EscalaService(BaseService):
    """Gerencia escalas de turno por funcionário × dia."""

    @staticmethod
    def calendario_mes(
        ano: int,
        mes: int,
        area_id: int | None = None,
        equipe_id: int | None = None,
    ) -> dict:
        """Monta o calendário mensal de escalas.

        Retorna estrutura pronta para o template: lista de funcionários com
        um dict {dia: EscalaEntrada | None} para cada dia do mês.

        Args:
            ano: Ano (ex.: 2026).
            mes: Mês (1–12).
            area_id: Filtra funcionários por área. None = todas.
            equipe_id: Filtra funcionários por equipe. None = todas.

        Returns:
            Dicionário com:
            - dias_no_mes (int)
            - fins_semana (set[int])
            - linhas (list[dict]):
                - funcionario (Funcionario)
                - dias (dict[int, EscalaEntrada | None])
            - totais (dict[str, int]): contagem por turno no mês
        """
        inicio = date(ano, mes, 1)
        dias_no_mes = calendar.monthrange(ano, mes)[1]
        fim = date(ano, mes, dias_no_mes)

        fins_semana = {
            d for d in range(1, dias_no_mes + 1)
            if date(ano, mes, d).weekday() >= 5
        }

        query = db.session.query(Funcionario).filter_by(ativo=True).order_by(Funcionario.nome)

        if area_id:
            query = query.filter(Funcionario.area_id == area_id)

        if equipe_id:
            from app.models.organizacao import EquipeMembro
            membros_ids = db.session.query(EquipeMembro.funcionario_id).filter_by(equipe_id=equipe_id).subquery()
            query = query.filter(Funcionario.id.in_(membros_ids))

        funcionarios = query.all()
        fids = [f.id for f in funcionarios]

        entradas = (
            db.session.query(EscalaEntrada)
            .filter(
                EscalaEntrada.funcionario_id.in_(fids),
                EscalaEntrada.data >= inicio,
                EscalaEntrada.data <= fim,
            )
            .all()
        ) if fids else []

        # lookup: (funcionario_id, dia) → EscalaEntrada
        lookup: dict[tuple[int, int], EscalaEntrada] = {
            (e.funcionario_id, e.data.day): e for e in entradas
        }

        # totais por turno
        totais: dict[str, int] = {t: 0 for t in _TURNOS_VALIDOS}
        for e in entradas:
            totais[e.turno] = totais.get(e.turno, 0) + 1

        linhas = [
            {
                "funcionario": f,
                "dias": {
                    d: lookup.get((f.id, d))
                    for d in range(1, dias_no_mes + 1)
                },
            }
            for f in funcionarios
        ]

        return {
            "dias_no_mes": dias_no_mes,
            "fins_semana": fins_semana,
            "linhas": linhas,
            "totais": totais,
        }

    @staticmethod
    def registrar(
        funcionario_id: int,
        data: date,
        turno: str,
        equipe_id: int | None = None,
        observacao: str | None = None,
        ator_id: int | None = None,
    ) -> EscalaEntrada:
        """Registra ou atualiza a escala de um funcionário em uma data.

        Upsert: se já existir entrada para (funcionario_id, data), atualiza.

        Args:
            funcionario_id: PK do funcionário.
            data: Data da escala.
            turno: Turno — "MANHA" | "TARDE" | "NOITE" | "PLANTAO" | "FOLGA".
            equipe_id: Equipe associada (opcional).
            observacao: Observação livre (opcional).
            ator_id: ID do usuário que realizou a ação (para auditoria).

        Returns:
            EscalaEntrada persistida.

        Raises:
            ValueError: Se turno inválido ou funcionário não encontrado.
        """
        turno = (turno or "").strip().upper()
        if turno not in _TURNOS_VALIDOS:
            raise ValueError(f"Turno '{turno}' inválido. Use: {', '.join(sorted(_TURNOS_VALIDOS))}")

        funcionario = db.session.get(Funcionario, funcionario_id)
        if not funcionario:
            raise ValueError("Funcionário não encontrado.")

        existente = db.session.query(EscalaEntrada).filter_by(
            funcionario_id=funcionario_id, data=data
        ).first()

        if existente:
            snap_before = EscalaService._snapshot(existente, ["funcionario_id", "data", "turno", "equipe_id", "observacao"])
            existente.turno = turno
            existente.equipe_id = equipe_id
            existente.observacao = observacao
            existente.criado_por_id = ator_id
            existente.atualizado_em = datetime.utcnow()
            db.session.flush()
            snap_after = EscalaService._snapshot(existente, ["funcionario_id", "data", "turno", "equipe_id", "observacao"])
            AuditService.log(
                AuditAction.update, "escala",
                entity_id=existente.id,
                previous_state=snap_before,
                new_state=snap_after,
                actor_id=ator_id,
            )
            return existente

        entrada = EscalaEntrada(
            funcionario_id=funcionario_id,
            data=data,
            turno=turno,
            equipe_id=equipe_id,
            observacao=observacao,
            criado_por_id=ator_id,
        )
        db.session.add(entrada)
        db.session.flush()
        snap = EscalaService._snapshot(entrada, ["funcionario_id", "data", "turno", "equipe_id", "observacao"])
        AuditService.log(
            AuditAction.create, "escala",
            entity_id=entrada.id,
            previous_state=None,
            new_state=snap,
            actor_id=ator_id,
        )
        return entrada

    @staticmethod
    def registrar_lote(
        funcionario_ids: list[int],
        datas: list[date],
        turno: str,
        equipe_id: int | None = None,
        observacao: str | None = None,
        ator_id: int | None = None,
    ) -> int:
        """Registra o mesmo turno para múltiplos funcionários e/ou datas.

        Chama `registrar` para cada combinação (funcionario_id, data).

        Args:
            funcionario_ids: Lista de PKs de funcionários.
            datas: Lista de datas.
            turno: Turno a aplicar a todos.
            equipe_id: Equipe associada (opcional).
            observacao: Observação livre (opcional).
            ator_id: ID do usuário que realizou a ação.

        Returns:
            Número de entradas criadas ou atualizadas.
        """
        count = 0
        for fid in funcionario_ids:
            for d in datas:
                EscalaService.registrar(fid, d, turno, equipe_id, observacao, ator_id)
                count += 1
        return count

    @staticmethod
    def remover(
        funcionario_id: int,
        data: date,
        ator_id: int | None = None,
    ) -> None:
        """Remove a entrada de escala de um funcionário em uma data.

        Args:
            funcionario_id: PK do funcionário.
            data: Data a remover.
            ator_id: ID do usuário (auditoria).

        Raises:
            ValueError: Se não existir entrada para (funcionario_id, data).
        """
        entrada = db.session.query(EscalaEntrada).filter_by(
            funcionario_id=funcionario_id, data=data
        ).first()
        if not entrada:
            raise ValueError("Entrada de escala não encontrada.")

        snap = EscalaService._snapshot(entrada, ["funcionario_id", "data", "turno", "equipe_id"])
        eid = entrada.id
        db.session.delete(entrada)
        db.session.flush()
        AuditService.log(
            AuditAction.delete, "escala",
            entity_id=eid,
            previous_state=snap,
            new_state=None,
            actor_id=ator_id,
        )

    @staticmethod
    def funcionarios_de_folga(data: date) -> list[int]:
        """Retorna IDs dos funcionários com FOLGA registrada em uma data.

        Args:
            data: Data a consultar.

        Returns:
            Lista de funcionario_id com turno == 'FOLGA' na data.
        """
        rows = (
            db.session.query(EscalaEntrada.funcionario_id)
            .filter(EscalaEntrada.data == data, EscalaEntrada.turno == "FOLGA")
            .all()
        )
        return [r.funcionario_id for r in rows]

    @staticmethod
    def resumo_turno_mes(funcionario_id: int, ano: int, mes: int) -> dict[str, int]:
        """Conta entradas por turno para um funcionário em um mês.

        Args:
            funcionario_id: PK do funcionário.
            ano: Ano.
            mes: Mês (1–12).

        Returns:
            Dict turno → contagem (ex.: {"MANHA": 15, "FOLGA": 4}).
        """
        inicio = date(ano, mes, 1)
        dias_no_mes = calendar.monthrange(ano, mes)[1]
        fim = date(ano, mes, dias_no_mes)

        rows = (
            db.session.query(EscalaEntrada.turno, func.count(EscalaEntrada.id))
            .filter(
                EscalaEntrada.funcionario_id == funcionario_id,
                EscalaEntrada.data >= inicio,
                EscalaEntrada.data <= fim,
            )
            .group_by(EscalaEntrada.turno)
            .all()
        )
        return {turno: cnt for turno, cnt in rows}
