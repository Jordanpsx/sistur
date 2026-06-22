# IA Interna do Sistur

> Assistente administrativo nativo do Sistur. Não usa n8n nem Bot API HTTP:
> roda dentro do Flask, chama `LLMService` e despacha tools in-process.

## Escopo Atual

- Acesso restrito a `super_admin`.
- Chat administrativo em `/admin/ia/`.
- Cofre de segredos em `/admin/ia/segredos`.
- Tools read-only de Reservas via `AIToolsService`.
- Segredos sensíveis via `SecretService`, com valor criptografado e máscara.

## Rotas

### `GET /admin/ia/`

Renderiza o chat interno da IA.

**Auth:** sessão de funcionário + role `is_super_admin=True`.

Mostra aviso quando:

- `openai.api_key`/`SISTUR_OPENAI_API_KEY` não está configurada;
- `ia.habilitado=false`.

### `POST /admin/ia/perguntar`

Executa uma rodada do assistente.

**Auth:** sessão de funcionário + role `is_super_admin=True`.

**Content-Type:** `application/json`

Payload:

```json
{
  "mensagem": "Quais reservas pendentes temos?",
  "historico": [
    {"role": "user", "content": "mensagem anterior"},
    {"role": "assistant", "content": "resposta anterior"}
  ]
}
```

Resposta:

```json
{
  "ok": true,
  "resposta": "Texto final do modelo",
  "tool_calls": [{"nome": "buscar_reservas", "argumentos": {"q": "joao"}}],
  "rounds": 2
}
```

Erros esperados:

| Status | Condição |
|---|---|
| `400` | Mensagem vazia |
| `401` | Sessão expirada |
| `403` | Operador não é super admin |
| `503` | IA desabilitada ou indisponível |

## Cofre de Segredos

### `GET /admin/ia/segredos`

Lista segredos configuráveis, exibindo apenas status e máscara.

### `POST /admin/ia/segredos/salvar`

Salva/atualiza segredo permitido pelo catálogo.

Form fields:

| Campo | Obrigatório | Descrição |
|---|---|---|
| `key` | Sim | Chave do segredo, ex. `openai.api_key` |
| `value` | Sim | Valor bruto a criptografar |

O valor bruto nunca é renderizado de volta.

### `POST /admin/ia/segredos/<key>/remover`

Desativa um segredo permitido pelo catálogo.

## Segurança

- A IA usa `ActorContext` do operador logado.
- Tools aplicam `ReservaAccessPolicy`.
- O modelo recebe apenas dados já filtrados/redigidos.
- O histórico enviado ao modelo é limitado no backend.
- Segredos são auditados sem valor bruto e sem ciphertext.

## Testes

Cobertura principal:

- `tests/blueprints/test_ia_routes.py`
- `tests/services/test_llm_service.py`
- `tests/services/test_ai_tools_service.py`
- `tests/services/test_secret_service.py`
