# UI Review — Template Audit

Use when: reviewing existing templates, delivering a UI feature, or before any push with template changes.

---

## What to Audit

### 1. CSS Variables (white-label compliance)

Search for hardcoded hex that should be variables:

```bash
grep -rn "#0d9488\|#0f766e\|#134e4a\|#ccfbf1" app/templates/
```

All brand colors must use `var(--primary)`, `var(--primary-dark)`, `var(--primary-light)`, etc.
Neutral colors (slate, gray) and state colors (red, green, amber) may be hardcoded.

### 2. Touch Targets

Buttons and links smaller than 44px are inaccessible on mobile.

Check for:
- `<button>` without sufficient padding
- Inline `<a>` tags without an expanded tap area
- Clickable icons without a wrapper with min-height

Standard fix:
```css
min-height: 44px;
display: flex;
align-items: center;
```

### 3. Horizontal Scroll

Check for elements that break the viewport at 375px:
- Tables without `overflow-x: auto`
- Grids with fixed `grid-template-columns` that don't collapse
- Flex rows that don't wrap (`flex-wrap: nowrap`)
- Elements with `width` larger than `100vw`

### 4. Font Sizes

```bash
grep -n "font-size:\s*[0-9]\{1,2\}px" app/templates/<module>/
```

Minimums: body ≥ 14px, labels ≥ 12px, monospace (CPF, balance) ≥ 13px.

### 5. Forms on Mobile

- Inputs must be `width: 100%` below `sm:` (640px)
- Never two inputs side-by-side on mobile
- `select` and `textarea` follow the same rule

### 6. Side-by-Side Cards / Hero Sections

Two-column desktop layouts must collapse to one column on mobile:

```css
/* Correct pattern */
display: grid;
grid-template-columns: 1fr;           /* mobile */

@media (min-width: 640px) {
  grid-template-columns: 1fr 1fr;     /* sm+ */
}
```

---

## Delivery Checklist

Before marking any template as done:

- [ ] Tested at 375px (iPhone SE) in DevTools
- [ ] Tested at 768px (iPad portrait)
- [ ] No hardcoded brand hex colors
- [ ] All buttons/links have touch target ≥ 44px
- [ ] No element causes horizontal scroll
- [ ] Text readable without zooming
- [ ] Forms usable with on-screen keyboard (inputs not hidden behind it)

---

## Common Fixes

**Table breaking on mobile:**
```html
<div style="overflow-x: auto; -webkit-overflow-scrolling: touch;">
  <table>...</table>
</div>
```

**Button too small:**
```html
<button style="min-height: 44px; padding: 0 16px;">Action</button>
```

**Grid not collapsing:**
```css
.grid-2col {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
}
@media (min-width: 640px) {
  .grid-2col { grid-template-columns: 1fr 1fr; }
}
```

**Hardcoded brand color:**
```css
/* Before */
background: #0d9488;
/* After */
background: var(--primary);
```
