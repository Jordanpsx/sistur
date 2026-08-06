# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""LLMService — camada única de acesso à IA (OpenAI) dentro do Sistur.

Princípio (ver briefing_ia_sistur.md): a IA do Sistur roda **in-process**. Quando
o modelo pede uma ferramenta, o despacho é uma **chamada de função Python direta**
ao service correspondente — nunca um HTTP de volta à Bot API nem um hop pelo n8n.

Restrições (Arquitetura em camadas + Cython):
- Sem imports do Flask (request/session/current_app).
- Credenciais lidas via os.environ; modelo/kill-switch via ConfiguracaoService (DB).
- A SDK `openai` é importada de forma lazy (não força a dependência em testes/mocks).

Toda chamada é registrada em `IAUsageLog` para controle de gasto por módulo.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable

from app.extensions import db
from app.models.ia_usage_log import IAUsageLog
from app.services.base import BaseService
from app.services.configuracao_service import ConfiguracaoService


# ---------------------------------------------------------------------------
# Exceções
# ---------------------------------------------------------------------------

class LLMError(Exception):
    """Erro base da camada de IA."""


class LLMDesabilitadoError(LLMError):
    """IA desligada via kill switch (`ia.habilitado=false`)."""


class LLMIndisponivelError(LLMError):
    """Falha de comunicação, quota ou configuração ausente do provider."""


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class LLMService(BaseService):
    """Fachada para chamadas de IA (chat, function calling e embeddings).

    Métodos públicos:
        completar(): resposta de texto simples.
        chamar_com_ferramentas(): loop de function calling com despacho in-process.
        gerar_embedding(): vetor de embedding (para pgvector / redundância).
    """

    PROVIDER = "openai"

    _MODELO_PADRAO = "gpt-4o-mini"
    _EMBED_MODELO_PADRAO = "text-embedding-3-small"
    _MAX_TOKENS_PADRAO = 1024
    _TIMEOUT_PADRAO = 30
    _MAX_TOOL_ROUNDS = 5

    # `GET /v1/models` devolve ~124 ids, a maioria inútil para chat (embeddings,
    # TTS, transcrição, imagem, moderação e modelos legados de completion).
    # Filtramos por prefixo de família e removemos essas categorias por substring.
    _MODELO_PREFIXOS_CHAT = ("gpt-", "o1", "o3", "o4", "chatgpt")
    _MODELO_SUBSTRINGS_EXCLUIDAS = (
        "embedding", "tts", "transcribe", "whisper", "dall-e", "image",
        "moderation", "audio", "realtime", "babbage", "davinci", "codex",
        "sora", "instruct",
    )

    # ------------------------------------------------------------------
    # Configuração / guardrails
    # ------------------------------------------------------------------

    @staticmethod
    def _habilitada() -> bool:
        """Indica se a IA está ligada (kill switch via SystemSetting `ia.habilitado`).

        Returns:
            True quando habilitada (padrão). False corta a IA sem deploy.
        """
        return bool(ConfiguracaoService.get("ia.habilitado", True))

    @staticmethod
    def _api_key() -> str:
        """Retorna a chave de API própria do Sistur (separada da do bot).

        Returns:
            Segredo `openai.api_key`, `SISTUR_OPENAI_API_KEY` ou string vazia.
        """
        try:
            from app.services.secret_service import SecretService

            secret_value = SecretService.get(SecretService.OPENAI_API_KEY)
            if secret_value:
                return secret_value.strip()
        except Exception:
            pass
        return os.environ.get("SISTUR_OPENAI_API_KEY", "").strip()

    @classmethod
    def _modelo(cls, override: str | None = None, ator_id: int | None = None) -> str:
        """Resolve o modelo de chat a usar.

        Prioridade: argumento explícito > 1º modelo permitido da função do
        operador (`IARoleConfig`) > SystemSetting `ia.modelo` > env > padrão.

        A função do operador entra acima do padrão global justamente para
        permitir modelo mais capaz a quem lida com dado financeiro/RH,
        mantendo as demais funções num modelo econômico.

        ATENÇÃO: `override` é aceito como já validado. Quando ele vier do
        cliente (seletor de modelo do chat), quem chama **precisa** ter
        passado antes por `IAConfigService.validar_modelo` — senão qualquer
        operador poderia pedir o modelo mais caro por requisição forjada.

        Args:
            override: Modelo já validado, se houver.
            ator_id: Operador da chamada, para resolver o modelo da função.

        Returns:
            Identificador do modelo (ex.: 'gpt-4o-mini').
        """
        if override:
            return override

        if ator_id:
            try:
                from app.services.ia_config_service import IAConfigService

                modelo_da_funcao = IAConfigService.modelo_padrao_para(ator_id)
                if modelo_da_funcao:
                    return modelo_da_funcao
            except Exception:
                # Configuração indisponível não pode derrubar a IA — cai no padrão.
                pass

        return (
            ConfiguracaoService.get("ia.modelo", None)
            or os.environ.get("SISTUR_OPENAI_MODEL")
            or cls._MODELO_PADRAO
        )

    @staticmethod
    def _verificar_limite(ator_id: int | None) -> None:
        """Bloqueia a chamada se o operador estourou o teto diário da função.

        Verificado antes de falar com a OpenAI — uma chamada que já nasceria
        acima do teto não deve ser feita nem cobrada.

        Args:
            ator_id: Operador da chamada. None (job de sistema) não é limitado.

        Raises:
            LimiteDiarioExcedidoError: Se o gasto do dia já alcançou o teto.
        """
        from app.services.ia_config_service import IAConfigService

        IAConfigService.verificar_limite(ator_id)

    @classmethod
    def _embed_modelo(cls, override: str | None = None) -> str:
        """Resolve o modelo de embedding a usar.

        Args:
            override: Modelo informado pela chamada, se houver.

        Returns:
            Identificador do modelo de embedding.
        """
        if override:
            return override
        return (
            ConfiguracaoService.get("ia.modelo_embedding", None)
            or os.environ.get("SISTUR_OPENAI_EMBED_MODEL")
            or cls._EMBED_MODELO_PADRAO
        )

    @classmethod
    def _cliente(cls):
        """Instancia o cliente OpenAI (import lazy) com timeout configurado.

        Returns:
            Instância de openai.OpenAI pronta para uso.

        Raises:
            LLMDesabilitadoError: Se a IA estiver desligada pelo kill switch.
            LLMIndisponivelError: Se a chave não estiver configurada ou a SDK ausente.
        """
        if not cls._habilitada():
            raise LLMDesabilitadoError("IA desabilitada (ia.habilitado=false).")

        key = cls._api_key()
        if not key:
            raise LLMIndisponivelError("SISTUR_OPENAI_API_KEY não configurada.")

        try:
            from openai import OpenAI  # import lazy — não força dependência em testes
        except ImportError as exc:  # pragma: no cover - ambiente sem a SDK
            raise LLMIndisponivelError("SDK openai não instalada.") from exc

        return OpenAI(api_key=key, timeout=cls._TIMEOUT_PADRAO)

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------

    @classmethod
    def completar(
        cls,
        mensagens: list[dict],
        *,
        modelo: str | None = None,
        max_tokens: int | None = None,
        temperatura: float = 0.3,
        modulo: str = "geral",
        ator_id: int | None = None,
    ) -> str:
        """Gera uma resposta de texto a partir de uma lista de mensagens.

        Args:
            mensagens: Lista no formato OpenAI ([{"role": "...", "content": "..."}]).
            modelo: Override do modelo; None usa a resolução padrão.
            max_tokens: Limite de tokens da resposta. None usa o padrão do service.
            temperatura: Criatividade (0-2). Baixa para respostas factuais.
            modulo: Módulo de origem (para o log de uso).
            ator_id: Operador que disparou a ação (para o log de uso).

        Returns:
            Texto da resposta do modelo.

        Raises:
            LLMDesabilitadoError: IA desligada pelo kill switch.
            LLMIndisponivelError: Falha de comunicação, quota ou configuração.
            LimiteDiarioExcedidoError: Operador estourou o teto diário da função.
        """
        cls._verificar_limite(ator_id)
        modelo_efetivo = cls._modelo(modelo, ator_id)
        cliente = cls._cliente()
        inicio = time.monotonic()
        try:
            resp = cliente.chat.completions.create(
                model=modelo_efetivo,
                messages=mensagens,
                max_tokens=max_tokens or cls._MAX_TOKENS_PADRAO,
                temperature=temperatura,
            )
        except LLMError:
            raise
        except Exception as exc:
            cls._registrar_uso(
                operacao="completion", modulo=modulo, ator_id=ator_id,
                modelo=modelo_efetivo, usage=None,
                latencia_ms=cls._ms(inicio), sucesso=False, erro=str(exc),
            )
            raise LLMIndisponivelError(f"Falha na chamada de IA: {exc}") from exc

        cls._registrar_uso(
            operacao="completion", modulo=modulo, ator_id=ator_id,
            modelo=modelo_efetivo, usage=getattr(resp, "usage", None),
            latencia_ms=cls._ms(inicio), sucesso=True,
        )
        return (resp.choices[0].message.content or "").strip()

    @classmethod
    def chamar_com_ferramentas(
        cls,
        mensagens: list[dict],
        tools: list[dict],
        tool_dispatch: dict[str, Callable[..., Any]],
        *,
        modelo: str | None = None,
        max_tokens: int | None = None,
        temperatura: float = 0.2,
        modulo: str = "geral",
        ator_id: int | None = None,
        max_rounds: int | None = None,
    ) -> dict:
        """Executa um loop de function calling com despacho **in-process**.

        Quando o modelo decide chamar uma ferramenta, o despacho é uma chamada de
        função Python direta (`tool_dispatch[nome](**args)`) — nunca HTTP nem n8n.
        O loop repete até o modelo responder sem novas ferramentas ou atingir
        `max_rounds`.

        Args:
            mensagens: Histórico inicial (formato OpenAI).
            tools: Schemas das ferramentas (formato `tools` da OpenAI).
            tool_dispatch: Mapa nome → callable Python que executa a ferramenta.
            modelo: Override do modelo.
            max_tokens: Limite de tokens por rodada.
            temperatura: Criatividade.
            modulo: Módulo de origem (log).
            ator_id: Operador (log).
            max_rounds: Máximo de rodadas modelo↔ferramenta. None usa o padrão.

        Returns:
            Dict com:
                - 'resposta' (str): texto final do modelo. Vazio quando 'erro' presente.
                - 'tool_calls' (list): [{nome, argumentos, resultado}] na ordem executada.
                - 'rounds' (int): número de rodadas consumidas.
                - 'erro' (str, opcional): presente quando o loop atinge `max_rounds`
                  sem uma resposta final do modelo — nunca uma resposta vazia sem
                  explicação. O chamador (rota `/admin/ia/perguntar`) deve tratar
                  a presença desta chave como falha e devolver `ok: false`.

        Raises:
            LLMDesabilitadoError: IA desligada pelo kill switch.
            LLMIndisponivelError: Falha de comunicação, quota ou configuração.
            LimiteDiarioExcedidoError: Operador estourou o teto diário da função.
        """
        cls._verificar_limite(ator_id)
        modelo_efetivo = cls._modelo(modelo, ator_id)
        cliente = cls._cliente()
        limite = max_rounds or cls._MAX_TOOL_ROUNDS
        inicio_total = time.monotonic()

        historico = list(mensagens)
        rastro_tools: list[dict] = []
        rounds = 0

        while rounds < limite:
            rounds += 1
            inicio = time.monotonic()
            try:
                resp = cliente.chat.completions.create(
                    model=modelo_efetivo,
                    messages=historico,
                    tools=tools,
                    tool_choice="auto",
                    max_tokens=max_tokens or cls._MAX_TOKENS_PADRAO,
                    temperature=temperatura,
                )
            except LLMError:
                raise
            except Exception as exc:
                cls._registrar_uso(
                    operacao="tool_call", modulo=modulo, ator_id=ator_id,
                    modelo=modelo_efetivo, usage=None,
                    latencia_ms=cls._ms(inicio), sucesso=False, erro=str(exc),
                )
                raise LLMIndisponivelError(f"Falha na chamada de IA: {exc}") from exc

            cls._registrar_uso(
                operacao="tool_call", modulo=modulo, ator_id=ator_id,
                modelo=modelo_efetivo, usage=getattr(resp, "usage", None),
                latencia_ms=cls._ms(inicio), sucesso=True,
            )

            mensagem = resp.choices[0].message
            tool_calls = getattr(mensagem, "tool_calls", None)

            if not tool_calls:
                return {
                    "resposta": (mensagem.content or "").strip(),
                    "tool_calls": rastro_tools,
                    "rounds": rounds,
                }

            # Reinjeta a mensagem do assistente (com os tool_calls) no histórico.
            historico.append(mensagem.model_dump(exclude_none=True))

            # Despacha cada ferramenta IN-PROCESS e devolve o resultado ao modelo.
            for tc in tool_calls:
                nome = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except (ValueError, TypeError):
                    args = {}

                fn = tool_dispatch.get(nome)
                if fn is None:
                    resultado: Any = {"erro": f"Ferramenta '{nome}' não registrada."}
                else:
                    try:
                        resultado = fn(**args)
                    except Exception as exc:  # erro da tool não derruba o loop
                        resultado = {"erro": str(exc)}

                rastro_tools.append(
                    {"nome": nome, "argumentos": args, "resultado": resultado}
                )
                historico.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(resultado, ensure_ascii=False, default=str),
                })

        # Atingiu o limite de rodadas sem resposta final — falha explícita, não
        # uma resposta vazia silenciosa. Registrado como falha em IAUsageLog
        # (visível no painel /admin/ia/logs) para detectar perguntas que
        # sistematicamente estouram o limite de ferramentas encadeadas.
        erro_limite = (
            "A operação atingiu o limite de etapas (muitas ferramentas encadeadas "
            "em sequência). Tente reformular a pergunta de forma mais específica "
            "ou dividir em partes menores."
        )
        cls._registrar_uso(
            operacao="tool_call", modulo=modulo, ator_id=ator_id,
            modelo=modelo_efetivo, usage=None,
            latencia_ms=cls._ms(inicio_total), sucesso=False, erro="Limite de rodadas atingido",
        )
        return {
            "resposta": "",
            "tool_calls": rastro_tools,
            "rounds": rounds,
            "erro": erro_limite,
        }

    @classmethod
    def gerar_embedding(
        cls,
        texto: str,
        *,
        modelo: str | None = None,
        modulo: str = "embeddings",
        ator_id: int | None = None,
    ) -> list[float]:
        """Gera o vetor de embedding de um texto (para pgvector / redundância).

        Args:
            texto: Conteúdo a embeddar.
            modelo: Override do modelo de embedding.
            modulo: Módulo de origem (log).
            ator_id: Operador (log).

        Returns:
            Lista de floats (vetor do embedding).

        Raises:
            LLMDesabilitadoError: IA desligada pelo kill switch.
            LLMIndisponivelError: Falha de comunicação, quota ou configuração.
        """
        cls._require(texto, "texto")
        modelo_efetivo = cls._embed_modelo(modelo)
        cliente = cls._cliente()
        inicio = time.monotonic()
        try:
            resp = cliente.embeddings.create(model=modelo_efetivo, input=texto)
        except LLMError:
            raise
        except Exception as exc:
            cls._registrar_uso(
                operacao="embedding", modulo=modulo, ator_id=ator_id,
                modelo=modelo_efetivo, usage=None,
                latencia_ms=cls._ms(inicio), sucesso=False, erro=str(exc),
            )
            raise LLMIndisponivelError(f"Falha ao gerar embedding: {exc}") from exc

        cls._registrar_uso(
            operacao="embedding", modulo=modulo, ator_id=ator_id,
            modelo=modelo_efetivo, usage=getattr(resp, "usage", None),
            latencia_ms=cls._ms(inicio), sucesso=True,
        )
        return list(resp.data[0].embedding)

    @classmethod
    def listar_modelos_disponiveis(cls, *, incluir_snapshots: bool = False) -> list[str]:
        """Lista os modelos de chat aos quais a chave configurada tem acesso.

        Consulta `GET /v1/models` e filtra para o que faz sentido no assistente.
        **A OpenAI não expõe preço nessa API** — o retorno tem apenas
        `id`/`created`/`object`/`owned_by`. Por isso o multiplicador de consumo
        (`IAModelMultiplier`) continua sendo calibrado à mão; esta lista serve
        para escolher o modelo certo sem erro de digitação e para ver o que a
        chave de fato libera.

        Args:
            incluir_snapshots: Se True, mantém as versões datadas
                (ex.: ``gpt-4o-2024-08-06``). Por padrão só os aliases estáveis,
                que é o que se quer fixar numa configuração de produção.

        Returns:
            Lista de ids ordenada alfabeticamente.

        Raises:
            LLMDesabilitadoError: IA desligada pelo kill switch.
            LLMIndisponivelError: Chave ausente, SDK ausente ou falha de rede.
        """
        cliente = cls._cliente()
        try:
            modelos = list(cliente.models.list())
        except Exception as exc:
            raise LLMIndisponivelError(f"Falha ao listar modelos: {exc}") from exc

        ids = []
        for modelo in modelos:
            model_id = str(getattr(modelo, "id", "") or "")
            if not model_id.startswith(cls._MODELO_PREFIXOS_CHAT):
                continue
            if any(x in model_id for x in cls._MODELO_SUBSTRINGS_EXCLUIDAS):
                continue
            if not incluir_snapshots and re.search(r"-\d{4}-\d{2}-\d{2}$", model_id):
                continue
            ids.append(model_id)

        return sorted(set(ids))

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    @staticmethod
    def _ms(inicio: float) -> int:
        """Converte um instante monotônico inicial em latência decorrida (ms)."""
        return int((time.monotonic() - inicio) * 1000)

    @staticmethod
    def _registrar_uso(
        *,
        operacao: str,
        modulo: str,
        ator_id: int | None,
        modelo: str,
        usage: Any,
        latencia_ms: int,
        sucesso: bool,
        erro: str | None = None,
    ) -> None:
        """Registra a chamada em `IAUsageLog` (best-effort — nunca derruba a IA).

        Args:
            operacao: 'completion', 'tool_call' ou 'embedding'.
            modulo: Módulo de origem.
            ator_id: Operador (ou None em operação de sistema).
            modelo: Modelo usado.
            usage: Objeto `usage` retornado pela API (ou None em falha).
            latencia_ms: Latência da chamada.
            sucesso: Se a chamada concluiu sem erro.
            erro: Mensagem resumida do erro, quando houver.
        """
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0) or (prompt + completion)

        # Consumo congelado no momento da chamada — se o multiplicador do
        # modelo mudar depois, o histórico continua refletindo o que a chamada
        # consumiu de fato quando aconteceu.
        ponderados = None
        try:
            from app.services.ia_config_service import IAConfigService

            ponderados = IAConfigService.tokens_ponderados(modelo, total)
        except Exception:  # sem config não impede o registro do uso
            ponderados = None

        try:
            db.session.add(IAUsageLog(
                operacao=operacao,
                modulo=modulo,
                ator_id=ator_id,
                modelo=modelo,
                prompt_tokens=prompt,
                completion_tokens=completion,
                total_tokens=total,
                latencia_ms=latencia_ms,
                tokens_ponderados=ponderados,
                sucesso=sucesso,
                erro=(erro[:255] if erro else None),
            ))
            db.session.commit()
        except Exception:  # logging é best-effort; não propaga
            db.session.rollback()
