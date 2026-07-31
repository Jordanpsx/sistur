# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes de RelatorioIAService (2.6, Caminho B) — análise sobre dados prontos."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.configuracao_service import ConfiguracaoService
from app.services.llm_service import LLMDesabilitadoError, LLMIndisponivelError, LLMService
from app.services.relatorio_ia_service import RelatorioIAService


def _usage(p=10, c=5, t=15):
    return SimpleNamespace(prompt_tokens=p, completion_tokens=c, total_tokens=t)


def _chat_resp(content):
    msg = SimpleNamespace(content=content, tool_calls=None)
    msg.model_dump = lambda exclude_none=False: {"role": "assistant", "content": content}
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=_usage())


class _FakeCompletions:
    def __init__(self, response):
        self._response = response

    def create(self, **kwargs):
        self._ultimos_kwargs = kwargs
        return self._response


class _FakeClient:
    def __init__(self, response):
        self.chat = SimpleNamespace(completions=_FakeCompletions(response))


class _Funcionario:
    def __init__(self, nome):
        self.nome = nome


class _Funcao:
    def __init__(self, nome):
        self.nome = nome


class _Agendamento:
    def __init__(self, data_inicio, data_fim, observacao=None):
        self.data_inicio = data_inicio
        self.data_fim = data_fim
        self.observacao = observacao


class _Tarefa:
    def __init__(self, titulo):
        self.titulo = titulo


class _Equipe:
    def __init__(self, nome):
        self.nome = nome


class TestGerarAnaliseTipoInvalido:

    def test_tipo_desconhecido_levanta_erro(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="desconhecido"):
                RelatorioIAService.gerar_analise("tipo_que_nao_existe", {}, ator_id=1)


class TestGerarAnaliseHappyPath:

    def test_funcionarios_ativos(self, app, db):
        dados = {
            "data": date(2026, 3, 10),
            "area_id": None,
            "total_ativos": 2,
            "linhas": [
                {"funcionario": _Funcionario("Ana"), "situacao": "Escalado", "detalhe": "presente"},
                {"funcionario": _Funcionario("Bruno"), "situacao": "Folga", "detalhe": "Folga (escala)"},
            ],
        }
        fake = _FakeClient(_chat_resp("Análise: equipe operando normalmente."))
        with app.app_context():
            with patch.object(LLMService, "_cliente", return_value=fake):
                texto = RelatorioIAService.gerar_analise("funcionarios_ativos", dados, ator_id=7)
        assert texto == "Análise: equipe operando normalmente."

    def test_folgas(self, app, db):
        dados = {
            "data_inicio": date(2026, 3, 1),
            "data_fim": date(2026, 3, 2),
            "area_id": None,
            "total_folgas": 1,
            "dias": [
                {"data": date(2026, 3, 1), "folgas": [{"funcionario": _Funcionario("Ana"), "motivo": "Férias"}]},
                {"data": date(2026, 3, 2), "folgas": []},
            ],
        }
        fake = _FakeClient(_chat_resp("Sem padrão relevante no período."))
        with app.app_context():
            with patch.object(LLMService, "_cliente", return_value=fake):
                texto = RelatorioIAService.gerar_analise("folgas", dados, ator_id=7)
        assert texto == "Sem padrão relevante no período."

    def test_escala(self, app, db):
        dados = {
            "data_inicio": date(2026, 3, 1),
            "data_fim": date(2026, 3, 1),
            "area_id": None,
            "equipe_id": None,
            "dias": [
                {"data": date(2026, 3, 1), "entradas": [{"funcionario": _Funcionario("Ana"), "tipo": "NORMAL", "labels": ["MANHA"]}]},
            ],
        }
        fake = _FakeClient(_chat_resp("Escala concentrada no turno da manhã."))
        with app.app_context():
            with patch.object(LLMService, "_cliente", return_value=fake):
                texto = RelatorioIAService.gerar_analise("escala", dados, ator_id=7)
        assert texto == "Escala concentrada no turno da manhã."

    def test_equipe(self, app, db):
        dados = {
            "data_inicio": date(2026, 3, 1),
            "data_fim": date(2026, 3, 3),
            "agendamentos": [_Agendamento(date(2026, 3, 1), date(2026, 3, 3), "Evento especial")],
            "composicao": {
                "equipe": _Equipe("Equipe Praia"),
                "membros": [
                    {"funcionario": _Funcionario("Carlos"), "funcao": _Funcao("Salva-vidas"), "indisponibilidades": {}},
                ],
            },
            "custo_diaristas": {
                "linhas": [
                    {"funcionario": _Funcionario("Carlos"), "dias_trabalhados": 2, "valor_diaria": Decimal("150.00"), "subtotal": Decimal("300.00")},
                ],
                "sem_valor": [],
                "total_geral": Decimal("300.00"),
            },
            "tarefas_concluidas": [_Tarefa("Verificar equipamentos")],
            "observacoes": [{"tarefa": _Tarefa("Verificar equipamentos"), "texto": "Tudo certo."}],
        }
        fake = _FakeClient(_chat_resp("Custo controlado, sem indisponibilidades no período."))
        with app.app_context():
            with patch.object(LLMService, "_cliente", return_value=fake):
                texto = RelatorioIAService.gerar_analise("equipe", dados, ator_id=7)
        assert texto == "Custo controlado, sem indisponibilidades no período."


class TestGuardrails:

    def test_kill_switch_desligado_propaga_erro(self, app, db):
        with app.app_context(), patch.object(ConfiguracaoService, "get", return_value=False):
            with pytest.raises(LLMDesabilitadoError):
                RelatorioIAService.gerar_analise(
                    "funcionarios_ativos",
                    {"data": date(2026, 3, 10), "total_ativos": 0, "linhas": []},
                    ator_id=7,
                )

    def test_sem_chave_configurada_propaga_erro(self, app, db, monkeypatch):
        monkeypatch.delenv("SISTUR_OPENAI_API_KEY", raising=False)
        with app.app_context():
            with pytest.raises(LLMIndisponivelError):
                RelatorioIAService.gerar_analise(
                    "funcionarios_ativos",
                    {"data": date(2026, 3, 10), "total_ativos": 0, "linhas": []},
                    ator_id=7,
                )
