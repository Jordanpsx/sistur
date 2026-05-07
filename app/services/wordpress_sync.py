# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
wordpress_sync — Dispatcher assíncrono para atualização de páginas WordPress via REST API.

Arquitetura
-----------
Idêntica ao n8n_sync: cada operação dispara um ``threading.Thread`` daemon que
envia uma requisição HTTP ao WordPress REST API sem bloquear o thread principal.
Todos os erros são capturados silenciosamente e logados — uma falha na sincronização
WordPress jamais deve interromper operações do Sistur.

Pré-requisitos WordPress
------------------------
1. Criar um "Application Password" para o usuário administrador em
   WordPress Admin → Usuários → Perfil → Application Passwords.
2. Configurar as variáveis de ambiente abaixo no .env da VPS.

Variáveis de ambiente
---------------------
WP_API_URL      — Base URL do WordPress REST API, sem barra final.
                  Exemplo: http://cachoeira-wordpress-test (dentro do Docker) ou
                           https://cachoeiradogirassol.com.br (produção).
                  Se não configurada, todos os pushes são ignorados silenciosamente.
WP_API_USER     — Usuário WordPress com permissão de editar páginas.
WP_API_PASSWORD — Application Password gerada no painel WordPress (formato: xxxx xxxx ...).

Matching de página
------------------
O push usa o slug do Informativo para localizar a página WordPress correspondente:
  GET {WP_API_URL}/wp-json/wp/v2/pages?slug={slug}&_fields=id
  → obtém o ID da página → PUT {WP_API_URL}/wp-json/wp/v2/pages/{id}

Se nenhuma página for encontrada com o slug, o push é ignorado silenciosamente
e um aviso é emitido no log para que o operador crie a página no WordPress primeiro.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

logger = logging.getLogger(__name__)

_WP_API_URL: str = os.environ.get("WP_API_URL", "").rstrip("/")
_WP_API_USER: str = os.environ.get("WP_API_USER", "")
_WP_API_PASSWORD: str = os.environ.get("WP_API_PASSWORD", "")
_TIMEOUT: int = 10


def _push_worker(slug: str, title: str, content: str) -> None:
    """Localiza a página WordPress pelo slug e atualiza título e conteúdo.

    Executa em thread daemon — nunca bloqueia o thread principal do Flask.
    Todos os erros são logados silenciosamente; jamais propagam exceções.

    Args:
        slug: Slug do Informativo, usado para localizar a página WordPress.
        title: Título a gravar na página WordPress.
        content: Conteúdo HTML a gravar na página WordPress.
    """
    if not _WP_API_URL:
        logger.debug("WP_API_URL não configurado — push WordPress ignorado.")
        return

    if not _WP_API_USER or not _WP_API_PASSWORD:
        logger.warning("WP_API_USER / WP_API_PASSWORD não configurados — push WordPress ignorado.")
        return

    try:
        import requests  # noqa: PLC0415

        auth = (_WP_API_USER, _WP_API_PASSWORD)
        base = f"{_WP_API_URL}/wp-json/wp/v2"

        # 1. Localiza a página pelo slug
        resp_search = requests.get(
            f"{base}/pages",
            params={"slug": slug, "_fields": "id,slug,title"},
            auth=auth,
            timeout=_TIMEOUT,
        )
        resp_search.raise_for_status()
        pages = resp_search.json()

        if not pages:
            logger.warning(
                "wordpress_sync: nenhuma página encontrada com slug='%s'. "
                "Crie a página no WordPress com esse slug antes de ativar sync_wordpress.",
                slug,
            )
            return

        page_id: int = pages[0]["id"]

        # 2. Atualiza título e conteúdo
        resp_update = requests.put(
            f"{base}/pages/{page_id}",
            json={"title": title, "content": content},
            auth=auth,
            timeout=_TIMEOUT,
        )
        resp_update.raise_for_status()
        logger.info(
            "wordpress_sync: página id=%d (slug='%s') atualizada → HTTP %s",
            page_id,
            slug,
            resp_update.status_code,
        )

    except Exception:
        logger.warning(
            "wordpress_sync falhou (silencioso): slug='%s' url='%s'",
            slug,
            _WP_API_URL,
            exc_info=True,
        )


def push_page(slug: str, title: str, content: str) -> None:
    """Envia título e conteúdo para a página WordPress correspondente ao slug.

    Executa em thread daemon para não bloquear o request Flask.
    Se WP_API_URL não estiver configurada, a chamada é um no-op silencioso.

    Args:
        slug: Slug do Informativo e da página WordPress de destino.
        title: Título a gravar na página WordPress.
        content: Conteúdo HTML a gravar na página WordPress.
    """
    if not _WP_API_URL:
        return

    t = threading.Thread(
        target=_push_worker,
        args=(slug, title, content),
        daemon=True,
        name=f"wp-sync-{slug}",
    )
    t.start()
