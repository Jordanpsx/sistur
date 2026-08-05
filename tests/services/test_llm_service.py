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

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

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
