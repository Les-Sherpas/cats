import { z } from 'zod';

import type { Atlas } from './cat-brain.js';

const tone = z.string().regex(/^#[0-9a-f]{6}$/i);

/** `atlas.json` as the generator writes it; fields the engine never reads are stripped. */
export const atlasSchema = z.object({
  cols: z.number().int().positive(),
  rows: z.number().int().positive(),
  pitch_x: z.number().int().positive(),
  pitch_y: z.number().int().positive(),
  gutter: z.number().int().nonnegative(),
  width: z.number().int().positive(),
  height: z.number().int().positive(),
  tones: z.array(z.enum(['dark', 'body', 'light'])),
  coats: z.record(
    z.string(),
    z.object({ dark: tone, body: tone, light: tone })
  ),
  actions: z.record(
    z.string(),
    z.object({
      row: z.number().int().nonnegative(),
      frames: z.number().int().positive(),
      fps: z.number().positive(),
      loop: z.boolean(),
      from: z.string(),
      to: z.string(),
      steps: z.array(z.number()).exactOptional(),
      rate: z.number().positive().exactOptional(),
      head: z.array(z.tuple([z.number(), z.number()])).exactOptional(),
    })
  ),
}) satisfies z.ZodType<Atlas>;
