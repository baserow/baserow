# Frontend guidelines

Applies to `web-frontend/`, `premium/web-frontend/` and `enterprise/web-frontend/`. Run commands from the repo root.

## Tests and lint

- `just f test` runs the core and premium Vitest suites, not enterprise; use `just f yarn test:enterprise` for that.
- One file: `just f yarn test:core --run test/unit/core/store/auth.spec.js`. Paths are relative to `web-frontend/`. Premium and enterprise files need their own script and a `../` path: `just f yarn test:premium --run ../premium/web-frontend/test/unit/...` or `just f yarn test:enterprise --run ../enterprise/web-frontend/test/unit/...`.
- `just f ci-test` runs with coverage.
- `just f lint` and `just f fix` run ESLint, Stylelint and Prettier.

## Vue

- Prefer the Composition API for new components.
- Render functions use Vue 3 semantics: import `h` from `vue` instead of expecting `render(h)` to receive it.
- Files containing JSX need a `.jsx` or `.tsx` extension so Vite can parse them.

## Styles

- Keep styles in dedicated SCSS files imported through the matching bundle. Until both [scoped style pilots](../docs/development/code-quality.md#component-styles) are validated, add `<style scoped>` only for `BadgeCounter` and the button styles shared by `ABButton` and `ABLink`.
- Use descriptive BEM names for global, shared and public classes. BEM is optional for private scoped classes. Preserve names used by other components, tests or app authors.
- Use `$palette-*` colour variables. `$color-*` are legacy aliases; don't use them in new styles.
