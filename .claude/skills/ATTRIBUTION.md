# Atribuição de Skills de Terceiros

As skills abaixo foram derivadas do pacote **ui-ux-pro-max-skill** da NextLevelBuilder,
licenciado sob **Apache License 2.0**.

- Fonte: https://github.com/nextlevelbuilder/ui-ux-pro-max-skill
- Licença: Apache 2.0 (ver `ui-ux-pro-max/LICENSE`)

| Skill local | Origem upstream | Adaptação |
|---|---|---|
| `ui-ux-pro-max/` | `src/ui-ux-pro-max/` + `.claude/skills/ui-ux-pro-max/SKILL.md` | Copiado funcional (scripts + data + templates). Sem dependências externas. |
| `design-system/` | `.claude/skills/design-system/` | Copiado integral (tokens + specs; inclui geração de slides do upstream, não usada). |
| `ui-styling/` | `.claude/skills/ui-styling/` | **Reduzido a Tailwind**: removidos shadcn/React e fontes de canvas; SKILL.md reescrito para o stack Jinja2/CDN do SISTUR. |

Skills do upstream **não** incorporadas (fora do escopo de um ERP): `design` (logo/ícone/CIP
via Gemini), `banner-design`, `slides`, `brand`.
