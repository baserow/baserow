# Frontend guidelines

Applies to `web-frontend/`, `premium/web-frontend/` and `enterprise/web-frontend/`. Run commands from the repo root.

## Tests and lint

- `just f test` runs the core and premium Vitest suites, not enterprise; use `just f yarn test:enterprise` for that.
- One file: `just f yarn test:core path/to/test`.
- `just f ci-test` runs with coverage.
- `just f lint` and `just f fix` run ESLint, Stylelint and Prettier.

## Vue

- Prefer the Composition API for new components.
- Render functions use Vue 3 semantics: import `h` from `vue` instead of expecting `render(h)` to receive it.
- Files containing JSX need a `.jsx` or `.tsx` extension so Vite can parse them.

## Styles

- Put styles in a dedicated SCSS file imported through the matching SCSS bundle. Don't add `<style>` or `<style scoped>` blocks to components.
- Class names follow the BEM naming already used in `modules/`.
- Use `$palette-*` colour variables. `$color-*` are legacy aliases; don't use them in new styles.
