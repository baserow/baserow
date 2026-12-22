---
name: Dark Mode
description: Keep new or changed frontend UI correct in both the light and the dark theme. Use whenever you add or restyle a component, page, illustration, chart or anything else that paints colour in web-frontend, premium or enterprise.
version: 1.0.0
---

# Dark Mode

Baserow has a light and a dark theme. Dark is not a second stylesheet: the
palette is served as CSS custom properties, and `:root[data-theme='dark']`
gives the same properties dark values. A component styled with the palette is
dark-ready without any work of its own.

Where it lives:

- `web-frontend/modules/core/assets/scss/colors.scss`: `$palette` (light
  values), `$palette-dark` (the light to dark mapping) and
  `$palette-dark-surfaces` (dark-only surface greys).
- `web-frontend/modules/core/assets/scss/palette.scss`: emits both themes and
  the roles below.
- `web-frontend/modules/core/theme.js`: the head script that sets
  `data-theme` before the first paint, plus `isDarkTheme()`,
  `paletteColor(name)` and `watchTheme(callback)` for JS.

## Rules

1. **Colour only through the palette.** Use `$palette-*` variables. Never a hex
   value, `$white`/`$black` for a surface, a named colour, or a legacy
   `$color-*` alias in new styles. A hard-coded colour stays light in dark.
   `$palette-extra` in `colors.scss` holds old one-off light values that are not
   a palette step. It is there to keep light as it was: do not add to it.
2. **Pick the variable by role, not by the hex it has in light.**
   - Floating surfaces (context menus, modals, dropdowns, popovers, cards on
     a page): `$palette-surface-raised`, hover `$palette-surface-raised-hover`.
   - In dark, a line, hover or selection is always lighter than its surface.
     The surfaces listed in `palette.scss` (menus, modals, cards, side panels,
     toasts) lift `$palette-neutral-100` and `-200` a step for this. Add a new
     floating surface to that list.
   - Buttons, with a label or only an icon: `$palette-surface-raised`, hover
     `-hover`, pressed `$palette-surface-raised-active`. Fields keep
     `$palette-neutral-0`.
   - Recessed tracks (segmented control, sunken inputs):
     `$palette-surface-sunken`.
   - Shadows: `$palette-shadow`. Modal veils: `$palette-overlay`.
   - The page and table cells: `$palette-neutral-0`.
   - Text on a coloured fill (a primary button): `$white`, which stays white.
   - The `-700` steps are for coloured text and turn lighter in dark. A fill
     under white content must not: write `palette-raw($palette-blue-700)`.
   - Strong lines (a disabled or dashed outline): `$palette-line-strong`, not
     `$palette-neutral-600`, which is muted text in dark.
   - Muted text: `$palette-neutral-700` or stronger. `-600` is for icons and
     placeholders at most.
   - Select option colours come from `.background-color--*`, which has its own
     dark tints (`$tag-dark-hues` in `colors.scss`). A new option colour needs
     an entry there.
3. **Transparency** goes through `with-alpha($palette-x, 0.5)`, not `rgba()`,
   `lighten()` or `darken()`: Sass colour functions cannot read a CSS variable.
4. **Colours painted from JS** (a canvas, an SVG built in code, a chart) do
   not follow CSS. Read them with `paletteColor('neutral-200')` and repaint on
   `watchTheme()`. Charts: call `followThemeInCharts(onChange)` from
   `modules/core/chartTheme.js` in `created()`, before the chart exists, and
   let `onChange` create the chart again by changing its `key`: Chart.js copies
   its colours when a chart is created. See `ActiveUsers.vue`.
5. **Images with dark ink** (logos, illustrations, outlined icons as files)
   need a dark variant, swapped in CSS:
   `:root[data-theme='dark'] & .x--light { display: none }` and the reverse
   for `.x--dark`. See `Logo.vue` and `AgentChatIntro.vue`.
6. **Form fields** get a transparent background in dark from `base.scss`; give
   a field its own background only when it must differ from its container.
7. **Exceptions are a last resort.** If the mapping gives a wrong result,
   first check that the right role is used (rule 2). Only then write a
   dark-only rule, next to the light one, with a comment that says why:

   ```scss
   .thing {
     background-color: $palette-neutral-50;

     // Why light and dark need different steps here.
     :root[data-theme='dark'] & {
       background-color: $palette-surface-raised;
     }
   }
   ```
8. **Light must not change.** A change for dark keeps every light value as it
   was. Compare light screenshots before and after.
9. **Pages that stay light**: published and previewed Application Builder
   sites (`.page-preview` re-declares the light palette) and public forms.
   Shared views follow the visitor's theme.

## Checking

- Open the page with `?theme=dark` (it is stored; `?theme=light` to go back),
  or pick it in My settings, Appearance.
- Look for: text or icons that vanish, light patches (a hard-coded white),
  surfaces that merge with what is under them, and the browser's own grey
  field fill on an input.
- Check hover, focus, selected and disabled states, and any open menu or
  modal, in both themes.
