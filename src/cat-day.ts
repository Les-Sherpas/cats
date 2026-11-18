/**
 * La journée d'un chat du bandeau dure deux heures : il dort l'essentiel du
 * temps et s'anime deux fois, à « l'aube » et au « crépuscule », comme un vrai
 * chat (Smit et al. 2024, Sensors 24:2623 : actif ~3 % du temps, deux pics
 * d'activité par jour).
 */
export const CAT_DAY_MS = 2 * 60 * 60 * 1000;

export type CatDayPhase = { activity: number; sleepiness: number; t: number };

function localMidnight(now: number): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

const bump = (t: number, centre: number) =>
  Math.exp(-(((t - centre) / 0.08) ** 2));

export function catDayPhase(
  now: number,
  origin = localMidnight(now)
): CatDayPhase {
  const t =
    ((((now - origin) % CAT_DAY_MS) + CAT_DAY_MS) % CAT_DAY_MS) / CAT_DAY_MS;
  const activity = Math.min(1, 0.15 + 0.85 * (bump(t, 0.25) + bump(t, 0.75)));
  return { t, activity, sleepiness: 1 - activity };
}
