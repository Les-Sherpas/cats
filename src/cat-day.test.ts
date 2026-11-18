import { describe, expect, it } from 'vitest';

import { CAT_DAY_MS, catDayPhase } from './cat-day.js';

describe('La journée des chats', () => {
  it('dure deux heures et revient à zéro', () => {
    expect(catDayPhase(0, 0).t).toBe(0);
    expect(catDayPhase(CAT_DAY_MS, 0).t).toBe(0);
    expect(catDayPhase(CAT_DAY_MS / 2, 0).t).toBeCloseTo(0.5);
  });

  it("a deux pics d'activité, à l'aube et au crépuscule", () => {
    const at = (t: number) => catDayPhase(t * CAT_DAY_MS, 0).activity;
    expect(at(0.25)).toBeCloseTo(1, 1);
    expect(at(0.75)).toBeCloseTo(1, 1);
    expect(at(0)).toBeLessThan(0.2);
    expect(at(0.5)).toBeLessThan(0.2);
  });

  it('reste dans [0, 1] et somnolence = 1 − activité', () => {
    for (let t = 0; t < 1; t += 0.01) {
      const p = catDayPhase(t * CAT_DAY_MS, 0);
      expect(p.activity).toBeGreaterThanOrEqual(0);
      expect(p.activity).toBeLessThanOrEqual(1);
      expect(p.sleepiness).toBeCloseTo(1 - p.activity);
    }
  });
});
