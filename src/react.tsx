import { useEffect, useRef } from 'react';

import { type CatStripHandle, mountCatStrip } from './dom.js';
import { type CatSpec, DEFAULT_CATS } from './roster.js';

export type CatStripProps = {
  assets: string;
  zIndex?: number;
  /** Roster, left to right; `DEFAULT_CATS` when omitted. */
  cats?: readonly CatSpec[];
};

/**
 * The strip mounted where this component sits: the `display: contents` host
 * keeps it in the same stacking context, so `zIndex` competes with siblings.
 * A changed `cats` updates the strip in place; an equal-content new array
 * does nothing.
 */
export default function CatStrip({ assets, zIndex, cats }: CatStripProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const handle = useRef<CatStripHandle | null>(null);
  const key = cats === undefined ? '' : JSON.stringify(cats);
  const held = useRef({ key, cats });
  if (held.current.key !== key) held.current = { key, cats };
  const roster = held.current.cats;
  // Read by the mount effect without making the roster one of its deps.
  const latest = useRef(roster);
  latest.current = roster;

  useEffect(() => {
    const parent = ref.current;
    if (!parent) return undefined;
    const strip = mountCatStrip({
      assets,
      parent,
      ...(zIndex === undefined ? {} : { zIndex }),
      ...(latest.current === undefined ? {} : { cats: latest.current }),
    });
    handle.current = strip;
    return () => {
      strip.destroy();
      handle.current = null;
    };
  }, [assets, zIndex]);

  useEffect(() => {
    handle.current?.setCats(roster ?? DEFAULT_CATS);
  }, [roster]);

  return <div ref={ref} style={{ display: 'contents' }} />;
}
