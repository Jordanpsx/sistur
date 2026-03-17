# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Serviço de Pagamentos — integração com Mercado Pago.

Processa pagamentos via cartão e PIX usando o SDK do Mercado Pago.
O Access Token é lido exclusivamente de variáveis de ambiente (MP_ACCESS_TOKEN),
nunca de configurações do WordPress ou de outros sistemas externos.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)


class MercadoPagoService:
    """Serviço de integração com o Mercado Pago para processamento de pagamentos.

    Responsabilidades:
      - Processar pagamentos com cartão (via token do MP Bricks).
      - Processar pagamentos PIX (gera QR Code retornado ao frontend).
      - Processar notificações de webhook do MP e atualizar status das Reservas.
      - Persistir o payment_id na Reserva para rastreio e estornos futuros.

    O access token do MP jamais é exposto ao WordPress ou ao frontend.
    """

    @classmethod
    def _sdk(cls):
        """Retorna instância autenticada do SDK do Mercado Pago.

        Prioridade de leitura do Access Token:
          1. Configuração do banco de dados (chave 'mercadopago.access_token' em sistur_system_settings).
          2. Variável de ambiente MP_ACCESS_TOKEN (fallback para containers sem acesso ao DB).

        Returns:
            Instância de mercadopago.SDK configurada com o Access Token.

        Raises:
            RuntimeError: Se o Access Token não estiver definido em nenhuma das fontes.
        """
        import mercadopago  # importação lazy — não força dependência em testes sem MP

        # Tenta o banco de dados primeiro (configurável via /admin/configuracoes/)
        access_token: str | None = None
        try:
            from app.services.configuracao_service import (
                CHAVE_MP_ACCESS_TOKEN,
                ConfiguracaoService,
            )
            access_token = ConfiguracaoService.get(CHAVE_MP_ACCESS_TOKEN)
        except Exception:
            pass  # DB pode não estar disponível em contextos de teste

        # Fallback para variável de ambiente
        if not access_token:
            access_token = os.environ.get("MP_ACCESS_TOKEN")

        if not access_token:
            raise RuntimeError(
                "Mercado Pago Access Token não configurado. "
                "Acesse /admin/configuracoes/ → aba Mercado Pago para configurar."
            )
        return mercadopago.SDK(access_token)

    @classmethod
    def processar_pagamento(cls, reserva_id: int, dados: dict) -> dict:
        """Processa pagamento via Mercado Pago e atualiza a Reserva com o payment_id.

        Suporta dois métodos de pagamento:
          - Cartão de crédito/débito: requer `token` gerado pelo MP Bricks no frontend.
          - PIX: gera QR Code e retorna dados para exibição ao cliente.

        Se o pagamento for aprovado imediatamente (status=approved), o status da Reserva
        é atualizado para PAID. Pagamentos PIX ficam pendentes até o webhook confirmar.

        Args:
            reserva_id: ID da Reserva no banco de dados do Sistur.
            dados: Dicionário com os dados do pagamento:
                - transaction_amount (float): Valor total a cobrar.
                - payment_method_id (str): Ex: "pix", "visa", "master".
                - payer (dict): Dados do pagador (email, first_name, last_name, identification).
                - token (str, somente cartão): Token gerado pelo MP Bricks.
                - installments (int, somente cartão): Número de parcelas.
                - issuer_id (str, opcional): ID da bandeira emissora.

        Returns:
            Resposta bruta da API do Mercado Pago. Para PIX inclui:
            - qr_code (str): Código copia-e-cola
            - qr_code_base64 (str): QR Code em base64 para exibição como imagem
            - ticket_url (str): Link do boleto/comprovante

        Raises:
            ValueError: Se a Reserva não for encontrada ou estiver deletada.
            RuntimeError: Se MP_ACCESS_TOKEN não estiver configurado.
            Exception: Propaga erros da API do Mercado Pago.
        """
        from app.extensions import db
        from app.models.reservas import Reserva, ReservaStatus

        reserva = db.session.get(Reserva, reserva_id)
        if not reserva or reserva.deleted_at is not None:
            raise ValueError(f"Reserva {reserva_id} não encontrada ou foi deletada.")

        payment_method_id = dados.get("payment_method_id", "")
        payment_type = dados.get("payment_type", "")
        is_pix = payment_method_id == "pix" or payment_type == "bank_transfer"

        # Usa o total calculado pelo servidor para evitar manipulação de valor pelo frontend.
        # Fallback para o valor enviado caso total_amount ainda não esteja persistido.
        amount = float(reserva.total_amount or dados.get("transaction_amount") or 0)
        if amount <= 0:
            raise ValueError(
                "Valor do pagamento inválido. A Reserva pode não ter um total calculado."
            )

        payment_data: dict = {
            "transaction_amount": amount,
            "description": f"Reserva #{reserva_id}",
            "payment_method_id": "pix" if is_pix else payment_method_id,
            "payer": dados.get("payer", {}),
        }

        if is_pix:
            expiry = datetime.now(timezone.utc) + timedelta(minutes=12)
            payment_data["date_of_expiration"] = expiry.strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
        else:
            token = dados.get("token", "")
            if not token:
                raise ValueError("Token do cartão ausente para pagamento com cartão.")
            payment_data["token"] = token
            payment_data["installments"] = int(dados.get("installments", 1))
            if dados.get("issuer_id"):
                payment_data["issuer_id"] = dados["issuer_id"]

        sdk = cls._sdk()
        result = sdk.payment().create(payment_data)
        response: dict = result.get("response", {})

        payment_id = str(response.get("id", ""))
        if payment_id:
            reserva.payment_id = payment_id
            logger.info(
                "Reserva %d: payment_id=%s status=%s",
                reserva_id,
                payment_id,
                response.get("status"),
            )

        # Persiste dados do QR Code PIX para exibição permanente na interface admin
        if is_pix:
            point = response.get("point_of_interaction", {})
            td = point.get("transaction_data", {})
            qr = td.get("qr_code", "")
            if qr:
                reserva.pix_data = {
                    "qr_code": qr,
                    "qr_code_base64": td.get("qr_code_base64", ""),
                    "ticket_url": td.get("ticket_url", ""),
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }

        if response.get("status") == "approved":
            reserva.status = ReservaStatus.PAID
            reserva.payment_data = {
                "transaction_id": payment_id,
                "amount_paid": float(reserva.total_amount or amount),
                "payment_type": "pix" if is_pix else payment_method_id,
                "approval_date": datetime.now(timezone.utc).isoformat(),
            }
            logger.info("Reserva %d marcada como PAID (pagamento aprovado).", reserva_id)

        db.session.commit()
        return response

    @classmethod
    def processar_webhook(cls, notification: dict) -> dict:
        """Processa notificação de webhook do Mercado Pago e atualiza status da Reserva.

        O MP envia notificações assíncronas quando o status de um pagamento muda
        (ex: PIX pago, cartão aprovado/rejeitado). Este método:
          1. Extrai o payment_id da notificação.
          2. Consulta o MP para obter o status atual do pagamento.
          3. Localiza a Reserva pelo payment_id.
          4. Atualiza o status conforme o resultado.

        Args:
            notification: Payload JSON enviado pelo MP. Formato esperado:
                { "type": "payment", "data": { "id": "12345" } }
                Também aceita o formato action-based:
                { "action": "payment.updated", "data": { "id": "12345" } }

        Returns:
            Dict com chave "msg" descrevendo o resultado do processamento.

        Raises:
            RuntimeError: Se MP_ACCESS_TOKEN não estiver configurado.
        """
        from app.extensions import db
        from app.models.reservas import Reserva, ReservaStatus

        notification_type = notification.get("type") or notification.get("action", "")
        if "payment" not in str(notification_type):
            logger.debug("Webhook: notificação ignorada (type=%s).", notification_type)
            return {"msg": "Notificação ignorada."}

        payment_id = str(
            notification.get("data", {}).get("id", "")
            or notification.get("data_id", "")
        )
        if not payment_id:
            logger.warning("Webhook: payment_id ausente na notificação.")
            return {"msg": "payment_id ausente na notificação."}

        sdk = cls._sdk()
        result = sdk.payment().get(payment_id)
        mp_payment: dict = result.get("response", {})
        mp_status = mp_payment.get("status", "")

        reserva = (
            db.session.query(Reserva)
            .filter(Reserva.payment_id == payment_id, Reserva.deleted_at.is_(None))
            .first()
        )

        if not reserva:
            logger.warning(
                "Webhook: nenhuma Reserva com payment_id=%s encontrada.", payment_id
            )
            return {"msg": f"Reserva com payment_id={payment_id} não encontrada."}

        if mp_status == "approved" and reserva.status != ReservaStatus.PAID:
            approval_date = (
                mp_payment.get("date_approved") or datetime.now(timezone.utc).isoformat()
            )
            amount_paid = float(mp_payment.get("transaction_amount") or reserva.total_amount or 0)
            payment_type = (
                mp_payment.get("payment_type_id")
                or mp_payment.get("payment_method_id")
                or "pix"
            )
            reserva.status = ReservaStatus.PAID
            reserva.payment_data = {
                "transaction_id": payment_id,
                "amount_paid": amount_paid,
                "payment_type": payment_type,
                "approval_date": approval_date,
            }
            db.session.commit()
            logger.info(
                "Webhook: Reserva %d marcada como PAID via payment_id=%s.",
                reserva.id,
                payment_id,
            )
            return {"msg": f"Reserva {reserva.id} atualizada para PAID."}

        if mp_status in ("cancelled", "rejected") and reserva.status not in (
            ReservaStatus.CANCELED,
            ReservaStatus.PAID,
        ):
            reserva.status = ReservaStatus.CANCELED
            db.session.commit()
            logger.info(
                "Webhook: Reserva %d marcada como CANCELED (mp_status=%s).",
                reserva.id,
                mp_status,
            )
            return {
                "msg": f"Reserva {reserva.id} atualizada para CANCELED (mp={mp_status})."
            }

        return {"msg": f"Nenhuma mudança necessária (mp_status={mp_status})."}
