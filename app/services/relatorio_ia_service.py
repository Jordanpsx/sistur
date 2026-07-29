# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
RelatorioIAService — Análise por IA dos relatórios do RH (2.6, Caminho B).

Nunca calcula nada: recebe o MESMO dict já montado por `RelatorioService`
(Caminho A) e o resume em estruturas simples (nomes em vez de objetos
SQLAlchemy) para servir de contexto de prompt ao `LLMService`. A IA só
interpreta números prontos — jamais estima ou inventa valores ausentes.

Herda os guardrails do LLMService (A6): kill switch `ia.habilitado`,
timeout e limite de tokens são responsabilidade exclusiva do LLMService;
este service não os reimplementa. Uso é logado automaticamente em
`sistur_ia_usage_log` pelo próprio LLMService (modulo="relatorios_ia").

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

import json

from app.services.base import BaseService
from app.services.llm_service import LLMService

_SISTEMA = (
    "Você é um assistente que analisa relatórios operacionais de RH de uma "
    "empresa de turismo. Você recebe dados JÁ CALCULADOS de um relatório em "
    "JSON e deve escrever uma análise objetiva em português do Brasil, em "
    "texto corrido (sem markdown, sem listas), com no máximo 180 palavras. "
    "Aponte padrões, riscos e recomendações práticas com base SOMENTE nos "
    "números fornecidos — nunca calcule, estime ou invente valores que não "
    "estejam no JSON. Se os dados forem insuficientes para uma conclusão "
    "útil, diga isso em vez de especular."
)

_MAX_TOKENS_ANALISE = 500


def _resumir_funcionarios_ativos(dados: dict) -> dict:
    por_situacao: dict[str, int] = {}
    for linha in dados["linhas"]:
        por_situacao[linha["situacao"]] = por_situacao.get(linha["situacao"], 0) + 1
    return {
        "data": dados["data"].isoformat(),
        "total_ativos": dados["total_ativos"],
        "por_situacao": por_situacao,
        "linhas": [
            {
                "funcionario": linha["funcionario"].nome,
                "situacao": linha["situacao"],
                "detalhe": linha["detalhe"],
            }
            for linha in dados["linhas"]
        ],
    }


def _resumir_folgas(dados: dict) -> dict:
    return {
        "periodo": f'{dados["data_inicio"].isoformat()} a {dados["data_fim"].isoformat()}',
        "total_folgas": dados["total_folgas"],
        "dias": [
            {
                "data": dia["data"].isoformat(),
                "folgas": [
                    {"funcionario": f["funcionario"].nome, "motivo": f["motivo"]}
                    for f in dia["folgas"]
                ],
            }
            for dia in dados["dias"]
        ],
    }


def _resumir_escala(dados: dict) -> dict:
    return {
        "periodo": f'{dados["data_inicio"].isoformat()} a {dados["data_fim"].isoformat()}',
        "dias": [
            {
                "data": dia["data"].isoformat(),
                "entradas": [
                    {
                        "funcionario": e["funcionario"].nome,
                        "tipo": e["tipo"],
                        "labels": e["labels"],
                    }
                    for e in dia["entradas"]
                ],
            }
            for dia in dados["dias"]
        ],
    }


def _resumir_equipe(dados: dict) -> dict:
    composicao = dados["composicao"]
    custo = dados["custo_diaristas"]
    return {
        "equipe": composicao["equipe"].nome,
        "periodo": f'{dados["data_inicio"].isoformat()} a {dados["data_fim"].isoformat()}',
        "agendamentos": [
            {
                "inicio": ag.data_inicio.isoformat(),
                "fim": ag.data_fim.isoformat(),
                "observacao": ag.observacao,
            }
            for ag in dados["agendamentos"]
        ],
        "membros": [
            {
                "funcionario": m["funcionario"].nome,
                "funcao": m["funcao"].nome if m["funcao"] else None,
                "dias_indisponivel_no_periodo": len(m["indisponibilidades"]),
            }
            for m in composicao["membros"]
        ],
        "custo_diaristas": {
            "total_geral": float(custo["total_geral"]),
            "linhas": [
                {
                    "funcionario": l["funcionario"].nome,
                    "dias_trabalhados": l["dias_trabalhados"],
                    "subtotal": float(l["subtotal"]),
                }
                for l in custo["linhas"]
            ],
            "sem_valor_diaria_cadastrado": [s["funcionario"].nome for s in custo["sem_valor"]],
        },
        "tarefas_concluidas": [t.titulo for t in dados["tarefas_concluidas"]],
        "observacoes_coordenacao": [
            {"tarefa": o["tarefa"].titulo, "texto": o["texto"]} for o in dados["observacoes"]
        ],
    }


def _resumir_colaborador(dados: dict) -> dict:
    """Histórico de um colaborador (2.13d).

    `pode_ver_pessoais` vai junto de propósito: sem ele, o modelo poderia
    concluir que a pessoa não tem tarefas pessoais quando na verdade elas
    foram omitidas por falta de permissão do observador.
    """
    return {
        "colaborador": dados["funcionario"].nome,
        "periodo": f'{dados["data_inicio"].isoformat()} a {dados["data_fim"].isoformat()}',
        "tarefas_pessoais_incluidas": dados["pode_ver_pessoais"],
        "totais": dados["totais"],
        "concluidas": [
            {
                "titulo": t.titulo,
                "pessoal": t.pessoal,
                "concluida_em": t.atualizado_em.date().isoformat() if t.atualizado_em else None,
            }
            for t in dados["concluidas"]
        ],
        "em_aberto": [
            {
                "titulo": t.titulo,
                "pessoal": t.pessoal,
                "status": t.status.value,
                "prazo": t.prazo.isoformat() if t.prazo else None,
            }
            for t in dados["em_aberto"]
        ],
    }


_RESUMIDORES = {
    "funcionarios_ativos": _resumir_funcionarios_ativos,
    "folgas": _resumir_folgas,
    "escala": _resumir_escala,
    "equipe": _resumir_equipe,
    "colaborador": _resumir_colaborador,
}


class RelatorioIAService(BaseService):
    """Gera a seção "Análise (IA)" para os relatórios de `RelatorioService`."""

    @staticmethod
    def gerar_analise(tipo: str, dados: dict, *, ator_id: int | None) -> str:
        """Gera uma análise textual sobre um relatório já calculado.

        Args:
            tipo:    Um dos tipos suportados por `RelatorioService`
                     ("funcionarios_ativos", "folgas", "escala", "equipe").
            dados:   O dict retornado pelo builder correspondente de
                     `RelatorioService` — usado apenas como contexto de
                     leitura, nunca recalculado.
            ator_id: ID do operador que solicitou a análise (atribuição no
                     log de uso de IA).

        Returns:
            Texto da análise em português, gerado pelo LLMService.

        Raises:
            ValueError: Tipo de relatório desconhecido.
            LLMDesabilitadoError: Kill switch `ia.habilitado` desligado.
            LLMIndisponivelError: IA sem chave configurada ou indisponível.
        """
        resumidor = _RESUMIDORES.get(tipo)
        if resumidor is None:
            raise ValueError(f"Tipo de relatório desconhecido para análise de IA: {tipo}")

        resumo = resumidor(dados)
        mensagens = [
            {"role": "system", "content": _SISTEMA},
            {
                "role": "user",
                "content": f"Dados do relatório ({tipo}):\n{json.dumps(resumo, ensure_ascii=False)}",
            },
        ]
        return LLMService.completar(
            mensagens,
            modulo="relatorios_ia",
            ator_id=ator_id,
            max_tokens=_MAX_TOKENS_ANALISE,
            temperatura=0.3,
        )
