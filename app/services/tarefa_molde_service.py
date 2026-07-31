# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
TarefaMoldeService — motor de recorrência de tarefas (planning 2.14b).

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com
Cython. Toda mutação chama AuditService.

O motor separa **receita** (`TarefaMolde`) de **registro** (`Tarefa`): cada
período gera uma ocorrência nova, e a ocorrência do período anterior continua
existindo intacta com seu checklist marcado e seus comentários. É o que
satisfaz, de uma vez, "quero uma tarefa nova toda semana" e "quero saber como
foi feita a semana passada" — sem nenhum mecanismo de snapshot.

Ciclo do job noturno (`processar_recorrencias`):
    1. expirar ocorrências cujo período fechou sem conclusão (D30);
    2. garantir que exista a ocorrência do período corrente de cada molde ativo.

A ordem importa: expirar antes de gerar deixa o quadro num estado consistente
mesmo se a geração falhar no meio.
"""

from __future__ import annotations

from datetime import date

from app.core.audit import AuditService
from app.extensions import db
from app.models.tarefa import (
    PeriodoTarefa,
    PrioridadeTarefa,
    StatusTarefa,
    Tarefa,
    TarefaChecklistItem,
    TarefaMolde,
    TarefaMoldeChecklistItem,
)
from app.services.base import BaseService
from app.services.tarefa_service import TarefaService

_AUDIT_MOLDE = [
    "id", "titulo", "prioridade", "modulo", "source_id", "area_id",
    "equipe_id", "pessoal", "periodo_tipo", "data_inicio", "data_fim", "ativo",
]

# Campos que a ocorrência copia da receita. `prazo` fica de fora de propósito:
# é derivado do período (fim da janela), não um valor fixo do molde.
_CAMPOS_RECEITA = [
    "titulo", "descricao", "prioridade", "modulo",
    "source_id", "area_id", "equipe_id",
]


class TarefaMoldeService(BaseService):
    """Cria/edita moldes e materializa as ocorrências de cada período."""

    # ------------------------------------------------------------------
    # CRUD do molde
    # ------------------------------------------------------------------

    @staticmethod
    def criar(
        titulo: str,
        periodo_tipo,
        *,
        descricao: str | None = None,
        prioridade=PrioridadeTarefa.NORMAL,
        modulo: str | None = None,
        source_id: int | None = None,
        area_id: int | None = None,
        equipe_id: int | None = None,
        pessoal: bool = False,
        data_inicio: date | None = None,
        data_fim: date | None = None,
        checklist: list[str] | None = None,
        ator_id: int | None = None,
    ) -> TarefaMolde:
        """Cria a receita de uma rotina recorrente.

        Args:
            titulo: Obrigatório — vira o título de toda ocorrência gerada.
            periodo_tipo: DIA | SEMANA | MES. Obrigatório: sem periodicidade
                não há o que repetir.
            descricao: Texto livre copiado para cada ocorrência.
            prioridade: BAIXA/NORMAL/ALTA/URGENTE (padrão NORMAL).
            modulo, source_id, area_id: Vínculos opcionais, copiados na íntegra.
            equipe_id: Equipe dona da rotina (D34). Incompatível com
                `pessoal=True`.
            pessoal: Rotina pessoal (D35) — as ocorrências herdam `pessoal` e
                `criado_por_id`, então a privacidade do 2.13c vale sem código
                extra.
            data_inicio: Primeiro dia em que a rotina vale. Padrão: hoje.
            data_fim: Último dia (D33). None = recorrência sem fim previsto.
            checklist: Descrições do checklist-modelo, na ordem.
            ator_id: Autor — vira `criado_por_id` do molde e das ocorrências.

        Returns:
            Instância persistida de TarefaMolde.

        Raises:
            ValueError: Título vazio, periodicidade ausente/inválida,
                `pessoal=True` junto de `equipe_id`, ou `data_fim` anterior a
                `data_inicio`.
        """
        BaseService._require(titulo, "titulo")
        periodo = TarefaMoldeService._coagir_periodo(periodo_tipo)

        if pessoal and equipe_id is not None:
            raise ValueError(
                "Rotina pessoal não pode ter equipe — mesma invariante da "
                "tarefa pessoal (2.13b)."
            )

        inicio = data_inicio or date.today()
        if data_fim is not None and data_fim < inicio:
            raise ValueError("A data de fim não pode ser anterior à data de início.")

        molde = TarefaMolde(
            titulo=titulo.strip(),
            descricao=(descricao or "").strip() or None,
            prioridade=prioridade,
            modulo=modulo,
            source_id=source_id,
            area_id=area_id,
            equipe_id=equipe_id,
            pessoal=pessoal,
            periodo_tipo=periodo,
            data_inicio=inicio,
            data_fim=data_fim,
            ativo=True,
            criado_por_id=ator_id,
        )
        db.session.add(molde)
        db.session.flush()

        for ordem, descricao_item in enumerate(checklist or []):
            texto = (descricao_item or "").strip()
            if texto:
                db.session.add(
                    TarefaMoldeChecklistItem(
                        molde_id=molde.id, descricao=texto, ordem=ordem
                    )
                )
        db.session.flush()

        AuditService.log_create(
            "tarefas_molde",
            entity_id=molde.id,
            new_state=BaseService._snapshot(molde, _AUDIT_MOLDE),
            actor_id=ator_id,
        )
        db.session.commit()
        return molde

    @staticmethod
    def atualizar(molde_id: int, dados: dict, ator_id: int | None = None) -> TarefaMolde:
        """Atualiza a receita. Não toca em ocorrência já gerada (D32).

        Passado é registro: alterar a receita muda o que será gerado daqui
        para frente, nunca o que já aconteceu.

        Args:
            molde_id: PK do molde.
            dados: Chaves aceitas: titulo, descricao, prioridade, modulo,
                source_id, area_id, equipe_id, data_fim, ativo. Chave fora
                da whitelist é ignorada em silêncio.
            ator_id: Autor da alteração.

        Returns:
            Instância atualizada.

        Raises:
            ValueError: Molde não encontrado, título esvaziado, `equipe_id` em
                rotina pessoal, ou `data_fim` anterior a `data_inicio`.
        """
        molde = db.session.get(TarefaMolde, molde_id)
        if not molde:
            raise ValueError(f"Molde {molde_id} não encontrado.")

        antes = BaseService._snapshot(molde, _AUDIT_MOLDE)
        permitidos = {
            "titulo", "descricao", "prioridade", "modulo",
            "source_id", "area_id", "equipe_id", "data_fim", "ativo",
        }
        for campo, valor in (dados or {}).items():
            if campo not in permitidos:
                continue
            if campo == "titulo":
                BaseService._require(valor, "titulo")
                valor = valor.strip()
            setattr(molde, campo, valor)

        if molde.pessoal and molde.equipe_id is not None:
            raise ValueError("Rotina pessoal não pode ter equipe.")
        if molde.data_fim is not None and molde.data_fim < molde.data_inicio:
            raise ValueError("A data de fim não pode ser anterior à data de início.")

        db.session.flush()
        AuditService.log_update(
            "tarefas_molde",
            entity_id=molde.id,
            previous_state=antes,
            new_state=BaseService._snapshot(molde, _AUDIT_MOLDE),
            actor_id=ator_id,
        )
        db.session.commit()
        return molde

    @staticmethod
    def encerrar(molde_id: int, ator_id: int | None = None) -> TarefaMolde:
        """Desliga o laço de recorrência (D33) sem apagar o histórico.

        Interruptor manual, independente de `data_fim`: encerrar a rotina hoje
        não deve exigir que o operador invente uma data. As ocorrências já
        geradas continuam intactas.
        """
        return TarefaMoldeService.atualizar(molde_id, {"ativo": False}, ator_id=ator_id)

    @staticmethod
    def definir_checklist(
        molde_id: int, descricoes: list[str], ator_id: int | None = None
    ) -> TarefaMolde:
        """Substitui o checklist-modelo inteiro pela lista informada.

        Substituição em bloco em vez de CRUD item a item: a receita é curta e
        editada de uma vez na tela do molde; reconciliar item a item traria
        complexidade sem ganho. Ocorrências já geradas não são afetadas (D32).
        """
        molde = db.session.get(TarefaMolde, molde_id)
        if not molde:
            raise ValueError(f"Molde {molde_id} não encontrado.")

        antes = [i.descricao for i in molde.checklist_modelo]
        molde.checklist_modelo.clear()
        db.session.flush()

        for ordem, texto in enumerate(descricoes or []):
            limpo = (texto or "").strip()
            if limpo:
                db.session.add(
                    TarefaMoldeChecklistItem(
                        molde_id=molde.id, descricao=limpo, ordem=ordem
                    )
                )
        db.session.flush()

        AuditService.log_update(
            "tarefas_molde",
            entity_id=molde.id,
            previous_state={"checklist_modelo": antes},
            new_state={"checklist_modelo": [d for d in (descricoes or []) if (d or "").strip()]},
            actor_id=ator_id,
        )
        db.session.commit()
        return molde

    @staticmethod
    def sincronizar_do_ocorrencia(tarefa_id: int, ator_id: int | None = None) -> TarefaMolde:
        """Copia os valores da ocorrência para o molde (D32, caminho "e futuras").

        Serve o segundo caminho do diálogo de edição: o usuário editou a tarefa
        desta semana e quer que a mudança valha para as próximas. Só sobe os
        campos de receita — `prazo`, `status` e o checklist marcado são estado
        daquela ocorrência, não da rotina.

        Args:
            tarefa_id: Ocorrência que serve de fonte.
            ator_id: Autor da propagação.

        Returns:
            O molde atualizado.

        Raises:
            ValueError: Tarefa não encontrada ou sem molde associado.
        """
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            raise ValueError(f"Tarefa {tarefa_id} não encontrada.")
        if not tarefa.molde_id:
            raise ValueError("Esta tarefa não veio de uma rotina recorrente.")

        dados = {campo: getattr(tarefa, campo) for campo in _CAMPOS_RECEITA}
        return TarefaMoldeService.atualizar(tarefa.molde_id, dados, ator_id=ator_id)

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------

    @staticmethod
    def listar(apenas_ativos: bool = False, equipe_id: int | None = None) -> list[TarefaMolde]:
        """Lista moldes, mais recentes primeiro."""
        q = db.session.query(TarefaMolde)
        if apenas_ativos:
            q = q.filter(TarefaMolde.ativo.is_(True))
        if equipe_id is not None:
            q = q.filter(TarefaMolde.equipe_id == equipe_id)
        return q.order_by(TarefaMolde.criado_em.desc()).all()

    @staticmethod
    def historico(molde_id: int, limite: int = 12) -> list[Tarefa]:
        """Ocorrências passadas de uma rotina, da mais recente para a mais antiga.

        É o "como foi feito naquela semana": cada item carrega seu próprio
        checklist e seus próprios comentários, congelados.
        """
        return (
            db.session.query(Tarefa)
            .filter(Tarefa.molde_id == molde_id, Tarefa.deleted_at.is_(None))
            .order_by(Tarefa.periodo_referencia.desc())
            .limit(limite)
            .all()
        )

    @staticmethod
    def desempenho(molde_ids: list[int], limite: int = 8) -> dict[int, dict]:
        """Últimas ocorrências de cada rotina, para o streak do painel (2.14e).

        Transforma o histórico de arquivo em sinal: ver `✔ ✔ ✘ ✔` responde
        "esta rotina está pegando?" sem abrir nada. A pergunta que o gestor tem
        não é "o que aconteceu na semana X", é "isto está degradando?".

        **Uma query para todos os moldes** — o painel lista N rotinas e uma
        consulta por rotina seria N+1 na tela mais visitada do módulo.

        A taxa considera só ocorrências **decididas** (concluída ou expirada).
        Uma ocorrência ainda aberta não é falha: o período dela não fechou, e
        contá-la como erro puniria a rotina por existir.

        Args:
            molde_ids: PKs das rotinas.
            limite: Quantas ocorrências recentes trazer por rotina.

        Returns:
            `{molde_id: {"ocorrencias": [...], "concluidas": int, "falhas": int,
            "abertas": int, "taxa": float | None}}`. `ocorrencias` vem da **mais
            antiga para a mais recente** (lida como linha do tempo, esquerda →
            direita); `taxa` é None enquanto nada foi decidido.
        """
        if not molde_ids:
            return {}

        from sqlalchemy.orm import selectinload

        linhas = (
            db.session.query(Tarefa)
            # `checklist_itens` é lazy="select": sem o eager load, montar o
            # `n/m` de cada quadradinho dispararia uma query por ocorrência —
            # o N+1 de volta, um nível abaixo do que esta função evita.
            .options(selectinload(Tarefa.checklist_itens))
            .filter(
                Tarefa.molde_id.in_(molde_ids),
                Tarefa.deleted_at.is_(None),
                Tarefa.periodo_referencia.isnot(None),
            )
            .order_by(Tarefa.molde_id, Tarefa.periodo_referencia.desc())
            .all()
        )

        por_molde: dict[int, list[Tarefa]] = {}
        for t in linhas:
            por_molde.setdefault(t.molde_id, []).append(t)

        resultado: dict[int, dict] = {}
        for molde_id in molde_ids:
            recentes = list(reversed(por_molde.get(molde_id, [])[:limite]))
            ocorrencias = [
                {
                    "tarefa_id": t.id,
                    "periodo_referencia": t.periodo_referencia,
                    "status": t.status.value,
                    "feitos": sum(1 for i in t.checklist_itens if i.concluido),
                    "total": len(t.checklist_itens),
                }
                for t in recentes
            ]
            concluidas = sum(1 for o in ocorrencias if o["status"] == "CONCLUIDA")
            falhas = sum(1 for o in ocorrencias if o["status"] == "EXPIRADA")
            abertas = sum(
                1 for o in ocorrencias if o["status"] in ("ABERTA", "EM_ANDAMENTO")
            )
            decididas = concluidas + falhas
            resultado[molde_id] = {
                "ocorrencias": ocorrencias,
                "concluidas": concluidas,
                "falhas": falhas,
                "abertas": abertas,
                "taxa": (concluidas / decididas) if decididas else None,
            }
        return resultado

    # ------------------------------------------------------------------
    # Motor de recorrência
    # ------------------------------------------------------------------

    @staticmethod
    def gerar_ocorrencia(
        molde_id: int, referencia: date | None = None, ator_id: int | None = None
    ) -> Tarefa | None:
        """Garante que exista a ocorrência do período que contém `referencia`.

        Idempotente: se a ocorrência daquele período já existe, devolve `None`
        sem criar nada. A checagem é feita em query **e** garantida por
        `UniqueConstraint(molde_id, periodo_referencia)` no banco — o job pode
        reexecutar por misfire do APScheduler ou rodar em dois workers.

        A ocorrência nasce com:
            - `periodo_referencia` = início da janela do período;
            - `prazo` = fim da janela (a rotina vence quando o período fecha);
            - `equipe_id` do molde e **nenhum responsável** (D34);
            - `pessoal` e `criado_por_id` do molde (D35);
            - checklist-modelo copiado, todo desmarcado.

        Args:
            molde_id: PK do molde.
            referencia: Data dentro do período desejado. Padrão: hoje.
            ator_id: Ator da auditoria. `None` = job do sistema.

        Returns:
            A Tarefa criada, ou `None` se já existia ou o molde não está
            elegível (inativo, fora da vigência).

        Raises:
            ValueError: Molde não encontrado.
        """
        molde = db.session.get(TarefaMolde, molde_id)
        if not molde:
            raise ValueError(f"Molde {molde_id} não encontrado.")

        alvo = referencia or date.today()
        if not TarefaMoldeService._vigente_em(molde, alvo):
            return None

        inicio, fim, _ = TarefaService.janela_periodo(molde.periodo_tipo.value, alvo)

        # A ocorrência não pode nascer antes de a rotina começar: um molde que
        # começa na quarta não deve gerar tarefa rotulada como a segunda.
        if fim < molde.data_inicio:
            return None

        ja_existe = (
            db.session.query(Tarefa.id)
            .filter(Tarefa.molde_id == molde.id, Tarefa.periodo_referencia == inicio)
            .first()
        )
        if ja_existe:
            return None

        tarefa = Tarefa(
            titulo=molde.titulo,
            descricao=molde.descricao,
            status=StatusTarefa.ABERTA,
            prioridade=molde.prioridade,
            prazo=fim,
            modulo=molde.modulo,
            source_id=molde.source_id,
            area_id=molde.area_id,
            equipe_id=molde.equipe_id,
            pessoal=molde.pessoal,
            periodo_tipo=molde.periodo_tipo,
            periodo_referencia=inicio,
            molde_id=molde.id,
            criado_por_id=molde.criado_por_id,
        )
        db.session.add(tarefa)
        db.session.flush()

        for item in molde.checklist_modelo:
            db.session.add(
                TarefaChecklistItem(
                    tarefa_id=tarefa.id,
                    descricao=item.descricao,
                    concluido=False,
                    ordem=item.ordem,
                )
            )
        db.session.flush()

        AuditService.log_create(
            "tarefas",
            entity_id=tarefa.id,
            new_state={
                "origem": "recorrencia",
                "molde_id": molde.id,
                "titulo": tarefa.titulo,
                "periodo_tipo": molde.periodo_tipo.value,
                "periodo_referencia": inicio.isoformat(),
                "equipe_id": tarefa.equipe_id,
                "pessoal": tarefa.pessoal,
            },
            actor_id=ator_id,
        )
        db.session.commit()
        return tarefa

    @staticmethod
    def expirar_vencidas(hoje: date | None = None, ator_id: int | None = None) -> int:
        """Marca como EXPIRADA a ocorrência cujo período fechou sem conclusão (D30).

        Tira a semana passada do quadro ativo sem apagar o fato de que ela não
        foi feita — o relatório precisa conseguir dizer "falhou na semana X",
        o que um delete impediria.

        Alcança **apenas** tarefas com `molde_id`: expirar tarefa avulsa
        vencida faria trabalho sumir do quadro sem ninguém ter pedido.

        Args:
            hoje: Data de referência. Padrão: hoje.
            ator_id: Ator da auditoria. `None` = job do sistema.

        Returns:
            Quantas ocorrências foram expiradas.
        """
        ref = hoje or date.today()
        candidatas = (
            db.session.query(Tarefa)
            .filter(
                Tarefa.molde_id.isnot(None),
                Tarefa.deleted_at.is_(None),
                Tarefa.status.in_([StatusTarefa.ABERTA, StatusTarefa.EM_ANDAMENTO]),
                Tarefa.periodo_referencia.isnot(None),
                Tarefa.periodo_tipo.isnot(None),
            )
            .all()
        )

        expiradas = 0
        for tarefa in candidatas:
            _, fim, _ = TarefaService.janela_periodo(
                tarefa.periodo_tipo.value, tarefa.periodo_referencia
            )
            if fim >= ref:
                continue  # período ainda aberto — a equipe ainda tem prazo

            antes = tarefa.status.value
            tarefa.status = StatusTarefa.EXPIRADA
            db.session.flush()
            AuditService.log_update(
                "tarefas",
                entity_id=tarefa.id,
                previous_state={"status": antes},
                new_state={
                    "status": StatusTarefa.EXPIRADA.value,
                    "motivo": "periodo_encerrado_sem_conclusao",
                    "molde_id": tarefa.molde_id,
                    "periodo_referencia": tarefa.periodo_referencia.isoformat(),
                },
                actor_id=ator_id,
            )
            expiradas += 1

        if expiradas:
            db.session.commit()
        return expiradas

    @staticmethod
    def processar_recorrencias(hoje: date | None = None) -> dict:
        """Ciclo completo do job noturno (D31): expira o vencido, gera o corrente.

        Auto-curativo: garante a ocorrência do período **corrente** em vez de
        agendar o futuro. Se o job não rodar por três dias, a execução seguinte
        recoloca o sistema em dia sozinha — e nenhuma tarefa aparece no quadro
        antes da semana a que pertence.

        Um molde com erro não derruba os demais: cada um é processado em seu
        próprio try/except e o problema é reportado na lista `erros`.

        Args:
            hoje: Data de referência, para teste. Padrão: hoje.

        Returns:
            Dicionário com 'expiradas', 'geradas', 'moldes' e 'erros'.
        """
        ref = hoje or date.today()
        erros: list[str] = []

        try:
            expiradas = TarefaMoldeService.expirar_vencidas(hoje=ref, ator_id=None)
        except Exception as exc:  # noqa: BLE001 — job não pode morrer aqui
            db.session.rollback()
            expiradas = 0
            erros.append(f"expirar_vencidas: {exc}")

        moldes = (
            db.session.query(TarefaMolde).filter(TarefaMolde.ativo.is_(True)).all()
        )
        geradas = 0
        for molde in moldes:
            try:
                if TarefaMoldeService.gerar_ocorrencia(molde.id, referencia=ref, ator_id=None):
                    geradas += 1
            except Exception as exc:  # noqa: BLE001
                db.session.rollback()
                erros.append(f"molde {molde.id}: {exc}")

        return {
            "expiradas": expiradas,
            "geradas": geradas,
            "moldes": len(moldes),
            "erros": erros,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _vigente_em(molde: TarefaMolde, dia: date) -> bool:
        """Se a rotina está valendo naquele dia (D33)."""
        if not molde.ativo:
            return False
        if molde.data_fim is not None and dia > molde.data_fim:
            return False
        return True

    @staticmethod
    def _coagir_periodo(valor) -> PeriodoTarefa:
        """Aceita enum ou string; erro em pt-BR lista os valores válidos."""
        if isinstance(valor, PeriodoTarefa):
            return valor
        try:
            return PeriodoTarefa(str(valor).upper())
        except (ValueError, AttributeError):
            validos = ", ".join(p.value for p in PeriodoTarefa)
            raise ValueError(
                f"Periodicidade inválida: {valor!r}. Use um de: {validos}."
            ) from None
