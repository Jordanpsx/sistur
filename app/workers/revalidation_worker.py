# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Revalidation worker — drena o outbox e avisa o Next.js.

    python -m app.workers.revalidation_worker

⚠️  ESTE PROCESSO NÃO PODE RODAR DENTRO DO GUNICORN.

    O Sistur sobe com ``gunicorn -k eventlet --workers 1`` e ``wsgi.py`` chama
    ``eventlet.monkey_patch()``. O psycopg[binary] fala com o Postgres através
    do libpq (socket em C), que o eventlet NÃO consegue instrumentar. Um
    ``LISTEN`` bloqueante dentro do worker do gunicorn bloquearia a única
    greenthread do processo e o ERP inteiro congelaria — não só as landing
    pages. Por isso este módulo roda em um container próprio, com sua própria
    conexão, sem eventlet.

Desenho:
    * O outbox é a fonte da verdade (durável, escrito na mesma transação).
    * O NOTIFY é apenas um despertador. Se ninguém estiver escutando, ele se
      perde — e o poll de segurança (POLL_INTERVAL) cobre o buraco.
    * SELECT ... FOR UPDATE SKIP LOCKED permite mais de uma réplica sem
      entrega duplicada.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import select
import signal
import sys
import time
import uuid
from typing import Any

import psycopg
import requests

logger = logging.getLogger("revalidation_worker")

DATABASE_URL = os.environ.get("DATABASE_URL", "")
REVALIDATE_URL = os.environ.get("REVALIDATE_URL", "")
REVALIDATE_SECRET = os.environ.get("REVALIDATE_SECRET", "")

CHANNEL = "sistur_revalidate"
BATCH_SIZE = int(os.environ.get("REVALIDATE_BATCH_SIZE", "100"))
POLL_INTERVAL = float(os.environ.get("REVALIDATE_POLL_INTERVAL", "15"))
HTTP_TIMEOUT = float(os.environ.get("REVALIDATE_HTTP_TIMEOUT", "10"))
MAX_ATTEMPTS = int(os.environ.get("REVALIDATE_MAX_ATTEMPTS", "12"))

# UUID namespace fixo — batch_id determinístico para o mesmo conjunto de
# eventos, de modo que um reenvio após timeout seja deduplicado no Next.js.
_BATCH_NS = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")

_CLAIM_SQL = """
    SELECT id, event_id, tags, paths, attempts
    FROM sistur_revalidation_outbox
    WHERE delivered_at IS NULL
      AND next_attempt_at <= now()
      AND attempts < %(max_attempts)s
    ORDER BY id
    LIMIT %(limit)s
    FOR UPDATE SKIP LOCKED
"""

_MARK_DELIVERED_SQL = """
    UPDATE sistur_revalidation_outbox
    SET delivered_at = now(), last_error = NULL
    WHERE id = ANY(%(ids)s)
"""

# Backoff exponencial limitado a ~1h, calculado no banco para evitar drift de
# relógio entre o worker e o Postgres.
_MARK_FAILED_SQL = """
    UPDATE sistur_revalidation_outbox
    SET attempts = attempts + 1,
        last_error = %(erro)s,
        next_attempt_at = now() + (LEAST(power(2, attempts)::int, 3600) || ' seconds')::interval
    WHERE id = ANY(%(ids)s)
"""

_parar = False


def _handle_sigterm(_signum: int, _frame: Any) -> None:
    global _parar
    _parar = True
    logger.info("Sinal recebido — encerrando após o lote atual.")


def _assinar(corpo: bytes) -> str:
    return hmac.new(REVALIDATE_SECRET.encode(), corpo, hashlib.sha256).hexdigest()


def _entregar(tags: list[str], paths: list[str], event_ids: list[str]) -> None:
    """POST assinado para o Next.js. Levanta em qualquer falha."""
    batch_id = str(uuid.uuid5(_BATCH_NS, ",".join(sorted(event_ids))))
    corpo = json.dumps(
        {"batch_id": batch_id, "tags": tags, "paths": paths},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()

    resp = requests.post(
        REVALIDATE_URL,
        data=corpo,
        headers={
            "Content-Type": "application/json",
            "X-Sistur-Signature": _assinar(corpo),
        },
        timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()


def drenar(conn: psycopg.Connection) -> int:
    """Processa um lote do outbox. Retorna quantas linhas foram tratadas."""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(_CLAIM_SQL, {"limit": BATCH_SIZE, "max_attempts": MAX_ATTEMPTS})
            linhas = cur.fetchall()
            if not linhas:
                return 0

            ids = [r[0] for r in linhas]
            event_ids = [str(r[1]) for r in linhas]

            # Coalescing: 200 itens editados em massa geram 200 linhas, mas
            # apenas um POST com a união das tags. Sem isso, uma edição em lote
            # vira uma tempestade de webhooks contra o Next.js.
            tags = sorted({t for r in linhas for t in (r[2] or [])})
            paths = sorted({p for r in linhas for p in (r[3] or [])})

            try:
                _entregar(tags, paths, event_ids)
            except Exception as exc:  # noqa: BLE001 — qualquer falha é retentável
                logger.warning("Falha ao entregar %d evento(s): %s", len(ids), exc)
                cur.execute(_MARK_FAILED_SQL, {"ids": ids, "erro": str(exc)[:500]})
                return len(ids)

            cur.execute(_MARK_DELIVERED_SQL, {"ids": ids})
            logger.info("Revalidado: %d evento(s), tags=%s", len(ids), tags)
            return len(ids)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    faltando = [
        nome
        for nome, valor in (
            ("DATABASE_URL", DATABASE_URL),
            ("REVALIDATE_URL", REVALIDATE_URL),
            ("REVALIDATE_SECRET", REVALIDATE_SECRET),
        )
        if not valor
    ]
    if faltando:
        logger.error("Variáveis obrigatórias ausentes: %s", ", ".join(faltando))
        return 1

    signal.signal(signal.SIGTERM, _handle_sigterm)
    signal.signal(signal.SIGINT, _handle_sigterm)

    # psycopg fala "postgresql://" — o prefixo do SQLAlchemy precisa cair.
    dsn = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")

    while not _parar:
        try:
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute(f"LISTEN {CHANNEL}")
                logger.info("Escutando '%s' (poll de segurança: %ss)", CHANNEL, POLL_INTERVAL)

                # Drena o que ficou pendente enquanto o worker estava fora do ar.
                while drenar(conn) > 0 and not _parar:
                    pass

                while not _parar:
                    # select() acorda no NOTIFY; o timeout garante o poll de
                    # segurança para os NOTIFYs perdidos.
                    pronto = select.select([conn.fileno()], [], [], POLL_INTERVAL)[0]
                    if pronto:
                        conn.execute("SELECT 1")  # drena as notificações pendentes
                        notificacoes = list(conn.notifies(timeout=0))
                        logger.debug("Acordado por %d notificação(ões)", len(notificacoes))

                    while drenar(conn) > 0 and not _parar:
                        pass

        except Exception as exc:  # noqa: BLE001 — reconecta em qualquer erro
            if _parar:
                break
            logger.error("Erro de conexão (%s) — reconectando em 5s", exc)
            time.sleep(5)

    logger.info("Worker encerrado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
