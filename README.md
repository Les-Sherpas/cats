# @les-sherpas/cats

Pixel-art cats (by default Biscuit, Pepper, Shadow and Butter; the host picks how many, their names and colours) that live along the bottom of a page. Each runs a utility-AI brain with its own personality, paced by a two-hour cat day (active at dawn and dusk, sleepy at night). The sprites come from a 52×34 atlas painted per coat from three SVG masks (`dark`, `body`, `light`).

Three entry points:

| Import                    | What                                                             |
| ------------------------- | ---------------------------------------------------------------- |
| `@les-sherpas/cats`       | Engine, cat day, `atlasSchema`, roster (`DEFAULT_CATS`, schemas) |
| `@les-sherpas/cats/dom`   | DOM renderer: `mountCatStrip`, `loadAtlas`                       |
| `@les-sherpas/cats/react` | React binding (default export `CatStrip`)                        |

## Install

The package is published to GitHub Packages. Add to `.npmrc`:

```
@les-sherpas:registry=https://npm.pkg.github.com
```

then `npm install @les-sherpas/cats`. `react` is an optional peer dependency (≥ 18), needed only for `/react`.

## Serve the assets

Copy `node_modules/@les-sherpas/cats/assets/*` to a static directory and pass its URL as `assets`, without a trailing slash. The renderer fetches `${assets}/atlas.json` and `${assets}/atlas-{dark,body,light}.svg`, once per page and per URL. `atlas.json` is validated with `atlasSchema` (Zod) on load; a malformed atlas is reported like an unreachable one.

## Usage

React:

```tsx
import CatStrip from '@les-sherpas/cats/react';

<CatStrip
  assets="/cats"
  zIndex={40}
  cats={[{ name: 'Tom', color: '#3366cc' }]}
/>;
```

The strip is mounted where the component sits (`display: contents` host), so `zIndex` competes in the caller's stacking context. Without `zIndex` no `z-index` is set. A changed `cats` updates the cats in place; a new array with the same content does nothing, so hosts may rebuild it every render.

`cats` is the roster, left to right (`DEFAULT_CATS` when omitted, at most `MAX_CATS` = 12, an empty array means no cats). Each cat is `{ name, color, knobs? }`: `name` up to 24 characters (empty: no tag), `color` a `#rrggbb` body colour. A colour equal to an atlas coat's `body` keeps that coat's painted shading; any other is shaded from it. `knobs` (personality) defaults to the default cat at the same position, cycling through the four. Unknown keys (a host's `id`) are ignored.

DOM:

```ts
import { mountCatStrip } from '@les-sherpas/cats/dom';

const strip = mountCatStrip({ assets: '/cats' }); // optional: parent, zIndex, cats
strip.setCats([{ name: 'Tom', color: '#3366cc' }]); // same count: cats keep their place
strip.destroy(); // safe before the atlas has loaded, and safe twice
```

Engine only, units are sprite pixels:

```ts
import {
  atlasSchema,
  createEngine,
  DEFAULT_CATS,
  knobsAt,
} from '@les-sherpas/cats';

const engine = createEngine(atlasSchema.parse(json));
const cat = engine.createCat({
  color: '#2B2B30',
  name: 'Shadow',
  knobs: knobsAt(DEFAULT_CATS, 2),
  x: 100,
});
engine.advance(cat, world, now); // per frame, per cat
engine.separate(cats, world); // after advancing every cat
engine.resized(cat, world); // when world.width changes
```

Styling hook: `--cats-tag-color` sets the name tags' colour (default `#707070`).

What a host can rely on:

- `pointer-events: none` and `aria-hidden="true"`: the strip never takes a click and is invisible to screen readers.
- `prefers-reduced-motion: reduce` → standing cats, no animation loop; the setting is followed live.
- A hidden tab does no work and resumes without the cats teleporting.
- An error (atlas fault) stops the loop with `console.error('cats: stopped', …)`, never the page. An unreachable or invalid atlas logs `cats: atlas unavailable` and removes the strip.
- An invalid roster logs `cats: invalid roster`: at mount the strip stays empty, on `setCats` the current cats stay.

## Back-office integration

These parts stay in `sherpas-bo`:

- the `sherpas-bo.cats` localStorage key and `useCatsPreference`;
- `CatStripGate`: `React.lazy` around `@les-sherpas/cats/react`, `console.error('cats: unavailable')` on a failed chunk;
- the "Chats" `DropdownMenuCheckboxItem` in `UserMenu`;
- mounting in `CustomLayout` with `zIndex={40}` (sidebar is `z-40`, dialogs `z-50`);
- `--cats-tag-color: var(--muted-foreground)`, so dark mode keeps working;
- copying the assets to `public/cats`.

After migration the BO deletes `src/components/cats/{cat-brain,cat-day,CatStrip}.ts(x)`, `src/cats-atlas.d.ts`, the Jest `^cats-atlas\.json$` mapper and the Storybook `staticDirs` entry.

Consumers on TypeScript `moduleResolution: "node"` (the BO) find the subpath types through `typesVersions`. CRA's Jest 27 resolves neither `exports` subpaths nor ESM in `node_modules`, so a CRA host needs both:

```json
"jest": {
  "moduleNameMapper": {
    "^@les-sherpas/cats/(dom|react)$": "<rootDir>/node_modules/@les-sherpas/cats/dist/$1.js"
  },
  "transformIgnorePatterns": ["node_modules/(?!(@les-sherpas/cats|zod)/)"]
}
```

## Demo

`npm run demo` serves the React binding on <http://localhost:5173/> with the BO's props. Move the pointer fast along the bottom, leave it still near a cat, or scroll.

## Regenerating the atlas

`scripts/cat-sprites.py` is a `uv` script. It needs `uv`, a recent `ffmpeg` (`-fps_mode`) and `OPENROUTER_API_KEY`, and writes to `.work/` (gitignored). Paid steps cost roughly:

| Command                                              | Does                                    | Rough cost  |
| ---------------------------------------------------- | --------------------------------------- | ----------- |
| `uv run --script scripts/cat-sprites.py stand --n 3` | candidate standing stills               | ~$0.07 each |
| `… stand --use N`                                    | keeps candidate N                       | free        |
| `… clips --budget 15`                                | generates the action clips              | ~$4–5       |
| `… build`                                            | cuts frames, builds the atlas and masks | free        |
| `… review`                                           | model review of the built atlas         | ~$1.3–1.5   |

Ship with `cp .work/atlas.json .work/atlas-{dark,body,light}.svg assets/`.

An atlas coat only supplies hand-painted tones for its body colour: one entry in `COATS` (generator) or `coats` (`assets/atlas.json`).

## Scripts

| Script                | Does                                                  |
| --------------------- | ----------------------------------------------------- |
| `npm test`            | Vitest on jsdom                                       |
| `npm run check-types` | `tsc --noEmit`, strictest settings                    |
| `npm run lint`        | Biome lint + format check; type assertions are errors |
| `npm run format`      | Biome fixes                                           |
| `npm run build`       | emits `dist/` (also on `prepack`)                     |

No type assertions anywhere: Biome's `noUnsafeTypeAssertion` (only `as const` passes), `noNonNullAssertion`, `noExplicitAny` and `noTsIgnore` are errors. Narrow, parse with Zod or use `satisfies` instead.
