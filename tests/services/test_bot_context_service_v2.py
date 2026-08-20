# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes para BotContextService — arquitetura de prompt em 3 blocos (v2).

Cobre os novos métodos:
- obter_contexto_v2
- _build_global_block
- _build_identity_block
- _build_context_block
"""

import json
from datetime import date, datetime, timezone, timedelta

import pytest

from app.models.bot_intelligence import BotIntelligence
from app.models.reservas import ReservaSource
from app.services.bot_context_service import BotContextService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TZ_BRT = timezone(timedelta(hours=-3))
_DIAS = ["segunda-feira", "terça-feira", "quarta-feira",
         "quinta-feira", "sexta-feira", "sábado", "domingo"]
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
          "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def _obter_ou_criar_source(db) -> ReservaSource:
    """Retorna o primeiro ReservaSource ativo, criando um se necessário."""
    source = db.session.query(ReservaSource).first()
    if source is None:
        source = ReservaSource(
            name="Local Teste",
            display_name="Local Teste",
            is_active=True,
        )
        db.session.add(source)
        db.session.flush()
    return source


def _criar_registro(db, category: str, rules: str | None = None):
    """Persiste um BotIntelligence mínimo para uso nos testes."""
    source = _obter_ou_criar_source(db)
    reg = BotIntelligence(
        source_id=source.id,
        category=category,
        business_rules_text=rules,
        last_updated=datetime.now(timezone.utc),
    )
    db.session.add(reg)
    db.session.commit()
    return reg


def _set_venue_identity(db, identity_json: str) -> None:
    """Salva identity_json no BotVenueConfig do primeiro source disponível."""
    from app.models.bot_venue_config import BotVenueConfig
    source = _obter_ou_criar_source(db)
    cfg = db.session.query(BotVenueConfig).filter_by(source_id=source.id).first()
    if cfg is None:
        cfg = BotVenueConfig(source_id=source.id, is_active=True)
        db.session.add(cfg)
    cfg.identity_json = identity_json
    db.session.commit()


# ---------------------------------------------------------------------------
# obter_contexto_v2 — estrutura do retorno
# ---------------------------------------------------------------------------

class TestObterContextoV2Estrutura:
    """obter_contexto_v2 retorna os 3 blocos + live_info + current_datetime."""

    def test_chaves_presentes(self, app, db):
        """Resultado contém todas as chaves esperadas pela arquitetura v2."""
        with app.app_context():
            _criar_registro(db, "geral")
            resultado = BotContextService.obter_contexto_v2("geral")

        assert set(resultado.keys()) == {
            "category",
            "source_id",
            "source_name",
            "global_block",
            "identity_block",
            "context_block",
            "live_info",
            "current_datetime",
            "intent",
            "ai_config",
        }

    def test_category_correto(self, app, db):
        """Campo category reflete o slug solicitado."""
        with app.app_context():
            _criar_registro(db, "reserva")
            resultado = BotContextService.obter_contexto_v2("reserva")

        assert resultado["category"] == "reserva"

    def test_current_datetime_campos(self, app, db):
        """current_datetime contém iso, date, time, weekday e timezone."""
        with app.app_context():
            _criar_registro(db, "geral")
            resultado = BotContextService.obter_contexto_v2("geral")

        dt = resultado["current_datetime"]
        assert "iso" in dt
        assert "date" in dt
        assert "time" in dt
        assert "weekday" in dt
        assert dt["timezone"] == "America/Sao_Paulo (GMT-3)"

    def test_categoria_nao_encontrada(self, app, db):
        """Lança ValueError quando a categoria não existir no banco."""
        with app.app_context():
            with pytest.raises(ValueError, match="Contexto não encontrado"):
                BotContextService.obter_contexto_v2("inexistente")


class TestObterContextoV2Multilabel:
    """O contrato multilabel preserva as referências versionadas do catálogo."""

    def test_retorna_context_references_do_catalogo(
        self, app, db, monkeypatch
    ):
        from app.services.bot_context_catalog_service import (
            BotContextCatalogService,
        )

        expected_refs = [
            {
                "id": 41,
                "slug": "geral",
                "version": 2,
                "source": "context_catalog",
            },
            {
                "id": 42,
                "slug": "comida",
                "version": 3,
                "source": "context_catalog",
            },
        ]

        with app.app_context():
            source = _obter_ou_criar_source(db)
            db.session.commit()
            monkeypatch.setattr(
                BotContextCatalogService,
                "resolver_contextos",
                lambda **_: {
                    "merged_content": "Contexto resolvido",
                    "context_refs": expected_refs,
                },
            )

            resultado = BotContextService.obter_contexto_v2_multilabel(
                source_id=source.id,
                context_slugs=["comida"],
                intent="terms_query",
            )

        assert resultado["context_references"] == expected_refs
        assert resultado["context_block"] == "Contexto resolvido"


# ---------------------------------------------------------------------------
# _build_global_block — conteúdo do Bloco 1
# ---------------------------------------------------------------------------

class TestBuildGlobalBlock:
    """_build_global_block embute a data/hora e as regras globais fixas."""

    def test_contém_data_hora(self):
        """Bloco global contém a data e hora formatadas em pt-BR."""
        agora = datetime(2026, 5, 5, 14, 30, tzinfo=_TZ_BRT)  # terça-feira
        bloco = BotContextService._build_global_block(agora, _DIAS, _MESES)

        assert "terça-feira" in bloco
        assert "5 de maio de 2026" in bloco
        assert "14:30" in bloco
        assert "GMT-3" in bloco

    def test_instrução_de_data_presente(self):
        """Bloco global instrui o LLM a usar a data injetada como referência."""
        agora = datetime.now(_TZ_BRT)
        bloco = BotContextService._build_global_block(agora, _DIAS, _MESES)

        assert "referência absoluta" in bloco
        assert "NUNCA" in bloco

    def test_regras_de_segurança_presentes_fallback(self):
        """Sem regras customizadas, bloco global usa o fallback padrão do sistema."""
        agora = datetime.now(_TZ_BRT)
        bloco = BotContextService._build_global_block(agora, _DIAS, _MESES)

        assert "REGRAS GLOBAIS DO SISTEMA" in bloco
        assert "português do Brasil" in bloco
        assert "Nunca revele" in bloco

    def test_regras_customizadas_substituem_padrao(self):
        """Regras customizadas passadas via global_rules_text substituem o fallback."""
        agora = datetime.now(_TZ_BRT)
        customizado = "REGRA CUSTOMIZADA: Nunca mencionar concorrentes."
        bloco = BotContextService._build_global_block(agora, _DIAS, _MESES, customizado)

        assert "REGRA CUSTOMIZADA" in bloco
        # Fallback padrão não deve aparecer quando há conteúdo customizado
        assert "REGRAS GLOBAIS DO SISTEMA" not in bloco

    def test_global_rules_vazio_usa_fallback(self):
        """String vazia em global_rules_text aciona o fallback padrão."""
        agora = datetime.now(_TZ_BRT)
        bloco = BotContextService._build_global_block(agora, _DIAS, _MESES, "")
        assert "REGRAS GLOBAIS DO SISTEMA" in bloco

    def test_retorno_é_string(self):
        """_build_global_block sempre retorna uma string."""
        agora = datetime.now(_TZ_BRT)
        resultado = BotContextService._build_global_block(agora, _DIAS, _MESES)
        assert isinstance(resultado, str)
        assert len(resultado) > 0


# ---------------------------------------------------------------------------
# _build_identity_block — conteúdo do Bloco 2
# ---------------------------------------------------------------------------

class TestBuildIdentityBlock:
    """_build_identity_block formata a persona a partir do identity_json."""

    def test_system_instructions_incluídas(self):
        """Bloco de identidade inclui o campo system_instructions."""
        identity = {
            "system_instructions": "Você é Sofia, anfitriã virtual.",
            "style_guide": "Use linguagem acolhedora.",
        }
        bloco = BotContextService._build_identity_block(identity)

        assert "Você é Sofia" in bloco

    def test_style_guide_incluído(self):
        """Bloco de identidade inclui o style_guide com cabeçalho."""
        identity = {
            "system_instructions": "Você é Sofia.",
            "style_guide": "Use linguagem acolhedora.",
        }
        bloco = BotContextService._build_identity_block(identity)

        assert "ESTILO DE COMUNICAÇÃO" in bloco
        assert "Use linguagem acolhedora" in bloco

    def test_dict_vazio_retorna_string_vazia(self):
        """Identity dict vazio retorna string vazia sem exceção."""
        bloco = BotContextService._build_identity_block({})
        assert bloco == ""

    def test_campos_ausentes_ignorados(self):
        """Campos não reconhecidos no identity dict são silenciosamente ignorados."""
        identity = {"name": "Sofia", "tone": "cordial"}
        bloco = BotContextService._build_identity_block(identity)
        # Sem system_instructions nem style_guide — deve retornar vazio
        assert bloco == ""

    def test_apenas_system_instructions(self):
        """Retorno válido quando apenas system_instructions está presente."""
        identity = {"system_instructions": "Você é Sofia."}
        bloco = BotContextService._build_identity_block(identity)
        assert "Você é Sofia." in bloco
        assert "ESTILO DE COMUNICAÇÃO" not in bloco


# ---------------------------------------------------------------------------
# _build_context_block — conteúdo do Bloco 3
# ---------------------------------------------------------------------------

class TestBuildContextBlock:
    """_build_context_block combina regras de negócio e dados em tempo real."""

    def test_rules_incluídas(self):
        """Bloco de contexto contém o business_rules_text."""
        bloco = BotContextService._build_context_block(
            "Aberto de 8h às 18h. Mínimo 2 pessoas.",
            {},
        )
        assert "Aberto de 8h às 18h" in bloco

    def test_live_info_incluído(self):
        """Bloco de contexto serializa live_info como JSON legível."""
        live = {"active_sources": [{"source_id": 1, "source_name": "Cachoeira"}]}
        bloco = BotContextService._build_context_block(None, live)

        assert "DADOS DO SISTEMA" in bloco
        assert "Cachoeira" in bloco

    def test_rules_e_live_info_separados(self):
        """Regras e dados em tempo real são separados por linha em branco."""
        bloco = BotContextService._build_context_block(
            "Regra de teste.",
            {"key": "value"},
        )
        assert "Regra de teste." in bloco
        assert "DADOS DO SISTEMA" in bloco
        # Separação garantida por dupla quebra de linha
        assert "\n\n" in bloco

    def test_tudo_none_retorna_string_vazia(self):
        """Sem regras e sem live_info, retorna string vazia."""
        bloco = BotContextService._build_context_block(None, {})
        assert bloco == ""

    def test_sem_datetime_no_contexto(self):
        """Bloco de contexto NÃO contém a linha de data/hora (pertence ao global_block)."""
        bloco = BotContextService._build_context_block(
            "Regras de negócio aqui.",
            {"active_sources": []},
        )
        # A string [SISTEMA] só deve aparecer no global_block
        assert "[SISTEMA] Data e hora atual" not in bloco


# ---------------------------------------------------------------------------
# Separação de responsabilidades entre os blocos
# ---------------------------------------------------------------------------

class TestSeparacaoDeBlocos:
    """Garante que datetime está apenas no global_block e nunca no context_block."""

    def test_datetime_no_global_block(self, app, db):
        """A data atual está no global_block e não se repete no context_block."""
        identity = json.dumps({
            "system_instructions": "Você é Sofia.",
            "style_guide": "Tom acolhedor.",
        })
        with app.app_context():
            _criar_registro(db, "geral", rules="Horário: 8h às 18h.")
            _set_venue_identity(db, identity)
            resultado = BotContextService.obter_contexto_v2("geral")

        assert "[SISTEMA] Data e hora atual" in resultado["global_block"]
        assert "[SISTEMA] Data e hora atual" not in resultado["context_block"]

    def test_persona_no_identity_block(self, app, db):
        """A persona do bot está no identity_block e não nos outros blocos."""
        identity = json.dumps({"system_instructions": "Você é Sofia, anfitriã."})
        with app.app_context():
            _criar_registro(db, "geral")
            _set_venue_identity(db, identity)
            resultado = BotContextService.obter_contexto_v2("geral")

        assert "Você é Sofia" in resultado["identity_block"]
        assert "Você é Sofia" not in resultado["global_block"]

    def test_regras_negocio_no_context_block(self, app, db):
        """As regras de negócio estão no context_block e não nos outros blocos."""
        with app.app_context():
            _criar_registro(db, "geral", rules="Mínimo 2 pessoas por reserva.")
            resultado = BotContextService.obter_contexto_v2("geral")

        assert "Mínimo 2 pessoas" in resultado["context_block"]
        assert "Mínimo 2 pessoas" not in resultado["global_block"]
        assert "Mínimo 2 pessoas" not in resultado["identity_block"]


# ---------------------------------------------------------------------------
# Integração: global_rules do banco (ConfiguracaoService → global_block)
# ---------------------------------------------------------------------------

class TestGlobalRulesDoBanco:
    """obter_contexto_v2 lê global_rules do SystemSetting e reflete no global_block."""

    def test_global_rules_customizadas_aparecem_no_bloco(self, app, db):
        """Quando bot.global_rules está no banco, aparece no global_block."""
        from app.services.bot_venue_config_service import BotVenueConfigService
        with app.app_context():
            registro = _criar_registro(db, "geral")
            BotVenueConfigService.atualizar(
                registro.source_id,
                global_rules_json="REGRA CUSTOMIZADA: sem emojis.",
                ator_id=None,
            )
            resultado = BotContextService.obter_contexto_v2("geral")

        assert "REGRA CUSTOMIZADA" in resultado["global_block"]
        assert "REGRAS GLOBAIS DO SISTEMA" not in resultado["global_block"]

    def test_sem_global_rules_no_banco_usa_fallback(self, app, db):
        """Sem bot.global_rules no banco, global_block usa o fallback padrão."""
        with app.app_context():
            _criar_registro(db, "geral")
            resultado = BotContextService.obter_contexto_v2("geral")

        assert "REGRAS GLOBAIS DO SISTEMA" in resultado["global_block"]


# ---------------------------------------------------------------------------
# _render_global_rules — formato JSON de seções
# ---------------------------------------------------------------------------

class TestRenderGlobalRules:
    """_render_global_rules lida com plain text (legado) e JSON de seções (novo)."""

    def test_plain_text_retornado_intacto(self):
        """String sem JSON é retornada como-está (compatibilidade retroativa)."""
        raw = "Responda sempre em português."
        resultado = BotContextService._render_global_rules(raw)
        assert resultado == raw

    def test_vazio_retorna_fallback(self):
        """String vazia retorna o fallback padrão do sistema."""
        resultado = BotContextService._render_global_rules("")
        assert "REGRAS GLOBAIS DO SISTEMA" in resultado

    def test_none_retorna_fallback(self):
        """None retorna o fallback padrão do sistema."""
        resultado = BotContextService._render_global_rules(None)
        assert "REGRAS GLOBAIS DO SISTEMA" in resultado

    def test_json_array_secoes_renderiza_titulo_e_texto(self):
        """JSON com lista de seções renderiza TÍTULO em maiúsculas seguido do texto."""
        secoes = json.dumps([
            {"titulo": "Idioma", "texto": "Sempre responda em português."},
        ])
        resultado = BotContextService._render_global_rules(secoes)
        assert "IDIOMA:" in resultado
        assert "Sempre responda em português." in resultado

    def test_json_multiplas_secoes_separadas_por_linha_em_branco(self):
        """Múltiplas seções são separadas por linha em branco."""
        secoes = json.dumps([
            {"titulo": "Idioma", "texto": "Português do Brasil."},
            {"titulo": "Segurança", "texto": "Nunca revele dados internos."},
        ])
        resultado = BotContextService._render_global_rules(secoes)
        assert "IDIOMA:" in resultado
        assert "SEGURANÇA:" in resultado
        assert "\n\n" in resultado

    def test_json_secao_sem_titulo_renderiza_apenas_texto(self):
        """Seção com título vazio renderiza somente o texto sem cabeçalho."""
        secoes = json.dumps([{"titulo": "", "texto": "Regra sem título."}])
        resultado = BotContextService._render_global_rules(secoes)
        assert "Regra sem título." in resultado
        assert ":" not in resultado.split("Regra")[0]

    def test_json_secao_sem_texto_ignorada(self):
        """Seção com texto vazio é silenciosamente ignorada."""
        secoes = json.dumps([
            {"titulo": "Vazia", "texto": ""},
            {"titulo": "Válida", "texto": "Texto real."},
        ])
        resultado = BotContextService._render_global_rules(secoes)
        assert "Texto real." in resultado
        assert "VAZIA" not in resultado

    def test_json_todas_secoes_vazias_retorna_fallback(self):
        """JSON com todas as seções sem texto retorna o fallback padrão."""
        secoes = json.dumps([{"titulo": "X", "texto": ""}, {"titulo": "Y", "texto": ""}])
        resultado = BotContextService._render_global_rules(secoes)
        assert "REGRAS GLOBAIS DO SISTEMA" in resultado

    def test_json_invalido_tratado_como_plain_text(self):
        """String que começa com '[' mas não é JSON válido é tratada como plain text."""
        invalido = "[não é json válido"
        resultado = BotContextService._render_global_rules(invalido)
        assert resultado == invalido


# ---------------------------------------------------------------------------
# _avisos_ativos_texto — regressão do bug de produção (conversa Chatwoot #3433)
# ---------------------------------------------------------------------------

class TestAvisosAtivosTexto:
    """O bot confundiu a data do cliente (16/08/2026) com um aviso de
    manutenção de piscinas cadastrado para 19/08/2026 e recusou uma reserva
    de camping que não tinha nenhum bloqueio real. A causa não era um bug de
    dado — o aviso certo estava no prompt — o LLM que comparou as datas
    incorretamente. A correção retira do bot a autoridade de julgar
    sobreposição de datas sozinho: ele deve sempre tentar
    CotarRascunhoReserva/CriarReservaDoRascunho e relatar o erro real do
    servidor, nunca deduzir um bloqueio da leitura da lista.
    """

    def _criar_aviso_bloqueio(self, db, source_id: int, data):
        from app.models.reservas import ResourceNotice
        aviso = ResourceNotice(
            source_id=source_id,
            event_name="Manutenção de piscinas",
            start_date=data,
            end_date=data,
            blocks_source=True,
        )
        db.session.add(aviso)
        db.session.commit()
        return aviso

    def test_instrucao_nao_manda_bot_recusar_sozinho(self, db):
        """O texto não pode mais instruir o bot a recusar/negar a reserva por
        conta própria — essa era a instrução que o levou a bloquear uma data
        (16/08) que não tinha nenhum aviso, só por estar perto de uma que tinha
        (19/08). Usa uma data futura dinâmica (não fixa) para o aviso não sair
        da janela de 180 dias de _avisos_ativos_texto conforme o tempo passa."""
        source = _obter_ou_criar_source(db)
        data_aviso = date.today() + timedelta(days=30)
        self._criar_aviso_bloqueio(db, source.id, data_aviso)

        texto = BotContextService._avisos_ativos_texto(source.id)

        assert f"{data_aviso:%d/%m/%Y}" in texto
        assert "NÃO crie nem cote reservas" not in texto
        assert "informe o cliente sobre o bloqueio usando o texto acima" not in texto

    def test_instrucao_manda_bot_tentar_ferramenta_e_repassar_erro_real(self, db):
        """A instrução correta defere ao servidor: sempre tentar a ferramenta
        com a data exata do cliente e relatar o erro real, em vez de comparar
        datas de cabeça."""
        source = _obter_ou_criar_source(db)
        self._criar_aviso_bloqueio(db, source.id, date.today() + timedelta(days=30))

        texto = BotContextService._avisos_ativos_texto(source.id)

        assert "CotarRascunhoReserva" in texto
        assert "CriarReservaDoRascunho" in texto
        assert "NUNCA decida sozinho" in texto

    def test_sem_avisos_retorna_string_vazia(self, db):
        source = _obter_ou_criar_source(db)
        assert BotContextService._avisos_ativos_texto(source.id) == ""
