---
name: ui-styling
description: "Tailwind CSS styling reference for the SISTUR Jinja2 templates: utility classes, mobile-first responsive breakpoints, and theme customization. Use when building or reviewing templates, implementing responsive layouts, or adjusting spacing/typography/colors. Scoped to Tailwind only — shadcn/React and canvas-font tooling from the upstream skill were intentionally removed (SISTUR uses server-rendered Jinja2 with Tailwind via CDN)."
license: Apache-2.0
---

# UI Styling — Tailwind CSS (SISTUR)

Referência de Tailwind CSS para os templates Jinja2 do SISTUR. Conteúdo derivado da
skill `ui-styling` do pacote ui-ux-pro-max (Apache 2.0), reduzido ao escopo que se
aplica ao projeto: **apenas Tailwind**.

> **O que foi removido do upstream e por quê:** shadcn/ui e exemplos React (o SISTUR
> renderiza no servidor com Jinja2, não usa React) e as fontes para geração de pôster
> em canvas (não há geração de imagem no ERP). Se um dia o stack mudar, o pacote completo
> está em https://github.com/nextlevelbuilder/ui-ux-pro-max-skill.

## Regras do projeto que prevalecem

Estas regras do SISTUR têm precedência sobre qualquer exemplo das referências abaixo
(ver `.claude/skills/architecture.md` seção 4 e `.claude/skills/ui-review.md`):

- **Mobile-first**: layout funciona a 375px antes de qualquer breakpoint.
- **Cores de marca via CSS variables**: `var(--primary)`, `var(--primary-dark)` — nunca hex
  hardcoded para cor de marca (white-label).
- **Touch targets ≥ 44px**; body ≥ 14px; sem scroll horizontal a 375px.
- **Tailwind via CDN** (`cdn.tailwindcss.com`) — não há build step nem `tailwind.config.js`
  versionado; customização de tema é feita inline no `<script>tailwind.config</script>` de
  cada template quando necessário.

## Referências

| Tópico | Arquivo |
|---|---|
| Classes utilitárias (layout, spacing, tipografia, cores, bordas, sombras) | `references/tailwind-utilities.md` |
| Breakpoints mobile-first e utilitários responsivos | `references/tailwind-responsive.md` |
| Customização de tema, utilitários custom, plugins | `references/tailwind-customization.md` |

> A `references/tailwind-customization.md` assume um `tailwind.config.js` com build. No SISTUR
> (Tailwind via CDN), aplicar as mesmas extensões de tema dentro de
> `<script>tailwind.config = { theme: { extend: { ... } } }</script>` no `<head>` do template.
