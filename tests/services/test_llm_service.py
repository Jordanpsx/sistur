# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes unitários do LLMService.

Cobrem (com o cliente OpenAI mockado — sem rede e sem a SDK):
    1. completar() retorna texto e registra 1 IAUsageLog de sucesso.
    2. completar() em falha registra IAUsageLog(sucesso=False) e levanta LLMIndisponivelError.
    3. Kill switch (ia.habilitado=false) levanta LLMDesabilitadoError.
    4. Chave ausente levanta LLMIndisponivelError.
    5. chamar_com_ferramentas() despacha a tool IN-PROCESS e devolve o resultado ao modelo.
    6. gerar_embedding() retorna o vetor e registra IAUsageLog(operacao='embedding').
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

from app.extensions import db as _db
from app.models.ia_usage_log import IAUsageLog
from app.services.configuracao_service import ConfiguracaoService
from app.services.llm_service import (
    LLMService,
    LLMDesabilitadoError,
    LLMIndisponivelError,
)
from app.services.secret_service import SecretService


# ---------------------------------------------------------------------------
# Builders de resposta falsa (formato OpenAI)
# ---------------------------------------------------------------------------

def _usage(p=10, c=5, t=15):
    return SimpleNamespace(prompt_tokens=p, completion_tokens=c, total_tokens=t)


def _chat_resp(content=None, tool_calls=None, usage=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    msg.model_dump = lambda exclude_none=False: {"role": "assistant", "content": content or ""}
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage or _usage())


def _tool_call(call_id, name, arguments):
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=arguments))


def _embed_resp(vector, p=8):
    return SimpleNamespace(
        data=[SimpleNamespace(embedding=vector)],
        usage=_usage(p=p, c=0, t=p),
    )


class _FakeCompletions:
    def __init__(self, responses):
        self._responses = list(responses)
        self._i = 0

    def create(self, **kwargs):
        r = self._responses[self._i]
        self._i += 1
        if isinstance(r, Exception):
            raise r
        return r


class _FakeClient:
    def __init__(self, chat_responses=None, embed_response=None):
        self.chat = SimpleNamespace(completions=_FakeCompletions(chat_responses or []))
        self.embeddings = SimpleNamespace(create=lambda **k: embed_response)


# ---------------------------------------------------------------------------
# Testes
# ---------------------------------------------------------------------------

def test_completar_retorna_texto_e_loga_uso(db):
    fake = _FakeClient(chat_responses=[_chat_resp(content="Olá!")])
    with patch.object(LLMService, "_cliente", return_value=fake):
        out = LLMService.completar(
            [{"role": "user", "content": "oi"}], modulo="reservas", ator_id=7
        )

    assert out == "Olá!"
    log = db.session.query(IAUsageLog).filter_by(operacao="completion").one()
    assert log.sucesso is True
    assert log.modulo == "reservas"
    assert log.ator_id == 7
    assert log.total_tokens == 15


def test_completar_falha_loga_erro_e_levanta(db):
    fake = _FakeClient(chat_responses=[RuntimeError("boom")])
    with patch.object(LLMService, "_cliente", return_value=fake):
        with pytest.raises(LLMIndisponivelError):
            LLMService.completar([{"role": "user", "content": "oi"}], modulo="rh")

    log = db.session.query(IAUsageLog).filter_by(sucesso=False).one()
    assert log.modulo == "rh"
    assert "boom" in (log.erro or "")


def test_kill_switch_desabilita(db):
    # ConfiguracaoService.get retorna False para qualquer chave (inclui ia.habilitado).
    with patch.object(ConfiguracaoService, "get", return_value=False):
        with pytest.raises(LLMDesabilitadoError):
            LLMService.completar([{"role": "user", "content": "oi"}])


def test_sem_chave_levanta_indisponivel(db, monkeypatch):
    monkeypatch.delenv("SISTUR_OPENAI_API_KEY", raising=False)
    with patch.object(LLMService, "_habilitada", return_value=True):
        with pytest.raises(LLMIndisponivelError):
            LLMService.completar([{"role": "user", "content": "oi"}])


def test_api_key_prefere_secret_service(db, monkeypatch):
    monkeypatch.setenv("SISTUR_SECRETS_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("SISTUR_OPENAI_API_KEY", "sk-env")
    SecretService.set(SecretService.OPENAI_API_KEY, "sk-secret")

    assert LLMService._api_key() == "sk-secret"


def test_chamar_com_ferramentas_despacha_in_process(db):
    chamadas: list[dict] = []

    def buscar_reservas(**kwargs):
        chamadas.append(kwargs)
        return {"n": 3}

    responses = [
        _chat_resp(tool_calls=[_tool_call("call_1", "buscar_reservas", '{"q": "joão"}')]),
        _chat_resp(content="Encontrei 3 reservas."),
    ]
    fake = _FakeClient(chat_responses=responses)

    with patch.object(LLMService, "_cliente", return_value=fake):
        result = LLMService.chamar_com_ferramentas(
            [{"role": "user", "content": "reservas do joão"}],
            tools=[{"type": "function", "function": {"name": "buscar_reservas"}}],
            tool_dispatch={"buscar_reservas": buscar_reservas},
            modulo="reservas",
        )

    assert result["resposta"] == "Encontrei 3 reservas."
    assert result["rounds"] == 2
    assert chamadas == [{"q": "joão"}]  # tool chamada IN-PROCESS com os args do modelo
    assert result["tool_calls"][0]["nome"] == "buscar_reservas"
    assert result["tool_calls"][0]["resultado"] == {"n": 3}
    # Uma chamada ao modelo por rodada → 2 logs.
    assert db.session.query(IAUsageLog).filter_by(operacao="tool_call").count() == 2


def test_chamar_com_ferramentas_tool_inexistente_nao_quebra(db):
    responses = [
        _chat_resp(tool_calls=[_tool_call("c1", "ferramenta_fantasma", "{}")]),
        _chat_resp(content="Não consegui."),
    ]
    fake = _FakeClient(chat_responses=responses)
    with patch.object(LLMService, "_cliente", return_value=fake):
        result = LLMService.chamar_com_ferramentas(
            [{"role": "user", "content": "x"}],
            tools=[],
            tool_dispatch={},  # vazio → tool não registrada
        )
    assert result["tool_calls"][0]["resultado"] == {
        "erro": "Ferramenta 'ferramenta_fantasma' não registrada."
    }


def test_chamar_com_ferramentas_atinge_limite_de_rodadas_retorna_erro_explicito(db):
    # O modelo sempre pede uma tool nova — nunca fecha com uma resposta final.
    responses = [
        _chat_resp(tool_calls=[_tool_call(f"c{i}", "buscar_reservas", "{}")])
        for i in range(5)
    ]
    fake = _FakeClient(chat_responses=responses)

    with patch.object(LLMService, "_cliente", return_value=fake):
        result = LLMService.chamar_com_ferramentas(
            [{"role": "user", "content": "pergunta complexa"}],
            tools=[{"type": "function", "function": {"name": "buscar_reservas"}}],
            tool_dispatch={"buscar_reservas": lambda **k: {"ok": True}},
            modulo="assistente",
            max_rounds=5,
        )

    # Nunca mais uma resposta vazia silenciosa — erro explícito e específico.
    assert result["resposta"] == ""
    assert result["rounds"] == 5
    assert "erro" in result
    assert "limite de etapas" in result["erro"].lower()

    # Registrado como falha em IAUsageLog — visível no painel /admin/ia/logs.
    log_limite = (
        db.session.query(IAUsageLog)
        .filter_by(operacao="tool_call", sucesso=False, erro="Limite de rodadas atingido")
        .one()
    )
    assert log_limite.modulo == "assistente"
    assert log_limite.latencia_ms is not None


def test_chamar_com_ferramentas_nao_atinge_limite_nao_retorna_erro(db):
    responses = [
        _chat_resp(tool_calls=[_tool_call("c1", "buscar_reservas", "{}")]),
        _chat_resp(content="Aqui está."),
    ]
    fake = _FakeClient(chat_responses=responses)

    with patch.object(LLMService, "_cliente", return_value=fake):
        result = LLMService.chamar_com_ferramentas(
            [{"role": "user", "content": "pergunta simples"}],
            tools=[{"type": "function", "function": {"name": "buscar_reservas"}}],
            tool_dispatch={"buscar_reservas": lambda **k: {"ok": True}},
            max_rounds=5,
        )

    assert "erro" not in result
    assert result["resposta"] == "Aqui está."


def test_modelo_da_funcao_tem_prioridade_sobre_padrao_global(db):
    from app.models.funcionario import Funcionario
    from app.models.role import Role
    from app.services.ia_config_service import IAConfigService

    role = Role(nome="supervisor_rh_llm", ativo=True)
    _db.session.add(role)
    _db.session.flush()
    f = Funcionario(nome="Sup RH", cpf="52998224725", role_id=role.id, ativo=True)
    _db.session.add(f)
    _db.session.flush()
    IAConfigService.definir_config_role(role_id=role.id, modelo="gpt-4o", ator_id=None)

    # Sem ator herda o padrão; com ator usa o modelo da função.
    assert LLMService._modelo() == LLMService._MODELO_PADRAO
    assert LLMService._modelo(ator_id=f.id) == "gpt-4o"
    # Override explícito continua ganhando de tudo.
    assert LLMService._modelo("gpt-4.1", ator_id=f.id) == "gpt-4.1"


def test_completar_bloqueia_quando_limite_diario_estourado(db):
    from datetime import datetime, timezone

    from app.models.funcionario import Funcionario
    from app.models.role import Role
    from app.services.ia_config_service import IAConfigService, LimiteDiarioExcedidoError

    role = Role(nome="role_limitada", ativo=True)
    _db.session.add(role)
    _db.session.flush()
    f = Funcionario(nome="Limitado", cpf="11144477735", role_id=role.id, ativo=True)
    _db.session.add(f)
    _db.session.flush()
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_brl="1.00", ator_id=None)

    _db.session.add(IAUsageLog(
        operacao="tool_call", modulo="assistente", ator_id=f.id, modelo="gpt-4o-mini",
        prompt_tokens=10, completion_tokens=5, total_tokens=15,
        custo_estimado=Decimal("1.00"), sucesso=True,
        created_at=datetime.now(timezone.utc),
    ))
    _db.session.commit()

    fake = _FakeClient(chat_responses=[_chat_resp(content="não deveria chegar aqui")])
    with patch.object(LLMService, "_cliente", return_value=fake):
        with pytest.raises(LimiteDiarioExcedidoError):
            LLMService.completar([{"role": "user", "content": "oi"}], ator_id=f.id)


def test_registrar_uso_grava_custo_estimado_a_partir_da_tabela_de_preco(db):
    from app.services.ia_config_service import IAConfigService

    IAConfigService.definir_preco(
        modelo=LLMService._MODELO_PADRAO,
        preco_input_por_milhao="1.00",
        preco_output_por_milhao="4.00",
        ator_id=None,
    )

    # 10 tokens de entrada + 5 de saída (do _usage() padrão do fake).
    fake = _FakeClient(chat_responses=[_chat_resp(content="ok", usage=_usage(p=1_000_000, c=1_000_000))])
    with patch.object(LLMService, "_cliente", return_value=fake):
        LLMService.completar([{"role": "user", "content": "oi"}], modulo="assistente")

    log = db.session.query(IAUsageLog).filter_by(operacao="completion").one()
    assert Decimal(log.custo_estimado) == Decimal("5.00")  # 1.00 entrada + 4.00 saída


def test_registrar_uso_sem_preco_cadastrado_grava_custo_none(db):
    fake = _FakeClient(chat_responses=[_chat_resp(content="ok")])
    with patch.object(LLMService, "_cliente", return_value=fake):
        LLMService.completar([{"role": "user", "content": "oi"}])

    log = db.session.query(IAUsageLog).filter_by(operacao="completion").one()
    assert log.custo_estimado is None


def test_gerar_embedding_retorna_vetor_e_loga(db):
    fake = _FakeClient(embed_response=_embed_resp([0.1, 0.2, 0.3]))
    with patch.object(LLMService, "_cliente", return_value=fake):
        vec = LLMService.gerar_embedding("vinho tinto", modulo="bot_context_author")

    assert vec == [0.1, 0.2, 0.3]
    log = db.session.query(IAUsageLog).filter_by(operacao="embedding").one()
    assert log.sucesso is True
    assert log.modulo == "bot_context_author"


def test_gerar_embedding_texto_vazio_levanta_valueerror(db):
    with pytest.raises(ValueError):
        LLMService.gerar_embedding("")


# ---------------------------------------------------------------------------
# listar_modelos_disponiveis — filtro sobre GET /v1/models
# ---------------------------------------------------------------------------

class _FakeModels:
    def __init__(self, ids):
        self._ids = ids

    def list(self):
        return [SimpleNamespace(id=i) for i in self._ids]


def _client_com_modelos(ids):
    fake = _FakeClient()
    fake.models = _FakeModels(ids)
    return fake


def test_listar_modelos_filtra_nao_chat_e_ordena(db):
    fake = _client_com_modelos([
        "gpt-4o-mini", "gpt-4o", "o3-mini",
        # ruído que a API devolve de verdade e não serve para chat:
        "text-embedding-3-small", "gpt-4o-mini-tts", "gpt-4o-transcribe",
        "dall-e-3", "whisper-1", "omni-moderation-latest",
        "babbage-002", "davinci-002", "gpt-3.5-turbo-instruct",
    ])
    with patch.object(LLMService, "_cliente", return_value=fake):
        modelos = LLMService.listar_modelos_disponiveis()

    assert modelos == ["gpt-4o", "gpt-4o-mini", "o3-mini"]


def test_listar_modelos_omite_snapshots_datados_por_padrao(db):
    fake = _client_com_modelos(["gpt-4o", "gpt-4o-2024-08-06", "gpt-4.1-mini-2025-04-14"])
    with patch.object(LLMService, "_cliente", return_value=fake):
        assert LLMService.listar_modelos_disponiveis() == ["gpt-4o"]


def test_listar_modelos_pode_incluir_snapshots(db):
    fake = _client_com_modelos(["gpt-4o", "gpt-4o-2024-08-06"])
    with patch.object(LLMService, "_cliente", return_value=fake):
        modelos = LLMService.listar_modelos_disponiveis(incluir_snapshots=True)
    assert modelos == ["gpt-4o", "gpt-4o-2024-08-06"]


def test_listar_modelos_falha_de_rede_vira_indisponivel(db):
    class _Explode:
        def list(self):
            raise RuntimeError("connection reset")

    fake = _FakeClient()
    fake.models = _Explode()
    with patch.object(LLMService, "_cliente", return_value=fake):
        with pytest.raises(LLMIndisponivelError, match="listar modelos"):
            LLMService.listar_modelos_disponiveis()
