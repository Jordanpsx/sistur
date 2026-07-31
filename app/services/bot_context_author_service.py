# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
BotContextAuthorService — Autoria assistida de contextos do bot (1.4).

O operador escreve a regra em português corrido; a IA devolve um RASCUNHO
estruturado no schema de `BotContextTopic` (slug, title, selector_summary,
content, topics, negative_topics, sample_questions, applies_to, dependencies,
conflicts, priority). O rascunho é analisado contra o catálogo existente
(redundância, conflito, dependência inexistente) e devolvido para o operador
REVISAR — a IA nunca publica sozinha.

Publicar delega ao `BotContextCatalogService` (criar / nova_versao), que é a
única porta de escrita do catálogo. Como aquele service não audita, o audit
do caminho assistido é registrado aqui, marcando `origem="ia_assistida"`.

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

import json
import re
import unicodedata

from app.core.models import AuditAction
from app.core.audit import AuditService
from app.extensions import db
from app.models.bot_context_topic import BotContextTopic
from app.services.base import BaseService
from app.services.bot_context_catalog_service import BotContextCatalogService
from app.services.llm_service import LLMService

_PRIORIDADES = ("critical", "operational", "informational")
_PRIORIDADE_PADRAO = "informational"

# Campos de lista do rascunho. Todos viram string separada por vírgula ao
# publicar (contrato do BotContextCatalogService), por isso vírgula dentro de
# um item é proibida — vira ponto e vírgula na normalização.
_CAMPOS_LISTA = (
    "topics",
    "negative_topics",
    "sample_questions",
    "applies_to",
    "dependencies",
    "conflicts",
)

_MAX_TOKENS_RASCUNHO = 1200

_SISTEMA = """Você estrutura regras de negócio de turismo para o catálogo de contextos de um bot de atendimento por WhatsApp.

Receberá o texto livre de um operador e devolverá APENAS um objeto JSON válido, sem markdown, sem comentários, com exatamente estas chaves:

- "slug": identificador curto em minúsculas, só letras ASCII sem acento, dígitos e hífen (ex.: "day-use", "cancelamento").
- "title": nome de exibição curto e humano (ex.: "Regras do Day Use").
- "selector_summary": UMA frase (100-160 caracteres) descrevendo o ESCOPO do contexto. É o que o seletor lê para decidir se este contexto responde à pergunta do cliente.
- "content": o conteúdo completo injetado no prompt. Formato: um cabeçalho em MAIÚSCULAS seguido de linhas começando com "- ". Use \\n para quebras de linha. Inclua apenas o que o operador informou — nunca invente valores, horários ou preços.
- "topics": lista de termos curtos em minúsculas que o cliente usaria ao perguntar sobre isto, incluindo gírias e sinônimos.
- "negative_topics": lista de termos de assuntos VIZINHOS que NÃO devem cair neste contexto.
- "sample_questions": lista de 3 perguntas reais, do jeito que um cliente escreveria no WhatsApp.
- "applies_to": lista de modalidades a que se aplica. Use APENAS valores da lista de modalidades conhecidas fornecida. Deixe [] se a regra vale para todas.
- "dependencies": lista de slugs EXISTENTES que devem sempre acompanhar este contexto. Use APENAS slugs da lista fornecida. [] se nenhum.
- "conflicts": lista de slugs EXISTENTES incompatíveis com este. Use APENAS slugs da lista fornecida. [] se nenhum.
- "priority": "critical" (regra legal/financeira que não pode falhar), "operational" (regra do dia a dia) ou "informational" (informação de apoio).

Regras invioláveis:
1. NÃO invente fatos. Se o operador não informou um horário, preço ou prazo, ele não aparece no content.
2. NÃO use vírgula dentro de itens das listas — use ponto e vírgula se precisar separar ideias.
3. Escreva tudo em português do Brasil.
4. Responda SOMENTE o JSON."""


def _slugificar(valor: str) -> str:
    """Normaliza para o formato aceito pelo catálogo, sem perder acentuadas.

    O catálogo troca qualquer caractere fora de [a-z0-9_-] por "_", o que
    transformaria "preços" em "pre_os". Transliterar antes preserva a palavra.
    """
    sem_acento = unicodedata.normalize("NFKD", valor or "")
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", sem_acento.strip().lower()).strip("-")
    return slug


def _normalizar_lista(valor) -> list[str]:
    """Aceita lista ou string separada por vírgula e devolve itens limpos.

    Vírgula dentro do item vira ponto e vírgula: o catálogo persiste listas
    como string separada por vírgula, então um item com vírgula viraria dois.
    """
    if valor is None:
        return []
    if isinstance(valor, str):
        bruto = valor.split(",")
    elif isinstance(valor, (list, tuple)):
        bruto = valor
    else:
        return []
    itens = []
    for item in bruto:
        texto = str(item).replace(",", ";").strip()
        if texto:
            itens.append(texto)
    return itens


def _extrair_json(resposta: str) -> dict:
    """Extrai o objeto JSON da resposta do modelo, tolerando cerca markdown."""
    texto = (resposta or "").strip()
    if texto.startswith("```"):
        texto = re.sub(r"^```[a-zA-Z]*\s*", "", texto)
        texto = re.sub(r"\s*```$", "", texto)
    try:
        dados = json.loads(texto)
    except json.JSONDecodeError:
        inicio, fim = texto.find("{"), texto.rfind("}")
        if inicio == -1 or fim <= inicio:
            raise ValueError("A IA não devolveu um JSON válido. Tente reescrever o texto.")
        try:
            dados = json.loads(texto[inicio:fim + 1])
        except json.JSONDecodeError:
            raise ValueError("A IA não devolveu um JSON válido. Tente reescrever o texto.")
    if not isinstance(dados, dict):
        raise ValueError("A IA não devolveu um JSON válido. Tente reescrever o texto.")
    return dados


class BotContextAuthorService(BaseService):
    """Autoria assistida por IA de contextos do bot — a IA propõe, o humano publica."""

    @staticmethod
    def _catalogo_resumido(source_id: int) -> list[dict]:
        """Slugs ativos do venue com título e tópicos — contexto do prompt e da análise."""
        ativos = (
            db.session.query(BotContextTopic)
            .filter(
                BotContextTopic.source_id == source_id,
                BotContextTopic.is_active.is_(True),
            )
            .order_by(BotContextTopic.slug)
            .all()
        )
        return [
            {
                "id": t.id,
                "slug": t.slug,
                "title": t.title,
                "topics": BotContextCatalogService._json_list(t.topics_json),
                "applies_to": BotContextCatalogService._json_list(t.applies_to_json),
            }
            for t in ativos
        ]

    @classmethod
    def gerar_rascunho(cls, texto: str, *, source_id: int, ator_id: int | None) -> dict:
        """Transforma texto livre do operador em rascunho estruturado de contexto.

        Args:
            texto:     Regra escrita em linguagem natural pelo operador.
            source_id: Venue (ReservaSource) dono do catálogo.
            ator_id:   Operador solicitante (atribuição no log de uso de IA).

        Returns:
            Dict com as chaves do schema de BotContextTopic, já normalizadas
            (slug ASCII, listas limpas, priority válida). Nada é persistido.

        Raises:
            ValueError: Texto vazio ou resposta da IA fora do formato esperado.
            LLMDesabilitadoError: Kill switch `ia.habilitado` desligado.
            LLMIndisponivelError: IA sem chave configurada ou indisponível.
        """
        BaseService._require(texto, "texto")

        catalogo = cls._catalogo_resumido(source_id)
        slugs = [c["slug"] for c in catalogo]
        modalidades = sorted({m for c in catalogo for m in c["applies_to"]})

        contexto_prompt = {
            "slugs_existentes": slugs,
            "modalidades_conhecidas": modalidades,
            "contextos_existentes": [
                {"slug": c["slug"], "title": c["title"], "topics": c["topics"]}
                for c in catalogo
            ],
        }
        mensagens = [
            {"role": "system", "content": _SISTEMA},
            {
                "role": "user",
                "content": (
                    f"Catálogo atual do venue:\n"
                    f"{json.dumps(contexto_prompt, ensure_ascii=False)}\n\n"
                    f"Texto do operador:\n{texto.strip()}"
                ),
            },
        ]
        resposta = LLMService.completar(
            mensagens,
            modulo="bot_intelligence",
            ator_id=ator_id,
            max_tokens=_MAX_TOKENS_RASCUNHO,
            temperatura=0.2,
        )
        return cls._normalizar_rascunho(_extrair_json(resposta))

    @staticmethod
    def _normalizar_rascunho(bruto: dict) -> dict:
        """Aplica o contrato do catálogo sobre o JSON cru devolvido pela IA."""
        prioridade = str(bruto.get("priority") or "").strip().lower()
        rascunho = {
            "slug": _slugificar(str(bruto.get("slug") or "")),
            "title": str(bruto.get("title") or "").strip(),
            "selector_summary": str(bruto.get("selector_summary") or "").strip(),
            "content": str(bruto.get("content") or "").strip(),
            "priority": prioridade if prioridade in _PRIORIDADES else _PRIORIDADE_PADRAO,
        }
        for campo in _CAMPOS_LISTA:
            rascunho[campo] = _normalizar_lista(bruto.get(campo))
        return rascunho

    @classmethod
    def analisar_rascunho(cls, rascunho: dict, *, source_id: int) -> list[dict]:
        """Confronta o rascunho com o catálogo ativo e devolve avisos ao operador.

        Não bloqueia nada — o operador decide. Detecta:
          - slug já existente (publicar vai criar uma NOVA VERSÃO, não um novo tópico);
          - redundância: tópicos que já são cobertos por outro contexto ativo;
          - dependências/conflitos apontando para slugs que não existem.

        Args:
            rascunho:  Dict no formato devolvido por `gerar_rascunho`.
            source_id: Venue (ReservaSource) dono do catálogo.

        Returns:
            Lista de dicts com `tipo` ("versao" | "redundancia" | "referencia"),
            `severidade` ("info" | "aviso") e `mensagem` pronta para exibição.
        """
        catalogo = cls._catalogo_resumido(source_id)
        por_slug = {c["slug"]: c for c in catalogo}
        avisos: list[dict] = []

        slug = rascunho.get("slug") or ""
        if slug in por_slug:
            avisos.append({
                "tipo": "versao",
                "severidade": "info",
                "mensagem": (
                    f"Já existe um contexto com o slug '{slug}'. Publicar vai criar uma "
                    f"NOVA VERSÃO dele (a anterior é desativada), não um contexto novo."
                ),
            })

        topicos = {t.lower() for t in rascunho.get("topics", [])}
        if topicos:
            for contexto in catalogo:
                if contexto["slug"] == slug:
                    continue
                comuns = topicos & {t.lower() for t in contexto["topics"]}
                if len(comuns) >= 2:
                    avisos.append({
                        "tipo": "redundancia",
                        "severidade": "aviso",
                        "mensagem": (
                            f"Possível redundância com '{contexto['slug']}' "
                            f"({contexto['title']}): tópicos em comum — "
                            f"{', '.join(sorted(comuns))}."
                        ),
                    })

        for campo, rotulo in (("dependencies", "dependência"), ("conflicts", "conflito")):
            for referencia in rascunho.get(campo, []):
                if referencia not in por_slug:
                    avisos.append({
                        "tipo": "referencia",
                        "severidade": "aviso",
                        "mensagem": (
                            f"A {rotulo} '{referencia}' não corresponde a nenhum contexto "
                            f"ativo deste venue e será ignorada pelo bot."
                        ),
                    })

        return avisos

    @classmethod
    def publicar(cls, rascunho: dict, *, source_id: int, ator_id: int | None) -> BotContextTopic:
        """Publica o rascunho aprovado pelo operador no catálogo.

        Slug novo vira contexto novo (`criar`); slug existente vira nova versão
        (`nova_versao`). Em ambos os casos registra AuditLog marcando
        `origem="ia_assistida"` — o catálogo em si não audita.

        Args:
            rascunho:  Dict no formato de `gerar_rascunho`, já revisado pelo humano.
            source_id: Venue (ReservaSource) dono do catálogo.
            ator_id:   Operador que aprovou a publicação.

        Returns:
            Instância de BotContextTopic persistida.

        Raises:
            ValueError: Campos obrigatórios ausentes ou inválidos (repassado
                pelo BotContextCatalogService).
        """
        normalizado = cls._normalizar_rascunho(rascunho)
        listas = {campo: ", ".join(normalizado[campo]) for campo in _CAMPOS_LISTA}

        existente = (
            db.session.query(BotContextTopic)
            .filter(
                BotContextTopic.source_id == source_id,
                BotContextTopic.slug == normalizado["slug"],
            )
            .order_by(BotContextTopic.version.desc())
            .first()
        )

        if existente:
            topico = BotContextCatalogService.nova_versao(
                topic_id=existente.id,
                title=normalizado["title"],
                selector_summary=normalizado["selector_summary"],
                content=normalizado["content"],
                priority=normalizado["priority"],
                ator_id=ator_id,
                **listas,
            )
            acao = AuditAction.update
        else:
            topico = BotContextCatalogService.criar(
                source_id=source_id,
                slug=normalizado["slug"],
                title=normalizado["title"],
                selector_summary=normalizado["selector_summary"],
                content=normalizado["content"],
                priority=normalizado["priority"],
                ator_id=ator_id,
                **listas,
            )
            acao = AuditAction.create

        AuditService.log(
            acao,
            "bot_intelligence",
            entity_id=topico.id,
            new_state={
                "origem": "ia_assistida",
                "slug": topico.slug,
                "version": topico.version,
                "title": topico.title,
                "priority": topico.priority,
                "source_id": source_id,
            },
            actor_id=ator_id,
        )
        return topico
