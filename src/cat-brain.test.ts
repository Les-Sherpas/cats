import { describe, expect, it } from 'vitest';

import atlasJson from '../assets/atlas.json';
import {
  type Atlas,
  type Cat,
  createEngine,
  type Engine,
  PROFILES,
  type World,
} from './cat-brain.js';
import { CAT_DAY_MS } from './cat-day.js';

// A JSON import widens tuples to arrays and literals to strings: rebuild the
// two fields `Atlas` types more narrowly, so the engine gets the shipped data.
const atlas: Atlas = {
  ...atlasJson,
  tones: ['dark', 'body', 'light'],
  actions: Object.fromEntries(
    Object.entries(atlasJson.actions).map(([name, a]) => [
      name,
      { ...a, head: a.head.map(([x, y]): [number, number] => [x, y]) },
    ])
  ),
};

const CELL = atlas.cols;

type Strip = { engine: Engine; cats: Cat[]; world: World };

function strip(width: number, seedBase = 3): Strip {
  const engine = createEngine(atlas);
  const profiles = Object.entries(PROFILES);
  const cats = profiles.map(([coat, p], i) =>
    engine.createCat({
      coat,
      name: p.name,
      knobs: p.knobs,
      x: (i + 0.5) * (width / profiles.length) - CELL / 2,
      seed: i * 13 + seedBase,
    })
  );
  const world: World = { width, cursor: null, cats, events: [] };
  return { engine, cats, world };
}

/** Avance `seconds` de simulation par pas de 50 ms, comme la page à 20 Hz. */
function run(s: Strip, seconds: number, from = 0, each: () => void = () => {}) {
  let t = from;
  for (let i = 0; i < seconds * 20; i += 1) {
    t += 50;
    const now = t;
    s.cats.forEach((c) => s.engine.advance(c, s.world, now));
    s.engine.separate(s.cats, s.world);
    each();
  }
  return t;
}

const movingShare = (seen: Record<string, number>) => {
  const total = Object.values(seen).reduce((a, b) => a + b, 0);
  const sum = (re: RegExp) =>
    Object.entries(seen)
      .filter(([k]) => re.test(k))
      .reduce((a, [, v]) => a + v, 0);
  return { moving: sum(/^(walk|run)/) / total, lying: sum(/^lie/) / total };
};

describe('Le cerveau des chats', () => {
  it('est déterministe pour une graine donnée', () => {
    const trace = (seed: number) => {
      const s = strip(467, seed);
      let log = '';
      run(s, 120, 0, () => {
        log += s.cats[0].action[0];
      });
      return log;
    };
    expect(trace(9)).toBe(trace(9));
    expect(trace(9)).not.toBe(trace(10));
  });

  it('ne laisse jamais une position ou une peur non finie', () => {
    const s = strip(467);
    s.world.events.push({ type: 'scroll', strength: Number.NaN });
    run(s, 60, 0, () => {
      s.cats.forEach((c) => {
        expect(Number.isFinite(c.x)).toBe(true);
        expect(Number.isFinite(c.fear)).toBe(true);
      });
      s.world.events.length = 0;
    });
  });

  it('ne forme pas de grappe : les quatre chats restent étalés', () => {
    const s = strip(467);
    const spans: number[] = [];
    let i = 0;
    run(s, 20 * 60, 0, () => {
      if (i % 100 === 0) {
        const xs = s.cats.map((c) => c.x).sort((a, b) => a - b);
        spans.push(xs[3] - xs[0]);
      }
      i += 1;
    });
    const clumped = spans.filter((v) => v < 80).length;
    expect(clumped / spans.length).toBeLessThan(0.1);
  });

  it('vit au ralenti : moins de 15 % du temps en mouvement sur une journée', () => {
    const s = strip(467);
    const seen: Record<string, number> = {};
    // Une journée complète de chat : deux heures.
    run(s, 2 * 60 * 60, 0, () => {
      s.cats.forEach((c) => {
        seen[c.action] = (seen[c.action] ?? 0) + 1;
      });
    });
    const { moving, lying } = movingShare(seen);
    expect(moving).toBeLessThan(0.15);
    expect(moving).toBeGreaterThan(0.03);
    expect(lying).toBeGreaterThan(0.25);
  });

  it('bouge davantage à l’aube de sa journée que la nuit', () => {
    const share = (from: number) => {
      const s = strip(467);
      const seen: Record<string, number> = {};
      run(s, 15 * 60, from, () => {
        s.cats.forEach((c) => {
          seen[c.action] = (seen[c.action] ?? 0) + 1;
        });
      });
      return movingShare(seen).moving;
    };
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    const dawn = midnight.getTime() + 0.25 * CAT_DAY_MS - 7.5 * 60 * 1000;
    const night = midnight.getTime() + 0.5 * CAT_DAY_MS - 7.5 * 60 * 1000;
    expect(share(dawn)).toBeGreaterThan(share(night) * 1.5);
  });

  it('acculé, fait face à la menace au lieu de la traverser', () => {
    const s = strip(467);
    const grey = s.cats[1]; // Pepper, le craintif
    grey.x = 0;
    run(s, 3);
    s.world.events.push({ type: 'flick', x: 60 });
    let maxX = 0;
    run(s, 6, 3000, () => {
      maxX = Math.max(maxX, grey.x);
      s.world.events.length = 0;
    });
    expect(maxX).toBeLessThan(60 - CELL / 2);
  });

  it('ne craint que le pointeur rapide tout près, jamais un pointeur posé', () => {
    const s = strip(467);
    run(s, 3);
    const cx = s.cats[0].x + CELL / 2;
    // Un pointeur immobile juste sur le chat, puis un coup de pointeur au loin.
    s.world.cursor = { x: cx, inZone: true, still: 2 };
    s.world.events.push({ type: 'flick', x: cx + 300 });
    run(s, 1, 3000);
    expect(s.cats[0].fear).toBe(0);
    s.world.events.push({ type: 'flick', x: cx });
    run(s, 0.05, 4000);
    expect(s.cats[0].fear).toBeGreaterThan(0);
  });

  it('reprend sans téléporter après un onglet caché', () => {
    const s = strip(467);
    const t = run(s, 5);
    const x0 = s.cats.map((c) => c.x);
    s.cats.forEach((c) => s.engine.advance(c, s.world, t + 10000));
    s.cats.forEach((c, i) => expect(Math.abs(c.x - x0[i])).toBeLessThan(CELL));
  });
});
