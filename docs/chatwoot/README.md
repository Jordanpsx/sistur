# Módulo: chatwoot

Prefixo: `/chatwoot` · Blueprint: `app/blueprints/chatwoot/routes.py` · Service:
`app/services/chatwoot_service.py` (`ChatwootService`)

Integração com o Chatwoot (CRM de WhatsApp externo, container `chatwoot-rails-1` — ver
`CLAUDE.md`). **Este blueprint só serve a UI embutida para a equipe** — a comunicação
servidor-a-servidor com a API do Chatwoot é toda feita pelo `ChatwootService`, chamado a partir
daqui e também (de forma duplicada, ver abaixo) de dentro do blueprint `reservas`.

---

## Rotas

| Rota | Auth | Propósito |
|---|---|---|
| `GET /chatwoot/` | `@login_required` (sem permissão RBAC específica) | Iframe do painel Chatwoot completo |
| `GET /chatwoot/conversa/<int:conv_id>` | `@login_required` | Iframe apontando direto para uma conversa |

Nenhuma das duas é webhook — são só telas para a equipe usar a UI padrão do Chatwoot dentro do
Sistur. Não existe permissão de grupo `"chatwoot"` no catálogo de RBAC — basta estar logado.

> A docstring do módulo (`routes.py`) está desatualizada: cita `GET /chatwoot/inbox/<id>`, uma
> rota que **não existe**. A rota real é `/chatwoot/conversa/<int:conv_id>`.

**Inconsistência a saber:** `conversa()` monta a URL com `accounts/1/conversations/{id}`
— o `1` é hardcoded, não lê `CHATWOOT_ACCOUNT_ID` do config (diferente do equivalente em
`reservas/routes.py`, que lê do `current_app.config`).

---

## Sem modelo próprio

Não existe `app/models/chatwoot.py`. Os únicos vestígios de Chatwoot em modelos são:

- `ReservaSource.inbox_id` (Integer, unique, nullable) + `.inbox_name` — vincula um venue a um
  inbox do Chatwoot, usado pro roteamento automático do bot.
- `BotConversationState.provider` (default `"chatwoot"`) — só um rótulo, sem lógica associada.

---

## `ChatwootService` — métodos

Pura Python, sem Flask, lê config via `os.environ` diretamente (comentário no código: "para
compatibilidade Cython").

| Método | Papel |
|---|---|
| `_buscar_contato(telefone)` *(privado)* | Busca fuzzy multi-variante — ver "Normalização de telefone", abaixo |
| `_criar_contato(nome, telefone)` *(privado)* | Cria contato com telefone em E.164 |
| `_atualizar_nome_contato(contact_id, nome)` *(privado)* | Corrige nome de contato criado automaticamente pelo WhatsApp sem nome de verdade |
| `_obter_conversa_no_inbox(contact_id, inbox_id)` *(privado)* | Última conversa **aberta** do contato naquele inbox — conversas fechadas não são reabertas |
| `_criar_conversa(contact_id, inbox_id)` *(privado)* | Cria conversa nova se não houver uma aberta |
| `_enviar_mensagem(conversation_id, mensagem)` *(privado)* | Envia mensagem de saída, não-privada |
| `_formatar_comprovante(reserva, source, payment_data)` *(privado)* | Monta o texto do comprovante em markdown do WhatsApp |
| **`enviar_comprovante_pagamento(reserva_id)`** | **Ponto de entrada público.** Orquestra tudo acima — ver fluxo abaixo |

Todas as chamadas HTTP ficam em `try/except Exception` amplo, logam e retornam `None`/`False` —
nunca propagam exceção. `enviar_comprovante_pagamento` tem uma segunda camada de try/except em
volta de tudo, loga em `error` com `exc_info=True` e retorna `False`.

---

## Fluxo de `enviar_comprovante_pagamento`

Chamado por `PaymentService` (`docs/pagamentos/README.md`) quando uma `Reserva` vira `PAID`,
sempre dentro de um `try/except` que só loga — **um Chatwoot fora do ar nunca derruba um
pagamento**.

1. Se `CHATWOOT_API_TOKEN` vazio, sai sem tentar nada.
2. Exige `reserva.source` e `source.inbox_id` configurados — sem isso, aborta com log apontando
   pra tela `/reservas/admin/sources` (onde se configura o inbox do venue).
3. Busca telefone em `reserva.metadata_info` (chaves `telefone`/`phone`/`tel`, nessa ordem).
4. Busca ou cria o contato no Chatwoot pelo telefone.
5. Se o nome atual do contato estiver vazio ou for só dígitos (`re.fullmatch(r"[\d\s\+\-\(\)]+",
   nome)`) — típico de contato que o WhatsApp cria só com o número — sobrescreve com
   `reserva.customer_name`.
6. Busca conversa **aberta** no inbox do venue; se não achar, cria uma nova.
7. Envia o comprovante formatado.

**Não há vínculo local entre contato do WhatsApp e `Funcionario`/cliente interno** — a
correspondência é sempre por telefone, direto contra a API do Chatwoot, a cada chamada.

---

## Normalização de telefone

Números brasileiros aparecem de forma inconsistente entre sistemas (com/sem `55`, com/sem o `9`
extra do celular). `_buscar_contato` gera variantes e tenta cada uma até achar:
`55+local`, `local` sem `55`, e — se o número tiver 11 dígitos com `9` na posição 2 — a variante
sem esse `9`, mais o sufixo dos últimos 8 dígitos como último recurso.

---

## Duplicação com `reservas/routes.py` — atenção ao editar

O blueprint `reservas` tem seu **próprio** código de integração Chatwoot, independente deste:

- `GET /reservas/chat` (`reservas.view`) — iframe igual ao deste blueprint.
- `GET /reservas/chat/abrir-contato` (`reservas.view`) — recebe `tel`/`nome`, repete **inline**
  a mesma lógica de normalização/busca/criação de contato e conversa (não reaproveita
  `ChatwootService`), e redireciona pro iframe já na conversa certa (ou pro perfil do contato, se
  não achar conversa).
- Helper interno `_chatwoot_inboxes()` — popula o `<select>` de inbox nos formulários de
  `ReservaSource` (`/reservas/admin/sources/novo` e `/editar`), ligando `ReservaSource.inbox_id`
  a um inbox real.

**Duas URLs base diferentes, cada uma hardcoded em dois lugares:** a pública
(`https://atendimento.cachoeiradogirassol.com.br`, só pro iframe do navegador) e a interna
(`http://chatwoot-rails-1:3000`, rede Docker, evita 401 que ocorre passando pelo proxy HTTPS —
comentário explícito no código). `ChatwootService._base_url()` lê `CHATWOOT_INTERNAL_URL` com
esse default; `reservas/routes.py` tem sua própria constante `_CHATWOOT_API_URL` com o mesmo
valor, mas **não** lê a env var — outra inconsistência entre os dois pontos de integração.

Se for corrigir um bug de contato/conversa, cheque se ele se repete no outro lugar.

---

## Variáveis de ambiente

| Variável | Lida por | Default | Papel |
|---|---|---|---|
| `CHATWOOT_API_TOKEN` | `ChatwootService` (`os.environ`) e `reservas/routes.py` (`current_app.config`) | `""` | Header `api_access_token` em toda chamada à API |
| `CHATWOOT_ACCOUNT_ID` | idem | `"1"` | Segmento de conta nas URLs da API |
| `CHATWOOT_INTERNAL_URL` | só `ChatwootService._base_url()` | `http://chatwoot-rails-1:3000` | Base interna Docker — `reservas/routes.py` tem o mesmo valor hardcoded, não configurável |

**Nota sobre o vault:** `SecretService.CHATWOOT_API_TOKEN = "chatwoot.api_token"` está
declarado como chave do cofre de segredos, mas **nenhum código lê essa chave** — o token real
sempre vem de `os.environ`/`current_app.config`, não do vault. Parece um caminho de migração
planejado e nunca finalizado — não documentar como se o vault já governasse este token (é o
item 1.2b do planning, ainda pendente).

---

## Testes

**Nenhum teste dedicado existe** — nem para `ChatwootService`, nem para as rotas deste
blueprint. As únicas menções a "chatwoot" em `tests/` são o default `provider="chatwoot"`
incidental em testes de outros módulos (`bot_conversation_state`, `bot_escalation`, etc.). Gap
conhecido, não uma omissão de busca.
