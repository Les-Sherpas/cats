import { atlasSchema } from './atlas.js';
import {
  type Atlas,
  type Cat,
  createEngine,
  type Engine,
  PROFILES,
  type Tone,
  type World,
} from './cat-brain.js';

/** Un pixel de sprite fait SCALE px CSS : entier, pour que chaque pixel reste un bloc net. */
const SCALE = 2;
/** Sprite (34 × 2) + marge au sol 4 + une ligne de 16 px pour le nom au-dessus. */
const STRIP_HEIGHT = 88;
/** Le pointeur compte comme « près des chats » jusqu'à cette hauteur au-dessus du bandeau. */
const ZONE_MARGIN = 30;
/** Pixels de sprite par seconde : un pointeur plus rapide fait sursauter un chat voisin. */
const FLICK = 700;
const REDUCED = '(prefers-reduced-motion: reduce)';
const TONES: Tone[] = ['dark', 'body', 'light'];
/** Espace entre le bas du nom et le haut de la tête, px CSS. */
const TAG_GAP = 2;

export type LoadedAtlas = { atlas: Atlas; masks: Record<Tone, string> };

const cache = new Map<string, Promise<LoadedAtlas>>();

/**
 * L'atlas et ses trois masques, chargés une fois par page et par URL : un
 * remontage ne refait pas les requêtes. `assets` is a base URL without trailing
 * slash; fetches `${assets}/atlas.json` and `${assets}/atlas-${tone}.svg`.
 */
export function loadAtlas(assets: string): Promise<LoadedAtlas> {
  const cached = cache.get(assets);
  if (cached) return cached;
  const base = assets;
  const okText = (r: Response) => {
    if (!r.ok) throw new Error(`${r.url}: ${r.status}`);
    return r.text();
  };
  const mask = (t: Tone) =>
    fetch(`${base}/atlas-${t}.svg`)
      .then(okText)
      .then(
        (text) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`
      );
  const pending = Promise.all([
    fetch(`${base}/atlas.json`)
      .then(okText)
      // The atlas comes over the network: checked, not trusted.
      .then((text) => atlasSchema.parse(JSON.parse(text))),
    mask('dark'),
    mask('body'),
    mask('light'),
  ]).then(([atlas, dark, body, light]) => ({
    atlas,
    masks: { dark, body, light },
  }));
  pending.catch(() => {
    cache.delete(assets);
  });
  cache.set(assets, pending);
  return pending;
}

type Sprite = {
  cat: Cat;
  el: HTMLDivElement;
  layers: HTMLDivElement[];
  tag: HTMLSpanElement;
  /** Ce qui a été écrit en dernier : le DOM n'est touché que si l'un change. */
  last: { frame: number; action: string; dir: number; px: number };
};

function draw(s: Sprite, atlas: Atlas) {
  const { cat, el, tag, layers, last } = s;
  const action = atlas.actions[cat.action];
  // The engine only plays atlas actions; a miss stops the loop, not the page.
  if (!action) throw new Error(`${cat.name}: no action ${cat.action}`);
  const px = Math.round(cat.x * SCALE);
  const frameChanged = cat.frame !== last.frame || cat.action !== last.action;
  if (frameChanged) {
    const x = -(cat.frame * atlas.pitch_x + atlas.gutter) * SCALE;
    const y = -(action.row * atlas.pitch_y + atlas.gutter) * SCALE;
    const pos = `${x}px ${y}px`;
    layers.forEach((l) => {
      l.style.setProperty('mask-position', pos);
      l.style.setProperty('-webkit-mask-position', pos);
    });
    last.frame = cat.frame;
    last.action = cat.action;
  }
  if (px !== last.px || cat.dir !== last.dir) {
    // Arrondi à l'écriture seulement : un translate fractionnaire lisse le pixel art.
    el.style.transform = `translateX(${px}px) scaleX(${cat.dir})`;
    last.px = px;
  }
  if (frameChanged || cat.dir !== last.dir) {
    // Le nom suit la tête de l'image affichée (mesurée par le générateur), et
    // hérite du miroir du chat : le re-mirrorer le garde à l'endroit.
    const [hx, hy] = action.head?.[cat.frame] ?? [atlas.cols / 2, 0];
    tag.style.left = `${hx * SCALE}px`;
    tag.style.top = `${hy * SCALE - TAG_GAP}px`;
    tag.style.transform = `translate(-50%, -100%) scaleX(${cat.dir})`;
    last.dir = cat.dir;
  }
}

function mount(cat: Cat, loaded: LoadedAtlas, parent: HTMLElement): Sprite {
  const { atlas, masks } = loaded;
  const coat = atlas.coats[cat.coat];
  if (!coat) throw new Error(`${cat.name}: no coat ${cat.coat} in the atlas`);
  const el = document.createElement('div');
  el.style.position = 'absolute';
  el.style.bottom = '2px';
  el.style.left = '0';
  el.style.willChange = 'transform';
  el.style.width = `${atlas.cols * SCALE}px`;
  el.style.height = `${atlas.rows * SCALE}px`;
  el.style.transformOrigin = '50% 100%';
  const size = `${atlas.width * SCALE}px ${atlas.height * SCALE}px`;
  const layers = TONES.map((t) => {
    const l = document.createElement('div');
    l.style.position = 'absolute';
    l.style.inset = '0';
    l.style.setProperty('image-rendering', 'pixelated');
    const url = `url("${masks[t]}")`;
    l.style.setProperty('mask-image', url);
    l.style.setProperty('-webkit-mask-image', url);
    l.style.setProperty('mask-size', size);
    l.style.setProperty('-webkit-mask-size', size);
    l.style.setProperty('mask-repeat', 'no-repeat');
    l.style.setProperty('-webkit-mask-repeat', 'no-repeat');
    // Les robes sont des données du sprite, pas de la charte : seules couleurs hors jetons du composant.
    l.style.backgroundColor = coat[t];
    el.appendChild(l);
    return l;
  });
  const tag = document.createElement('span');
  tag.style.position = 'absolute';
  tag.style.userSelect = 'none';
  tag.style.whiteSpace = 'nowrap';
  tag.style.fontSize = '11px';
  tag.style.lineHeight = '1';
  // #707070 : le `--muted-foreground` clair du back office ; l'hôte le surcharge.
  tag.style.color = 'var(--cats-tag-color, #707070)';
  tag.textContent = cat.name;
  el.appendChild(tag);
  parent.appendChild(el);
  const sprite: Sprite = {
    cat,
    el,
    layers,
    tag,
    last: { frame: -1, action: '', dir: 1, px: Number.NaN },
  };
  draw(sprite, atlas);
  return sprite;
}

function makeCats(
  engine: Engine,
  atlas: Atlas,
  width: number,
  still: boolean
): Cat[] {
  const profiles = Object.entries(PROFILES);
  return profiles.map(([coat, p], i) =>
    engine.createCat({
      coat,
      name: p.name,
      knobs: p.knobs,
      x: (i + 0.5) * (width / profiles.length) - atlas.cols / 2,
      dir: 1,
      seed: i * 13 + 3,
      brain: !still,
      ...(still ? { action: 'stand-idle' } : {}),
    })
  );
}

/** Lance les chats dans `strip` ; renvoie de quoi tout arrêter et tout retirer. */
function run(strip: HTMLElement, loaded: LoadedAtlas): () => void {
  const { atlas } = loaded;
  const engine = createEngine(atlas);
  const world: World = {
    width: strip.clientWidth / SCALE,
    cursor: null,
    cats: [],
    events: [],
  };
  let sprites: Sprite[] = [];
  let raf = 0;
  let stripTop = strip.getBoundingClientRect().top;
  let lastMove = performance.now();
  let lastPt: { x: number; t: number } | null = null;
  let scrolled = 0;
  let prevFrame: number | null = null;
  const media = window.matchMedia(REDUCED);

  const populate = (still: boolean) => {
    for (const s of sprites) s.el.remove();
    world.cats = makeCats(engine, atlas, world.width, still);
    sprites = world.cats.map((c) => mount(c, loaded, strip));
  };

  const frame = (now: number) => {
    raf = 0;
    try {
      const dt = prevFrame == null ? 16.7 : now - prevFrame;
      prevFrame = now;
      if (!document.hidden) {
        if (world.cursor) world.cursor.still = (now - lastMove) / 1000;
        if (scrolled > 0) {
          const strength = Math.min(1, scrolled / 300);
          if (scrolled >= 60) world.events.push({ type: 'scroll', strength });
          scrolled *= 0.5 ** (dt / 150);
          if (scrolled < 1) scrolled = 0;
        }
        for (const c of world.cats) engine.advance(c, world, now);
        engine.separate(world.cats, world);
        for (const s of sprites) draw(s, atlas);
        world.events.length = 0;
      }
      raf = window.requestAnimationFrame(frame);
    } catch (error) {
      // Une faute d'atlas (pose sans issue) arrête la boucle, pas la page.
      console.error('cats: stopped', error);
    }
  };

  const start = () => {
    populate(media.matches);
    if (media.matches) return;
    prevFrame = null;
    raf = window.requestAnimationFrame(frame);
  };
  const stop = () => {
    if (raf) window.cancelAnimationFrame(raf);
    raf = 0;
  };
  const onMedia = () => {
    stop();
    start();
  };

  const onPointerMove = (e: PointerEvent) => {
    const now = performance.now();
    const x = e.clientX / SCALE;
    // Pixels de sprite par seconde, l'unité du seuil FLICK. Des échantillons
    // à moins de 8 ms sont du bruit de regroupement, pas du mouvement.
    const dtMs = lastPt ? e.timeStamp - lastPt.t : 0;
    let speed = 0;
    if (lastPt && dtMs >= 8)
      speed = ((Math.abs(e.clientX - lastPt.x) / dtMs) * 1000) / SCALE;
    if (!lastPt || dtMs >= 8) lastPt = { x: e.clientX, t: e.timeStamp };
    lastMove = now;
    const inZone = e.clientY > stripTop - ZONE_MARGIN;
    world.cursor = { x, inZone, still: 0 };
    // En mouvement réduit la boucle ne tourne pas : rien ne viderait la file.
    if (inZone && speed > FLICK && !media.matches)
      world.events.push({ type: 'flick', x });
  };
  const onPointerLeave = () => {
    world.cursor = null;
    lastPt = null;
  };
  // Le défilement arrive en petits deltas ; les chats réagissent au geste,
  // pas à chaque delta : la distance s'accumule, décroît, et s'émet par image.
  let lastScroll = new WeakMap<EventTarget, number>();
  const onScroll = (e: Event) => {
    const { target } = e;
    const top = target instanceof Element ? target.scrollTop : window.scrollY;
    if (!target) return;
    const prev = lastScroll.get(target);
    if (prev !== undefined) scrolled += Math.abs(top - prev);
    lastScroll.set(target, top);
  };
  const observer = new ResizeObserver(() => {
    world.width = strip.clientWidth / SCALE;
    for (const c of world.cats) engine.resized(c, world);
  });
  // Le bandeau est fixé en bas à hauteur constante : son propre cadre ne
  // bouge pas quand la fenêtre change de hauteur, seul `window` le voit.
  const onResize = () => {
    stripTop = strip.getBoundingClientRect().top;
  };

  document.addEventListener('pointermove', onPointerMove);
  document.documentElement.addEventListener('pointerleave', onPointerLeave);
  window.addEventListener('scroll', onScroll, {
    capture: true,
    passive: true,
  });
  observer.observe(strip);
  window.addEventListener('resize', onResize);
  media.addEventListener('change', onMedia);
  start();

  return () => {
    stop();
    media.removeEventListener('change', onMedia);
    window.removeEventListener('resize', onResize);
    observer.disconnect();
    window.removeEventListener('scroll', onScroll, { capture: true });
    document.documentElement.removeEventListener(
      'pointerleave',
      onPointerLeave
    );
    document.removeEventListener('pointermove', onPointerMove);
    for (const s of sprites) s.el.remove();
    lastScroll = new WeakMap();
  };
}

export type CatStripOptions = {
  /** Base URL of the shipped `assets/` directory, without trailing slash. */
  assets: string;
  /** Where to append the strip; `document.body` by default. */
  parent?: HTMLElement;
  /** Unset by default: the host decides what the strip sits above. */
  zIndex?: number;
};
export type CatStripHandle = { destroy(): void };

/**
 * Quatre chats autonomes au bas de l'écran, sur toute la largeur, qui ne
 * reçoivent aucun clic. Le cerveau travaille en pixels de sprite ; la page
 * dessine à SCALE. Une seule `requestAnimationFrame`, des écritures DOM
 * seulement quand une image ou une position a changé, rien du tout quand
 * l'onglet est caché.
 */
export function mountCatStrip({
  assets,
  parent,
  zIndex,
}: CatStripOptions): CatStripHandle {
  const strip = document.createElement('div');
  strip.setAttribute('aria-hidden', 'true');
  strip.setAttribute('data-cats-strip', '');
  strip.style.pointerEvents = 'none';
  strip.style.position = 'fixed';
  strip.style.left = '0';
  strip.style.right = '0';
  strip.style.bottom = '0';
  strip.style.overflow = 'hidden';
  strip.style.height = `${STRIP_HEIGHT}px`;
  strip.style.setProperty('contain', 'strict');
  if (zIndex !== undefined) strip.style.zIndex = String(zIndex);
  (parent ?? document.body).appendChild(strip);

  let alive = true;
  let teardown: (() => void) | null = null;
  loadAtlas(assets).then(
    (l) => {
      if (alive) teardown = run(strip, l);
    },
    (error: unknown) => {
      // Le bandeau disparaît sans bruit pour l'utilisateur ; la cause reste lisible.
      console.error('cats: atlas unavailable', error);
      strip.remove();
    }
  );

  return {
    destroy() {
      alive = false;
      teardown?.();
      teardown = null;
      strip.remove();
    },
  };
}
