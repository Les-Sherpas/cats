import { useEffect, useRef } from 'react';

import { mountCatStrip } from './dom.js';

export type CatStripProps = { assets: string; zIndex?: number };

/**
 * The strip mounted where this component sits: the `display: contents` host
 * keeps it in the same stacking context, so `zIndex` competes with siblings.
 */
export default function CatStrip({ assets, zIndex }: CatStripProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const parent = ref.current;
    if (!parent) return undefined;
    const strip = mountCatStrip({
      assets,
      parent,
      ...(zIndex === undefined ? {} : { zIndex }),
    });
    return () => strip.destroy();
  }, [assets, zIndex]);
  return <div ref={ref} style={{ display: 'contents' }} />;
}
