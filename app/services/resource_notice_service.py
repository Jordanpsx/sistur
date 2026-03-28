# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
ResourceNoticeService — lógica de negócio para avisos de recursos.

Regras:
  - Aviso global (source_id=NULL) afeta todos os sources.
  - Aviso local (source_id=int) afeta apenas o source especificado.
  - blocks_source: impede criação de reserva no período.
  - blocks_items: torna itens indisponíveis no picker (stock virtual = 0).
  - agreed_notices_json na Reserva: prova legal do aceite no momento da reserva.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import or_

from app.core.audit import AuditService
from app.extensions import db
from app.models.reservas import ResourceNotice
from app.services.base import BaseService

_AUDIT_MODULE = "resource_notices"
_SNAPSHOT_FIELDS = [
    "id", "source_id", "event_name", "start_date", "end_date",
    "blocks_source", "blocks_items", "blocked_item_ids",
    "blocks_resources", "blocked_resource_ids",
]


class ResourceNoticeService:
    """Serviço de avisos de recursos — consultas e validações de período."""

    @staticmethod
    def formatar_texto(notice: ResourceNotice) -> str:
        """Retorna texto formatado do aviso com datas no padrão brasileiro.

        Args:
            notice: Instância de ResourceNotice a ser formatada.

        Returns:
            String formatada com nome do evento e período.
            Exemplo de data única: "Manutenção em 25/12/2026"
            Exemplo de intervalo: "Manutenção de 25/12/2026 a 31/12/2026"
        """
        if notice.start_date == notice.end_date:
            return f"{notice.event_name} em {notice.start_date:%d/%m/%Y}"
        return (
            f"{notice.event_name} de {notice.start_date:%d/%m/%Y}"
            f" a {notice.end_date:%d/%m/%Y}"
        )

    @staticmethod
    def buscar_avisos_periodo(
        start_date: date,
        end_date: date,
        source_id: int | None = None,
    ) -> list[ResourceNotice]:
        """Retorna avisos ativos que intersectam o período informado.

        A condição de interseção é: notice.start_date <= end_date E
        notice.end_date >= start_date (abrange qualquer sobreposição de datas).

        Filtro de escopo:
          - Se source_id for fornecido: retorna avisos globais (source_id IS NULL)
            ou locais para o source especificado.
          - Se source_id não fornecido: retorna todos os avisos (globais + locais).

        Args:
            start_date: Data de início do período de consulta.
            end_date: Data de fim do período de consulta.
            source_id: ID do source para filtrar avisos locais. None retorna todos.

        Returns:
            Lista de ResourceNotice ordenada por start_date ascendente.
        """
        query = db.session.query(ResourceNotice).filter(
            ResourceNotice.deleted_at.is_(None),
            ResourceNotice.start_date <= end_date,
            ResourceNotice.end_date >= start_date,
        )

        if source_id is not None:
            query = query.filter(
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                )
            )

        return query.order_by(ResourceNotice.start_date.asc()).all()

    @classmethod
    def avisos_para_api(
        cls,
        start_date: date,
        end_date: date,
        source_id: int | None = None,
    ) -> list[dict]:
        """Retorna avisos do período formatados como lista de dicionários para API.

        Args:
            start_date: Data de início do período de consulta.
            end_date: Data de fim do período de consulta.
            source_id: ID do source para filtrar avisos locais. None retorna todos.

        Returns:
            Lista de dicts com chaves: id, formatted_text, blocks_source,
            blocks_items, scope.
        """
        notices = cls.buscar_avisos_periodo(start_date, end_date, source_id)
        return [
            {
                "id": notice.id,
                "formatted_text": cls.formatar_texto(notice),
                "blocks_source": notice.blocks_source,
                "blocks_items": notice.blocks_items,
                "scope": "global" if notice.source_id is None else "local",
            }
            for notice in notices
        ]

    @classmethod
    def validar_aceite(
        cls,
        notice_ids_aceitos: list[int],
        start_date: date,
        end_date: date,
        source_id: int | None = None,
    ) -> list[dict]:
        """Verifica se todos os avisos obrigatórios do período foram aceitos.

        Para cada aviso ativo no período que não estiver em notice_ids_aceitos,
        adiciona ao resultado como aviso pendente de aceite.

        Args:
            notice_ids_aceitos: Lista de IDs de avisos já aceitos pelo cliente.
            start_date: Data de início do período.
            end_date: Data de fim do período.
            source_id: ID do source para filtrar avisos locais. None retorna todos.

        Returns:
            Lista de dicts de avisos não aceitos (mesmo formato de avisos_para_api).
            Lista vazia indica que todos os avisos foram reconhecidos.
        """
        notices = cls.buscar_avisos_periodo(start_date, end_date, source_id)
        aceitos_set = set(notice_ids_aceitos)
        pendentes = []
        for notice in notices:
            if notice.id not in aceitos_set:
                pendentes.append(
                    {
                        "id": notice.id,
                        "formatted_text": cls.formatar_texto(notice),
                        "blocks_source": notice.blocks_source,
                        "blocks_items": notice.blocks_items,
                        "scope": "global" if notice.source_id is None else "local",
                    }
                )
        return pendentes

    @classmethod
    def registrar_aceite(
        cls,
        notice_ids: list[int],
        start_date: date,
        end_date: date,
        source_id: int | None = None,
    ) -> list[dict]:
        """Gera registros de aceite para armazenar em Reserva.agreed_notices_json.

        Para cada notice_id fornecido que exista e intersecte o período, cria
        um registro com timestamp de aceite. Esses registros constituem prova
        legal do aceite pelo cliente no momento da reserva.

        Args:
            notice_ids: Lista de IDs de avisos aceitos pelo cliente.
            start_date: Data de início do período da reserva.
            end_date: Data de fim do período da reserva.
            source_id: ID do source para filtrar avisos locais. None retorna todos.

        Returns:
            Lista de dicts prontos para persistir em Reserva.agreed_notices_json.
            Cada dict contém: id, text, agreed_at (ISO 8601 UTC).
        """
        notices = cls.buscar_avisos_periodo(start_date, end_date, source_id)
        notice_map = {n.id: n for n in notices}
        resultado = []
        for nid in notice_ids:
            notice = notice_map.get(nid)
            if notice is not None:
                resultado.append(
                    {
                        "id": notice.id,
                        "text": cls.formatar_texto(notice),
                        "agreed_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
        return resultado

    @staticmethod
    def tem_bloqueio_source(source_id: int, check_date: date) -> bool:
        """Verifica se há aviso com bloqueio de source ativo na data informada.

        Retorna True se qualquer aviso com blocks_source=True (global ou local
        para o source) cobrir check_date.

        Args:
            source_id: ID do source a verificar.
            check_date: Data de verificação.

        Returns:
            True se houver bloqueio de source; False caso contrário.
        """
        count = (
            db.session.query(ResourceNotice)
            .filter(
                ResourceNotice.deleted_at.is_(None),
                ResourceNotice.blocks_source.is_(True),
                ResourceNotice.start_date <= check_date,
                ResourceNotice.end_date >= check_date,
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                ),
            )
            .count()
        )
        return count > 0

    @staticmethod
    def tem_bloqueio_items(
        source_id: int,
        check_date: date,
        item_id: int | None = None,
    ) -> bool:
        """Verifica se há aviso com bloqueio de itens ativo na data informada.

        Quando item_id é fornecido, verifica se o item específico está bloqueado:
          - Aviso com blocked_item_ids=NULL bloqueia TODOS os itens.
          - Aviso com blocked_item_ids=[...] bloqueia apenas os IDs listados.
        Quando item_id não é fornecido, retorna True se qualquer bloqueio existir.

        Args:
            source_id: ID do source a verificar.
            check_date: Data de verificação.
            item_id: ID do item específico. None = qualquer bloqueio de itens.

        Returns:
            True se houver bloqueio de itens aplicável; False caso contrário.
        """
        notices = (
            db.session.query(ResourceNotice)
            .filter(
                ResourceNotice.deleted_at.is_(None),
                ResourceNotice.blocks_items.is_(True),
                ResourceNotice.start_date <= check_date,
                ResourceNotice.end_date >= check_date,
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                ),
            )
            .all()
        )

        for notice in notices:
            if notice.blocked_item_ids is None:
                # bloqueia todos os itens
                return True
            if item_id is not None and item_id in notice.blocked_item_ids:
                return True
        return False

    @staticmethod
    def tem_bloqueio_recurso(
        source_id: int,
        check_date: date,
        resource_id: int | None = None,
    ) -> bool:
        """Verifica se há aviso com bloqueio de recurso físico ativo na data informada.

        Quando resource_id é fornecido, verifica se o recurso específico está bloqueado:
          - Aviso com blocked_resource_ids=NULL bloqueia TODOS os recursos do source.
          - Aviso com blocked_resource_ids=[...] bloqueia apenas os IDs listados.
        Quando resource_id não é fornecido, retorna True se qualquer bloqueio existir.

        Args:
            source_id: ID do source ao qual o recurso pertence.
            check_date: Data de verificação.
            resource_id: ID do recurso físico específico. None = qualquer bloqueio.

        Returns:
            True se houver bloqueio de recurso aplicável; False caso contrário.
        """
        notices = (
            db.session.query(ResourceNotice)
            .filter(
                ResourceNotice.deleted_at.is_(None),
                ResourceNotice.blocks_resources.is_(True),
                ResourceNotice.start_date <= check_date,
                ResourceNotice.end_date >= check_date,
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                ),
            )
            .all()
        )

        for notice in notices:
            if notice.blocked_resource_ids is None:
                # bloqueia todos os recursos
                return True
            if resource_id is not None and resource_id in notice.blocked_resource_ids:
                return True
        return False

    # ------------------------------------------------------------------
    # Mutações — CRUD com auditoria (Antigravity Rule #1)
    # ------------------------------------------------------------------

    @staticmethod
    def criar(
        event_name: str,
        start_date: date,
        end_date: date,
        blocks_source: bool = False,
        blocks_items: bool = False,
        blocked_item_ids: list[int] | None = None,
        blocks_resources: bool = False,
        blocked_resource_ids: list[int] | None = None,
        source_id: int | None = None,
        ator_id: int | None = None,
    ) -> ResourceNotice:
        """Cria um novo aviso de recurso e registra no log de auditoria.

        Args:
            event_name: Nome do evento ou motivo do aviso.
            start_date: Data de início do aviso.
            end_date: Data de fim do aviso (deve ser >= start_date).
            blocks_source: Se True, bloqueia toda a reserva do source no período.
            blocks_items: Se True, torna itens indisponíveis no picker.
            blocked_item_ids: IDs dos itens específicos a bloquear. None = bloqueia todos.
            blocks_resources: Se True, torna recursos físicos indisponíveis no mapa e na reserva.
            blocked_resource_ids: IDs dos recursos específicos a bloquear. None = bloqueia todos.
            source_id: ID do source afetado. None = aviso global.
            ator_id: ID do funcionário que realiza a ação.

        Returns:
            Instância de ResourceNotice persistida.

        Raises:
            ValueError: Se event_name estiver vazio ou end_date < start_date.
        """
        BaseService._require(event_name, "event_name")
        if end_date < start_date:
            raise ValueError("end_date não pode ser anterior a start_date.")

        notice = ResourceNotice(
            event_name=event_name.strip(),
            start_date=start_date,
            end_date=end_date,
            blocks_source=blocks_source,
            blocks_items=blocks_items,
            blocked_item_ids=blocked_item_ids if blocks_items else None,
            blocks_resources=blocks_resources,
            blocked_resource_ids=blocked_resource_ids if blocks_resources else None,
            source_id=source_id,
            criado_em=datetime.now(timezone.utc),
        )
        db.session.add(notice)
        db.session.flush()

        AuditService.log_create(
            module=_AUDIT_MODULE,
            entity_id=notice.id,
            new_state=BaseService._snapshot(notice, _SNAPSHOT_FIELDS),
            actor_id=ator_id,
        )
        db.session.commit()
        return notice

    @staticmethod
    def atualizar(
        notice_id: int,
        event_name: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        blocks_source: bool | None = None,
        blocks_items: bool | None = None,
        blocked_item_ids: list[int] | None = None,
        clear_blocked_items: bool = False,
        blocks_resources: bool | None = None,
        blocked_resource_ids: list[int] | None = None,
        clear_blocked_resources: bool = False,
        source_id: int | None = None,
        clear_source: bool = False,
        ator_id: int | None = None,
    ) -> ResourceNotice:
        """Atualiza um aviso existente e registra no log de auditoria.

        Apenas os campos fornecidos (não None) são atualizados.
        Para limpar o source_id (tornar global), use clear_source=True.
        Para limpar blocked_item_ids (bloquear todos), use clear_blocked_items=True.
        Para limpar blocked_resource_ids (bloquear todos), use clear_blocked_resources=True.

        Args:
            notice_id: PK do aviso a atualizar.
            event_name: Novo nome do evento (opcional).
            start_date: Nova data de início (opcional).
            end_date: Nova data de fim (opcional).
            blocks_source: Novo valor do flag de bloqueio de source (opcional).
            blocks_items: Novo valor do flag de bloqueio de itens (opcional).
            blocked_item_ids: IDs dos itens específicos a bloquear. None mantém o atual.
            clear_blocked_items: Se True, define blocked_item_ids como NULL (bloqueia todos).
            blocks_resources: Novo valor do flag de bloqueio de recursos físicos (opcional).
            blocked_resource_ids: IDs dos recursos específicos a bloquear. None mantém o atual.
            clear_blocked_resources: Se True, define blocked_resource_ids como NULL (bloqueia todos).
            source_id: Novo source_id (opcional).
            clear_source: Se True, define source_id como NULL (aviso global).
            ator_id: ID do funcionário que realiza a ação.

        Returns:
            Instância de ResourceNotice atualizada.

        Raises:
            ValueError: Se o aviso não for encontrado, event_name vazio,
                        ou end_date < start_date após a atualização.
        """
        notice = db.session.get(ResourceNotice, notice_id)
        if not notice or notice.deleted_at is not None:
            raise ValueError(f"Aviso {notice_id} não encontrado.")

        snapshot_antes = BaseService._snapshot(notice, _SNAPSHOT_FIELDS)

        if event_name is not None:
            BaseService._require(event_name, "event_name")
            notice.event_name = event_name.strip()
        if start_date is not None:
            notice.start_date = start_date
        if end_date is not None:
            notice.end_date = end_date
        if blocks_source is not None:
            notice.blocks_source = blocks_source
        if blocks_items is not None:
            notice.blocks_items = blocks_items
            if not blocks_items:
                notice.blocked_item_ids = None
        if clear_blocked_items:
            notice.blocked_item_ids = None
        elif blocked_item_ids is not None:
            notice.blocked_item_ids = blocked_item_ids
        if blocks_resources is not None:
            notice.blocks_resources = blocks_resources
            if not blocks_resources:
                notice.blocked_resource_ids = None
        if clear_blocked_resources:
            notice.blocked_resource_ids = None
        elif blocked_resource_ids is not None:
            notice.blocked_resource_ids = blocked_resource_ids
        if clear_source:
            notice.source_id = None
        elif source_id is not None:
            notice.source_id = source_id

        if notice.end_date < notice.start_date:
            raise ValueError("end_date não pode ser anterior a start_date.")

        db.session.flush()

        AuditService.log_update(
            module=_AUDIT_MODULE,
            entity_id=notice.id,
            previous_state=snapshot_antes,
            new_state=BaseService._snapshot(notice, _SNAPSHOT_FIELDS),
            actor_id=ator_id,
        )
        db.session.commit()
        return notice

    @staticmethod
    def deletar(notice_id: int, ator_id: int | None = None) -> None:
        """Remove um aviso via soft-delete e registra no log de auditoria.

        Args:
            notice_id: PK do aviso a remover.
            ator_id: ID do funcionário que realiza a ação.

        Raises:
            ValueError: Se o aviso não for encontrado.
        """
        notice = db.session.get(ResourceNotice, notice_id)
        if not notice or notice.deleted_at is not None:
            raise ValueError(f"Aviso {notice_id} não encontrado.")

        snapshot = BaseService._snapshot(notice, _SNAPSHOT_FIELDS)
        notice.deleted_at = datetime.now(timezone.utc)
        db.session.flush()

        AuditService.log_delete(
            module=_AUDIT_MODULE,
            entity_id=notice_id,
            previous_state=snapshot,
            actor_id=ator_id,
        )
        db.session.commit()

    @staticmethod
    def listar_todos(source_id: int | None = None) -> list[ResourceNotice]:
        """Retorna todos os avisos ativos, opcionalmente filtrados por source.

        Args:
            source_id: Se fornecido, retorna apenas avisos deste source + globais.

        Returns:
            Lista de ResourceNotice ordenada por start_date descendente.
        """
        query = db.session.query(ResourceNotice).filter(
            ResourceNotice.deleted_at.is_(None)
        )
        if source_id is not None:
            query = query.filter(
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                )
            )
        return query.order_by(ResourceNotice.start_date.desc()).all()

    @staticmethod
    def avisos_ativos_hoje(source_id: int) -> list[ResourceNotice]:
        """Retorna todos os avisos ativos para o source que cobrem a data de hoje.

        Usado pelo mapa de ativos para sinalizar restrições vigentes no dia atual.

        Args:
            source_id: ID do source a consultar.

        Returns:
            Lista de ResourceNotice com deleted_at IS NULL que cobrem date.today(),
            globais ou locais para o source especificado.
        """
        today = date.today()
        return (
            db.session.query(ResourceNotice)
            .filter(
                ResourceNotice.deleted_at.is_(None),
                ResourceNotice.start_date <= today,
                ResourceNotice.end_date >= today,
                or_(
                    ResourceNotice.source_id.is_(None),
                    ResourceNotice.source_id == source_id,
                ),
            )
            .order_by(ResourceNotice.start_date.asc())
            .all()
        )
