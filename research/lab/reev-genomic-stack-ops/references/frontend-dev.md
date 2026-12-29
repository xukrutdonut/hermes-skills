# Frontend development in the REEV fork (module recipe)

The casearchive module (api/casearchive + stores/casearchive + CaseArchiveCard + ProfileView section) is the reference implementation. Follow its shape; do not invent a new one.

## Module recipe

1. **Types first**: `frontend/src/api/<module>/types.ts` — mirror the backend schemas (`backend/app/schemas/...`) field-for-field, including nested objects (e.g. `CaseVariant.latest: AcmgAssessment | null`). Export union obj-type literal types and a `FailureInfo` + `isFailureInfo` helper.
2. **API client**: `frontend/src/api/<module>/api.ts` (+ `index.ts` re-export). Class docstring-style comment; constructor takes `apiBaseUrl ?? API_V1_BASE_PREFIX` from `@/api/common`; a `requestJson<T>` helper does fetch with `mode: 'cors'`, `credentials: 'include'`, accept/Content-Type application/json, and treats HTTP 204 as success with `data: undefined`. Return `{ok: boolean, data: T | FailureInfo}`.
3. **Pinia setup store**: `frontend/src/stores/<module>/store.ts` + `index.ts`, `defineStore('<name>', () => {...})` with refs `storeState`, `message`, and the entity refs. React to user changes via `MITT` (`@/lib/utils`) and `useUserStore` / `Events as UserStoreEvents` (`@/stores/user`).
4. **Card**: `frontend/src/components/<Name>Card/<Name>Card.vue` (Vuetify, pattern from ProfileBookmarksCard).
5. **View integration**: in `ProfileView.vue` add (a) `defineAsyncComponent(() => import('@/components/...'))`, (b) an enum member in `ProfileSection`, (c) a nav entry, (d) a `v-if` template block. NO new route in the router.
6. Verify: type-check → vitest → eslint+prettier on the new dirs → commit → push (auto-push without asking).

## Pitfalls

- Only use members that exist in `StoreState` (`src/ext/reev-frontend-lib/src/stores/types.ts`): `NoAuth` does NOT exist — `Initial` is the not-logged-in state. Check the enum before writing the store.
- Where TS fails to narrow `storeState.value` in templates/slots, cast `(storeState.value as StoreState)` rather than restructuring.
- In `v-btn` never put a bare boolean `icon` attribute alongside `:icon="..."` or `icon="mdi-..."` — duplicate prop trips vue-tsc. Use `size="small" variant="text"` + the bound icon + `:loading`.

## Tests (mirror caseInfo/store.spec.ts)

- `vitest-fetch-mock`: call `fetchMocker.enableMocks()` AND `resetMocks()` in `beforeEach` — resetting without enabling leaves real fetch enabled.
- NEVER wrap a spec that asserts on fetch-call state (`not.toHaveBeenCalled()`) in `describe.concurrent`: vitest runs the tests in shared workers, so call counters and the mock's queued responses bleed across tests and a test can fail or pass on another test's calls. Use a serial `describe(...)` when isolation matters (e.g. SeqvarBeaconNetworkCard.spec: the grch37 no-assembly test failed because 3 concurrent grch38 tests had already hit fetch).
- `createTestingPinia({stubActions: false})` + `setActivePinia`; pre-seed `user` and `caseInfo` stores via `initialState`.
- The module store's `initialize()` calls `userStore.initialize()`. When the user store is seeded `Initial`, that action performs REAL fetches (oauth2 providers list, current user) → mock both in order (empty array, then 401) or the test errors on unexpected requests. With `stubActions: false`, mock every fetch the whole action chain makes, in exact call order.
- Mutating actions that reload afterwards (e.g. markAlertRead reloads alerts + summary) REPLACE the in-memory list with the reload response — assert against the reload mock, not the pre-mutation fixture.

## Toolchain

- The vite/vitest 1.x config uses ESM `assert` syntax, removed in Node ≥22.13 — the default nvm node fails loading the config with a SyntaxError mentioning `assert`. Run tests with Node 20: `PATH=$HOME/.nvm/versions/node/v20.20.2/bin:$PATH npx vitest run <paths>`.
- `node_modules` can be empty on a fresh clone (`vue-tsc: not found`): `npm ci --no-audit --no-fund` first (it takes several minutes; run it in background and wait).
- If npm blocks install scripts (`npm warn install-scripts ... esbuild@0.x (postinstall)` not covered by allowScripts), esbuild's platform binary is missing and vitest dies on a misleading config-load SyntaxError. Fix: `npm rebuild --foreground-scripts`, then retry.
- Editing the lib then validating: `vim`/`patch` a component, run ONLY that spec by path, then `vue-tsc --noEmit --composite false` and `eslint` on the changed files — the lib's full test suite + typecheck are slow, scope them to what changed.
- `npm run type-check` reports pre-existing errors in `ext/reev-frontend-lib` and some cards — filter the output for the module's own paths instead of demanding a clean run.
