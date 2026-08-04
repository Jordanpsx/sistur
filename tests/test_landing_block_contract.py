# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Teste de contrato — blocos do Landing CMS e tags de revalidação.

Este é o teste que fecha o buraco mais perigoso da arquitetura headless: o
contrato entre Python e TypeScript existe em dois arquivos e nada além deste
teste obriga os dois a concordarem.

Os dois modos de falha que ele previne:

1. Bloco novo em um lado só. Se o Python aceitar um ``type`` que o registry do
   Next.js não conhece, a página publica e renderiza vazia em produção. Se o
   Next.js conhecer um bloco que o Python rejeita, o editor não consegue usá-lo.

2. Drift de tag. Se as tags emitidas pelo trigger não forem exatamente as
   consumidas pelo ``revalidateTag``, o webhook responde 200, nada é
   invalidado, e a página fica presa até o TTL expirar — sem nenhum erro.

Os testes são pulados quando o repositório do Next.js não está presente ao
lado (ex.: rodando só o backend). Em CI, os dois precisam estar no workspace.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.landing_page_service import LandingPageService

_WEB_ROOT = Path(__file__).resolve().parents[2] / "sistur-web"
_REGISTRY = _WEB_ROOT / "src" / "components" / "blocks" / "index.tsx"
_SCHEMA_TS = _WEB_ROOT / "src" / "lib" / "sistur" / "pages.ts"
_TAGS_TS = _WEB_ROOT / "src" / "lib" / "sistur" / "tags.ts"
_SQL = Path(__file__).resolve().parents[1] / "docs" / "landing_cms" / "schema.sql"

_pular = pytest.mark.skipif(
    not _REGISTRY.exists(),
    reason="sistur-web não está presente ao lado deste repositório.",
)


@_pular
def test_registry_do_next_cobre_todos_os_blocos_do_python():
    """Todo tipo aceito pelo backend precisa ter um case no switch do Next."""
    fonte = _REGISTRY.read_text(encoding="utf-8")
    casos = set(re.findall(r'case\s+"([a-z_]+)":', fonte))

    faltando = set(LandingPageService.BLOCK_SCHEMAS) - casos
    assert not faltando, (
        f"Blocos aceitos pelo Python sem componente no Next.js: {sorted(faltando)}. "
        "Uma página com esses blocos renderiza vazia em produção."
    )


@_pular
def test_python_aceita_todos_os_blocos_que_o_next_renderiza():
    """Nenhum componente órfão — o editor precisa conseguir criar o bloco."""
    fonte = _REGISTRY.read_text(encoding="utf-8")
    casos = set(re.findall(r'case\s+"([a-z_]+)":', fonte))

    sobrando = casos - set(LandingPageService.BLOCK_SCHEMAS)
    assert not sobrando, (
        f"Componentes no Next.js que o Python rejeita: {sorted(sobrando)}. "
        "O editor nunca conseguirá publicar esses blocos."
    )


@_pular
def test_zod_declara_os_mesmos_tipos_de_bloco():
    """O schema Zod é a fronteira de fetch — precisa aceitar o mesmo conjunto."""
    fonte = _SCHEMA_TS.read_text(encoding="utf-8")
    literais = set(re.findall(r'z\.literal\("([a-z_]+)"\)', fonte))

    assert literais == set(LandingPageService.BLOCK_SCHEMAS), (
        "Zod e BLOCK_SCHEMAS divergem.\n"
        f"  só no Zod:    {sorted(literais - set(LandingPageService.BLOCK_SCHEMAS))}\n"
        f"  só no Python: {sorted(set(LandingPageService.BLOCK_SCHEMAS) - literais)}"
    )


@_pular
def test_prefixo_de_tag_bate_entre_trigger_e_next():
    """As tags emitidas pelo Postgres precisam ser aceitas por isKnownTag."""
    sql = _SQL.read_text(encoding="utf-8")
    ts = _TAGS_TS.read_text(encoding="utf-8")

    # Tags literais emitidas pelo trigger, ex.: 'page:' || v_row.slug
    emitidas = set(re.findall(r"'([a-z]+:[a-z]*)'", sql))
    assert "page:" in emitidas, "O trigger deixou de emitir a tag 'page:'."
    assert "pages:index" in emitidas, "O trigger deixou de emitir 'pages:index'."

    assert 'startsWith("page:")' in ts, "isKnownTag não aceita mais o prefixo page:."
    assert '"pages:index"' in ts, "isKnownTag não conhece mais pages:index."


def test_bloco_desconhecido_e_rejeitado():
    """Um type fora do registry precisa falhar alto, não ser ignorado."""
    from app.services.landing_page_service import BlockValidationError

    with pytest.raises(BlockValidationError, match="desconhecido"):
        LandingPageService.validar_conteudo(
            {"blocks": [{"type": "banner_maluco", "props": {}}]}
        )


def test_markup_e_rejeitado_em_qualquer_prop():
    from app.services.landing_page_service import BlockValidationError

    with pytest.raises(BlockValidationError, match="markup"):
        LandingPageService.validar_conteudo(
            {"blocks": [{"type": "hero", "props": {"title": "<b>oi</b>"}}]}
        )


def test_href_protocol_relative_e_rejeitado():
    """//evil.com não pode passar como se fosse caminho local."""
    from app.services.landing_page_service import BlockValidationError

    with pytest.raises(BlockValidationError, match="precisa começar com"):
        LandingPageService.validar_conteudo(
            {
                "blocks": [
                    {
                        "type": "cta_banner",
                        "props": {
                            "title": "t",
                            "cta_label": "ir",
                            "cta_href": "//evil.com",
                        },
                    }
                ]
            }
        )


def test_prop_nao_declarada_e_rejeitada():
    from app.services.landing_page_service import BlockValidationError

    with pytest.raises(BlockValidationError, match="não permitidas"):
        LandingPageService.validar_conteudo(
            {"blocks": [{"type": "hero", "props": {"title": "ok", "onclick": "x"}}]}
        )


def test_conteudo_valido_passa():
    limpo = LandingPageService.validar_conteudo(
        {
            "blocks": [
                {"type": "hero", "props": {"title": "Bem-vindo", "cta_href": "/reservar"}},
                {
                    "type": "faq",
                    "props": {"items": [{"question": "Q?", "answer": "A."}]},
                },
            ]
        }
    )
    assert [b["type"] for b in limpo["blocks"]] == ["hero", "faq"]
