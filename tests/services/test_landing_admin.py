# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes da edição bloco a bloco do Landing CMS.

Cobre o caminho que a tela do admin usa: montar um bloco a partir dos campos
achatados do formulário, gravar, reordenar, remover e o travamento otimista.

O que estes testes protegem, concretamente:
  - o achatamento ``<prop>__<i>__<campo>`` remontar na ordem certa;
  - campo em branco não virar string vazia gravada;
  - duas abas abertas não se sobrescreverem em silêncio;
  - toda gravação continuar passando por ``validar_conteudo``.
"""

from __future__ import annotations

import pytest

from app.core.models import AuditAction, AuditLog
from app.services.landing_page_service import (
    BlockValidationError,
    LandingPageService as S,
)


@pytest.fixture
def pagina(app, db):
    """Cria uma página de rascunho com um hero e uma tabela de valores."""
    with app.app_context():
        S.salvar_conteudo(
            "teste",
            {
                "blocks": [
                    {"type": "hero", "props": {"title": "Bem-vindo"}},
                    {
                        "type": "price_table",
                        "props": {
                            "title": "Valores",
                            "rows": [
                                {"slug": "day-use-inteira", "label": "Adulto",
                                 "dia": "semana"},
                            ],
                        },
                    },
                ]
            },
            ator_id=1,
        )
        yield "teste"


def _blocos(slug: str) -> list[dict]:
    return S.obter_para_edicao(slug).content_jsonb["blocks"]


class TestBlocoDeFormulario:
    def test_props_simples(self, app, db):
        with app.app_context():
            b = S.bloco_de_formulario(
                "hero", {"title": "Olá", "subtitle": "  mundo  ", "cta_href": "/reservar/"}
            )
            assert b == {
                "type": "hero",
                "props": {
                    "title": "Olá",
                    "subtitle": "mundo",
                    "cta_href": "/reservar/",
                },
            }

    def test_campo_vazio_e_descartado(self, app, db):
        """Prop opcional em branco não deve virar "" gravado.

        Um "" em `subtitle` renderizaria um parágrafo vazio no site, que é
        diferente de a prop simplesmente não existir.
        """
        with app.app_context():
            b = S.bloco_de_formulario("hero", {"title": "Olá", "subtitle": "   "})
            assert "subtitle" not in b["props"]

    def test_lista_remonta_na_ordem(self, app, db):
        with app.app_context():
            b = S.bloco_de_formulario(
                "price_table",
                {
                    "title": "Valores",
                    "rows__0__slug": "a", "rows__0__label": "Primeiro", "rows__0__dia": "semana",
                    "rows__2__slug": "c", "rows__2__label": "Terceiro", "rows__2__dia": "feriado",
                    "rows__1__slug": "b", "rows__1__label": "Segundo", "rows__1__dia": "fds",
                },
            )
            assert [r["label"] for r in b["props"]["rows"]] == ["Primeiro", "Segundo", "Terceiro"]

    def test_item_totalmente_vazio_some(self, app, db):
        """Apagar todos os campos de uma linha é a forma de removê-la sem JS."""
        with app.app_context():
            b = S.bloco_de_formulario(
                "price_table",
                {
                    "rows__0__slug": "a", "rows__0__label": "Fica", "rows__0__dia": "semana",
                    "rows__1__slug": "", "rows__1__label": "  ", "rows__1__dia": "",
                },
            )
            assert len(b["props"]["rows"]) == 1

    def test_paragrafos_por_linha(self, app, db):
        with app.app_context():
            b = S.bloco_de_formulario(
                "rich_text", {"paragraphs": "um\n\n  dois  \n\ntrês\n"}
            )
            assert b["props"]["paragraphs"] == ["um", "dois", "três"]

    def test_tipo_desconhecido(self, app, db):
        with app.app_context():
            with pytest.raises(BlockValidationError, match="desconhecido"):
                S.bloco_de_formulario("carrossel", {})

    def test_numero_invalido(self, app, db):
        with app.app_context():
            with pytest.raises(BlockValidationError, match="número inteiro"):
                S.bloco_de_formulario("gallery", {"resource_id": "abc"})


class TestSalvarBloco:
    def test_grava_e_audita(self, app, db, pagina):
        with app.app_context():
            versao = S.obter_para_edicao(pagina).content_version
            S.salvar_bloco(
                pagina,
                0,
                {"type": "hero", "props": {"title": "Novo título"}},
                versao_esperada=versao,
                ator_id=1,
            )
            assert _blocos(pagina)[0]["props"]["title"] == "Novo título"
            assert (
                db.session.query(AuditLog)
                .filter_by(action=AuditAction.update, module="landing_pages")
                .count()
                >= 1
            )

    def test_nao_toca_nos_outros_blocos(self, app, db, pagina):
        with app.app_context():
            S.salvar_bloco(
                pagina, 0, {"type": "hero", "props": {"title": "X"}}, ator_id=1
            )
            assert _blocos(pagina)[1]["type"] == "price_table"
            assert _blocos(pagina)[1]["props"]["rows"][0]["label"] == "Adulto"

    def test_indice_inexistente(self, app, db, pagina):
        with app.app_context():
            with pytest.raises(BlockValidationError, match="não existe"):
                S.salvar_bloco(pagina, 9, {"type": "hero", "props": {"title": "X"}}, ator_id=1)

    def test_bloco_invalido_e_rejeitado(self, app, db, pagina):
        """A validação de conteúdo continua valendo na edição por bloco."""
        with app.app_context():
            with pytest.raises(BlockValidationError):
                S.salvar_bloco(pagina, 0, {"type": "hero", "props": {}}, ator_id=1)

    def test_markup_rejeitado(self, app, db, pagina):
        with app.app_context():
            with pytest.raises(BlockValidationError):
                S.salvar_bloco(
                    pagina,
                    0,
                    {"type": "hero", "props": {"title": "<script>alert(1)</script>"}},
                    ator_id=1,
                )

    def test_versao_desatualizada_bloqueia(self, app, db, pagina):
        """Duas abas abertas: a segunda a salvar não pode apagar a primeira."""
        with app.app_context():
            versao_aba_antiga = S.obter_para_edicao(pagina).content_version
            S.salvar_bloco(pagina, 0, {"type": "hero", "props": {"title": "Aba 1"}}, ator_id=1)

            with pytest.raises(BlockValidationError, match="alterada por outra pessoa"):
                S.salvar_bloco(
                    pagina,
                    0,
                    {"type": "hero", "props": {"title": "Aba 2"}},
                    versao_esperada=versao_aba_antiga,
                    ator_id=1,
                )
            assert _blocos(pagina)[0]["props"]["title"] == "Aba 1"


class TestAdicionarRemoverMover:
    def test_adiciona_no_fim(self, app, db, pagina):
        with app.app_context():
            _, indice = S.adicionar_bloco(pagina, "faq", ator_id=1)
            assert indice == 2
            assert _blocos(pagina)[2]["type"] == "faq"

    def test_bloco_novo_ja_e_valido(self, app, db, pagina):
        """Um bloco recém-criado precisa passar na própria validação.

        Se nascesse vazio, `adicionar_bloco` gravaria conteúdo que
        `validar_conteudo` recusa — e a página ficaria impossível de salvar.
        """
        with app.app_context():
            for tipo in S.BLOCK_SCHEMAS:
                S.adicionar_bloco(pagina, tipo, ator_id=1)
            S.validar_conteudo({"blocks": _blocos(pagina)})

    def test_tipo_desconhecido(self, app, db, pagina):
        with app.app_context():
            with pytest.raises(BlockValidationError, match="desconhecido"):
                S.adicionar_bloco(pagina, "carrossel", ator_id=1)

    def test_remove(self, app, db, pagina):
        with app.app_context():
            S.remover_bloco(pagina, 0, ator_id=1)
            blocos = _blocos(pagina)
            assert len(blocos) == 1
            assert blocos[0]["type"] == "price_table"

    def test_move_para_baixo(self, app, db, pagina):
        with app.app_context():
            S.mover_bloco(pagina, 0, 1, ator_id=1)
            assert [b["type"] for b in _blocos(pagina)] == ["price_table", "hero"]

    def test_mover_fora_da_ponta_e_ignorado(self, app, db, pagina):
        """Subir o primeiro bloco não é erro — o botão só não faz nada."""
        with app.app_context():
            S.mover_bloco(pagina, 0, -1, ator_id=1)
            assert [b["type"] for b in _blocos(pagina)] == ["hero", "price_table"]


class TestListarParaAdmin:
    def test_inclui_rascunho(self, app, db, pagina):
        """A tela precisa enxergar o que ainda não foi publicado."""
        with app.app_context():
            slugs = [p.slug for p in S.listar_para_admin()]
            assert "teste" in slugs
            assert S.obter_publicada("teste") is None
