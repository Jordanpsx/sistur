# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
ChatwootService — envio de comprovante de pagamento via Chatwoot.

Responsabilidades:
  1. Montar a mensagem formal de confirmação de pagamento.
  2. Localizar o contato no Chatwoot pelo telefone do cliente (metadata_info.telefone).
  3. Identificar a conversa ativa no inbox correto (ReservaSource.inbox_id).
  4. Enviar a mensagem como resposta de saída (outgoing) na conversa.

Arquitetura:
  Serviço puro — sem imports do Flask (sem request/session/current_app).
  Lê credenciais via os.environ para compatibilidade com Cython.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

logger = logging.getLogger(__name__)

_CHATWOOT_INTERNAL_URL = "http://chatwoot-rails-1:3000"


class ChatwootService:
    """Serviço de integração com a API do Chatwoot para envio de comprovantes."""

    # ─── Configuração ──────────────────────────────────────────────────────────

    @staticmethod
    def _api_token() -> str:
        """Retorna o token de acesso à API do Chatwoot lido do ambiente.

        Returns:
            Token de API configurado em CHATWOOT_API_TOKEN.
        """
        return os.environ.get("CHATWOOT_API_TOKEN", "")

    @staticmethod
    def _account_id() -> str:
        """Retorna o ID da conta Chatwoot lido do ambiente.

        Returns:
            Account ID configurado em CHATWOOT_ACCOUNT_ID (padrão: "1").
        """
        return os.environ.get("CHATWOOT_ACCOUNT_ID", "1")

    @staticmethod
    def _base_url() -> str:
        """Retorna a URL base da API interna do Chatwoot.

        Returns:
            URL interna do container Chatwoot.
        """
        return os.environ.get("CHATWOOT_INTERNAL_URL", _CHATWOOT_INTERNAL_URL)

    # ─── HTTP helpers ──────────────────────────────────────────────────────────

    @classmethod
    def _get(cls, path: str) -> Optional[dict]:
        """Executa GET autenticado na API do Chatwoot.

        Args:
            path: Caminho relativo à URL base (ex: "/api/v1/accounts/1/contacts").

        Returns:
            Dicionário com o JSON de resposta, ou None em caso de erro.
        """
        url = f"{cls._base_url()}{path}"
        req = urllib.request.Request(url, headers={
            "api_access_token": cls._api_token(),
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read())
        except Exception as exc:
            logger.warning("ChatwootService GET %s falhou: %s", path, exc)
            return None

    @classmethod
    def _post(cls, path: str, payload: dict) -> Optional[dict]:
        """Executa POST autenticado na API do Chatwoot.

        Args:
            path: Caminho relativo à URL base.
            payload: Dicionário com o corpo da requisição (serializado como JSON).

        Returns:
            Dicionário com o JSON de resposta, ou None em caso de erro.
        """
        url = f"{cls._base_url()}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={
            "api_access_token": cls._api_token(),
            "Content-Type": "application/json",
        }, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read())
        except Exception as exc:
            logger.warning("ChatwootService POST %s falhou: %s", path, exc)
            return None

    # ─── Contato e Conversa ────────────────────────────────────────────────────

    @classmethod
    def _buscar_contato_por_telefone(cls, telefone: str) -> Optional[dict]:
        """Localiza um contato no Chatwoot pelo número de telefone.

        Tenta múltiplas variantes do número (com/sem +55, com/sem nono dígito)
        para maximizar a probabilidade de encontrar o contato correto.

        Args:
            telefone: Número de telefone em qualquer formato.

        Returns:
            Dicionário do primeiro contato encontrado, ou None.
        """
        import re as _re

        digits = _re.sub(r"\D", "", telefone)
        local = digits[2:] if digits.startswith("55") and len(digits) >= 12 else digits
        local_sem9 = (
            (local[:2] + local[3:]) if len(local) == 11 and local[2] == "9" else None
        )

        candidatos: list[str] = []
        vistos: list[str] = []
        for variante in ([local, local_sem9] if local_sem9 else [local]):
            if variante and variante not in vistos:
                vistos.append(variante)
                candidatos.append("55" + variante)
                candidatos.append(variante)
        if len(local) >= 8:
            suf8 = local[-8:]
            if suf8 not in vistos:
                candidatos.append(suf8)

        account_id = cls._account_id()
        for candidato in candidatos:
            q = urllib.parse.quote(candidato)
            path = f"/api/v1/accounts/{account_id}/contacts/search?q={q}&include_contacts=true&page=1"
            data = cls._get(path)
            if not data:
                continue
            payload = data.get("payload", [])
            contatos = payload if isinstance(payload, list) else payload.get("contacts", [])
            if contatos:
                return contatos[0]

        return None

    @classmethod
    def _obter_conversas_contato(cls, contact_id: int) -> list[dict]:
        """Retorna todas as conversas de um contato.

        Args:
            contact_id: ID do contato no Chatwoot.

        Returns:
            Lista de dicionários de conversa (pode ser vazia).
        """
        account_id = cls._account_id()
        path = f"/api/v1/accounts/{account_id}/contacts/{contact_id}/conversations"
        data = cls._get(path)
        if not data:
            return []
        return data.get("payload", [])

    @classmethod
    def _normalizar_telefone_e164(cls, telefone: str) -> str:
        """Converte o telefone para formato E.164 (+55XXXXXXXXXXX).

        Necessário para criar contatos no Chatwoot — a API exige E.164.

        Args:
            telefone: Número em qualquer formato (com ou sem +55, com ou sem espaços).

        Returns:
            Número no formato E.164, ex: "+5511999999999".
        """
        import re as _re

        digits = _re.sub(r"\D", "", telefone)
        if not digits.startswith("55"):
            digits = "55" + digits
        return "+" + digits

    @classmethod
    def _criar_contato(cls, nome: str, telefone: str) -> Optional[dict]:
        """Cria um novo contato no Chatwoot com nome e telefone.

        Usado quando o contato não existe ainda na base do Chatwoot.
        O telefone é normalizado para E.164 antes do envio.

        Args:
            nome: Nome completo do cliente.
            telefone: Número de telefone em qualquer formato.

        Returns:
            Dicionário do contato criado, ou None em caso de falha.
        """
        account_id = cls._account_id()
        path = f"/api/v1/accounts/{account_id}/contacts"
        phone_e164 = cls._normalizar_telefone_e164(telefone)
        resultado = cls._post(path, {
            "name": nome,
            "phone_number": phone_e164,
        })
        if resultado and resultado.get("id"):
            logger.info(
                "ChatwootService: contato criado — id=%d nome=%r tel=%s",
                resultado["id"],
                nome,
                phone_e164,
            )
            return resultado
        logger.warning(
            "ChatwootService: falha ao criar contato nome=%r tel=%s — resposta: %s",
            nome,
            phone_e164,
            resultado,
        )
        return None

    @classmethod
    def _atualizar_contato_nome(cls, contact_id: int, nome: str) -> None:
        """Atualiza o nome de um contato existente no Chatwoot.

        Chamado quando o contato já existe mas tem nome vazio ou genérico
        (ex: criado automaticamente pelo WhatsApp só com o número). Ao
        atualizar o nome antes de enviar o comprovante, garantimos que
        futuras respostas do cliente apareçam com o nome correto.

        Args:
            contact_id: ID do contato no Chatwoot.
            nome: Nome do cliente vindo da reserva.
        """
        account_id = cls._account_id()
        path = f"/api/v1/accounts/{account_id}/contacts/{contact_id}"
        url = f"{cls._base_url()}{path}"
        data = json.dumps({"name": nome}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={
            "api_access_token": cls._api_token(),
            "Content-Type": "application/json",
        }, method="PATCH")
        try:
            with urllib.request.urlopen(req, timeout=10):
                logger.info(
                    "ChatwootService: nome do contato %d atualizado para %r",
                    contact_id,
                    nome,
                )
        except Exception as exc:
            logger.warning(
                "ChatwootService: falha ao atualizar nome do contato %d: %s",
                contact_id,
                exc,
            )

    @classmethod
    def _criar_conversa(cls, contact_id: int, inbox_id: int) -> Optional[dict]:
        """Cria uma nova conversa para o contato no inbox especificado.

        Args:
            contact_id: ID do contato no Chatwoot.
            inbox_id: ID do inbox onde a conversa deve ser criada.

        Returns:
            Dicionário da conversa criada, ou None em caso de falha.
        """
        account_id = cls._account_id()
        path = f"/api/v1/accounts/{account_id}/conversations"
        return cls._post(path, {
            "contact_id": contact_id,
            "inbox_id": inbox_id,
        })

    @classmethod
    def _enviar_mensagem(cls, conversation_id: int, mensagem: str) -> Optional[dict]:
        """Envia uma mensagem de saída em uma conversa existente.

        Args:
            conversation_id: ID da conversa no Chatwoot.
            mensagem: Texto da mensagem a enviar.

        Returns:
            Dicionário da mensagem criada, ou None em caso de falha.
        """
        account_id = cls._account_id()
        path = f"/api/v1/accounts/{account_id}/conversations/{conversation_id}/messages"
        return cls._post(path, {
            "content": mensagem,
            "message_type": "outgoing",
            "private": False,
        })

    # ─── Formatação do Comprovante ─────────────────────────────────────────────

    @classmethod
    def _formatar_comprovante(
        cls,
        reserva,
        source,
        payment_data: Optional[dict],
    ) -> str:
        """Monta o texto formal do comprovante de pagamento.

        Utiliza formatação WhatsApp Markdown (*bold*, _italic_) para garantir
        boa legibilidade no canal de mensageria.

        Args:
            reserva: Instância de Reserva com items carregados.
            source: Instância de ReservaSource do venue.
            payment_data: Dicionário com dados do pagamento (pode ser None).

        Returns:
            String com o comprovante formatado.
        """
        # Nome do venue: prioridade report_name > display_name > name
        nome_venue = (
            (source.report_name or "").strip()
            or (source.display_name or "").strip()
            or source.name
        )

        # Dados do cliente
        nome_cliente = reserva.customer_name or "Cliente"
        documento = reserva.customer_document or ""

        # Número da reserva (ID + group_id abreviado)
        num_reserva = f"#{reserva.id}"

        # Datas
        def _fmt_data(dt) -> str:
            if not dt:
                return "—"
            if hasattr(dt, "strftime"):
                return dt.strftime("%d/%m/%Y")
            return str(dt)

        data_checkin = _fmt_data(reserva.check_in_date)
        data_checkout = _fmt_data(reserva.check_out_date) if reserva.check_out_date else None

        # Itens da reserva
        linhas_itens: list[str] = []
        for link in (reserva.items or []):
            if link.deleted_at is not None:
                continue
            nome_item = (
                (link.item.name if link.item else None)
                or f"Item #{link.item_id}"
            )
            qty = link.quantity or 1
            total_item = float(link.item_total or link.locked_price * qty or 0)
            linhas_itens.append(
                f"  • {nome_item} (x{qty}) — R$ {total_item:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            )

        bloco_itens = "\n".join(linhas_itens) if linhas_itens else "  (sem itens)"

        # Valores financeiros
        def _fmt_brl(valor) -> str:
            v = float(valor or 0)
            return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        subtotal = _fmt_brl(reserva.subtotal_amount)
        desconto = float(reserva.discount_amount or 0)
        taxa = _fmt_brl(reserva.service_fee_amount)
        total = _fmt_brl(reserva.total_amount)

        # Forma de pagamento e data
        metodo = "—"
        data_pagamento = "—"
        if payment_data:
            tipo = payment_data.get("payment_type") or ""
            if "pix" in tipo.lower():
                metodo = "PIX"
            elif "credit" in tipo.lower():
                metodo = "Cartão de Crédito"
            elif "debit" in tipo.lower():
                metodo = "Cartão de Débito"
            else:
                metodo = tipo.upper() if tipo else "—"

            data_aprov_raw = payment_data.get("approval_date")
            if data_aprov_raw:
                try:
                    dt = datetime.fromisoformat(str(data_aprov_raw).replace("Z", "+00:00"))
                    data_pagamento = dt.astimezone(
                        __import__("zoneinfo", fromlist=["ZoneInfo"]).ZoneInfo("America/Sao_Paulo")
                        if __import__("importlib").util.find_spec("zoneinfo") else timezone.utc
                    ).strftime("%d/%m/%Y às %H:%M")
                except Exception:
                    data_pagamento = str(data_aprov_raw)[:16]

        # Documento formatado
        doc_linha = ""
        if documento:
            doc_limpo = "".join(filter(str.isdigit, documento))
            if len(doc_limpo) == 11:
                doc_fmt = f"{doc_limpo[:3]}.{doc_limpo[3:6]}.{doc_limpo[6:9]}-{doc_limpo[9:]}"
            elif len(doc_limpo) == 14:
                doc_fmt = f"{doc_limpo[:2]}.{doc_limpo[2:5]}.{doc_limpo[5:8]}/{doc_limpo[8:12]}-{doc_limpo[12:]}"
            else:
                doc_fmt = documento
            doc_linha = f"\nDocumento: {doc_fmt}"

        # Linha de saída
        saida_linha = f"\nData de saída: {data_checkout}" if data_checkout else ""

        # Linha de desconto
        desconto_linha = ""
        if desconto > 0.01:
            desconto_linha = f"\nDesconto: - {_fmt_brl(desconto)}"

        # Linha de taxa
        taxa_linha = ""
        if float(reserva.service_fee_amount or 0) > 0.01:
            taxa_linha = f"\nTaxa de serviço: {taxa}"

        mensagem = (
            f"✅ *COMPROVANTE DE PAGAMENTO*\n"
            f"_{nome_venue}_\n"
            f"{'━' * 30}\n\n"
            f"Prezado(a) *{nome_cliente}*,\n\n"
            f"Confirmamos o recebimento do pagamento referente à sua reserva.\n\n"
            f"📋 *DADOS DA RESERVA*\n"
            f"Nº da reserva: *{num_reserva}*\n"
            f"Data de entrada: {data_checkin}"
            f"{saida_linha}"
            f"{doc_linha}\n\n"
            f"🛒 *ITENS ADQUIRIDOS*\n"
            f"{bloco_itens}\n\n"
            f"💰 *RESUMO FINANCEIRO*\n"
            f"Subtotal: {subtotal}"
            f"{desconto_linha}"
            f"{taxa_linha}\n"
            f"*Total pago: {total}*\n\n"
            f"💳 *FORMA DE PAGAMENTO*\n"
            f"Método: {metodo}\n"
            f"Data: {data_pagamento}\n\n"
            f"{'━' * 30}\n"
            f"Este comprovante confirma que seu pagamento foi processado com sucesso. "
            f"Guarde esta mensagem como prova de pagamento.\n\n"
            f"*{nome_venue}* agradece a sua preferência. "
            f"Em caso de dúvidas, entre em contato conosco por esta mesma conversa."
        )
        return mensagem

    # ─── Método principal ──────────────────────────────────────────────────────

    @classmethod
    def enviar_comprovante_pagamento(cls, reserva_id: int) -> bool:
        """Envia o comprovante formal de pagamento ao cliente via Chatwoot.

        Fluxo:
          1. Carrega a Reserva com itens e source.
          2. Extrai o telefone de metadata_info.telefone.
          3. Localiza o contato no Chatwoot pelo telefone.
          4. Seleciona a conversa mais recente no inbox do venue (source.inbox_id).
             Se não houver conversa no inbox correto, cria uma nova.
          5. Envia o comprovante formatado como mensagem de saída.

        Args:
            reserva_id: ID da Reserva a ser confirmada.

        Returns:
            True se a mensagem foi enviada com sucesso, False caso contrário.
        """
        if not cls._api_token():
            logger.warning(
                "ChatwootService: CHATWOOT_API_TOKEN não configurado — comprovante não enviado."
            )
            return False

        try:
            from app.extensions import db
            from app.models.reservas import Reserva, ReservaItemLink

            reserva = db.session.get(Reserva, reserva_id)
            if not reserva:
                logger.warning(
                    "ChatwootService: Reserva %d não encontrada.", reserva_id
                )
                return False

            source = reserva.source
            if not source:
                logger.warning(
                    "ChatwootService: Reserva %d sem source — comprovante não enviado.",
                    reserva_id,
                )
                return False

            # Telefone armazenado em metadata_info.telefone
            telefone = None
            meta = reserva.metadata_info or {}
            if isinstance(meta, dict):
                telefone = meta.get("telefone") or meta.get("phone") or meta.get("tel")

            if not telefone:
                logger.info(
                    "ChatwootService: Reserva %d sem telefone em metadata_info — comprovante não enviado.",
                    reserva_id,
                )
                return False

            # Localiza contato no Chatwoot — cria se ainda não existir
            contato = cls._buscar_contato_por_telefone(telefone)
            if not contato:
                logger.info(
                    "ChatwootService: contato não encontrado para tel=%s — criando (reserva %d).",
                    telefone,
                    reserva_id,
                )
                contato = cls._criar_contato(reserva.customer_name, telefone)
            else:
                # Atualiza o nome se o contato existir sem nome ou com nome genérico
                # (ex: contatos criados automaticamente pelo WhatsApp só com o número).
                # Isso garante que respostas futuras do cliente apareçam com o nome correto.
                import re as _re
                nome_atual = (contato.get("name") or "").strip()
                nome_reserva = (reserva.customer_name or "").strip()
                nome_e_telefone = bool(_re.fullmatch(r"[\d\s\+\-\(\)]+", nome_atual)) if nome_atual else False
                if nome_reserva and (not nome_atual or nome_e_telefone):
                    cls._atualizar_contato_nome(contato["id"], nome_reserva)

            if not contato:
                logger.warning(
                    "ChatwootService: não foi possível localizar nem criar contato "
                    "para tel=%s (reserva %d).",
                    telefone,
                    reserva_id,
                )
                return False

            contact_id = contato.get("id")
            inbox_id = source.inbox_id

            # Seleciona conversa: prioriza a mais recente no inbox correto
            conversation_id = None
            if inbox_id:
                conversas = cls._obter_conversas_contato(contact_id)
                conversas_inbox = [
                    c for c in conversas
                    if c.get("inbox_id") == inbox_id or c.get("meta", {}).get("channel") == inbox_id
                ]
                if conversas_inbox:
                    mais_recente = sorted(
                        conversas_inbox,
                        key=lambda c: c.get("id", 0),
                        reverse=True,
                    )[0]
                    conversation_id = mais_recente.get("id")
                else:
                    # Cria conversa no inbox do venue
                    nova = cls._criar_conversa(contact_id, inbox_id)
                    if nova:
                        conversation_id = nova.get("id")

            if not conversation_id:
                # Fallback: usa qualquer conversa mais recente do contato
                conversas = cls._obter_conversas_contato(contact_id)
                if conversas:
                    mais_recente = sorted(
                        conversas,
                        key=lambda c: c.get("id", 0),
                        reverse=True,
                    )[0]
                    conversation_id = mais_recente.get("id")

            if not conversation_id:
                logger.warning(
                    "ChatwootService: nenhuma conversa disponível para contact_id=%d (reserva %d).",
                    contact_id,
                    reserva_id,
                )
                return False

            # Garante que os items estão carregados
            _ = reserva.items

            # Monta e envia o comprovante
            payment_data = reserva.payment_data or {}
            mensagem = cls._formatar_comprovante(reserva, source, payment_data)

            resultado = cls._enviar_mensagem(conversation_id, mensagem)
            if resultado and resultado.get("id"):
                logger.info(
                    "ChatwootService: comprovante enviado para reserva %d "
                    "(conversation=%d, message=%d).",
                    reserva_id,
                    conversation_id,
                    resultado["id"],
                )
                return True

            logger.warning(
                "ChatwootService: falha ao enviar mensagem para conversa %d (reserva %d). "
                "Resposta: %s",
                conversation_id,
                reserva_id,
                resultado,
            )
            return False

        except Exception as exc:
            logger.error(
                "ChatwootService: erro inesperado ao enviar comprovante da reserva %d: %s",
                reserva_id,
                exc,
                exc_info=True,
            )
            return False
