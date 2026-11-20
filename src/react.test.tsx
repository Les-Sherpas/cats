import { render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import atlas from '../assets/atlas.json';
import CatStrip from './react.js';

const svg =
  '<svg xmlns="http://www.w3.org/2000/svg" width="1620" height="540"></svg>';

const okFetch = (url: string) =>
  Promise.resolve(
    new Response(url.endsWith('.json') ? JSON.stringify(atlas) : svg)
  );

const quietMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addEventListener: () => {},
  removeEventListener: () => {},
  addListener: () => {},
  removeListener: () => {},
  dispatchEvent: () => false,
});

beforeEach(() => {
  Reflect.set(globalThis, 'fetch', vi.fn(okFetch));
  Reflect.set(
    window,
    'requestAnimationFrame',
    vi.fn(() => 1)
  );
  Reflect.set(window, 'cancelAnimationFrame', () => {});
  Reflect.set(window, 'matchMedia', quietMedia);
});

describe('Le composant React du bandeau', () => {
  it('monte le bandeau à son z-index et le retire au démontage', async () => {
    const { unmount } = render(<CatStrip assets="/react" zIndex={40} />);
    const strip = () => document.querySelector('[data-cats-strip]');
    await waitFor(() => expect(strip()?.children).toHaveLength(4));
    expect(strip()).toHaveStyle({ zIndex: '40' });
    unmount();
    expect(strip()).toBeNull();
  });

  it('suit la troupe sur place, sans remonter le bandeau', async () => {
    const strip = () => document.querySelector('[data-cats-strip]');
    const cats = [
      { name: 'Tom', color: '#3366cc' },
      { name: 'Zoé', color: '#cc3366' },
      { name: 'Ana', color: '#33cc66' },
    ];
    const { rerender } = render(<CatStrip assets="/roster" cats={cats} />);
    await waitFor(() => expect(strip()?.children).toHaveLength(3));
    const el = strip();
    const first = el?.children[0];

    rerender(<CatStrip assets="/roster" cats={cats.map((c) => ({ ...c }))} />);
    expect(strip()).toBe(el);
    expect(strip()?.children[0]).toBe(first);

    rerender(
      <CatStrip
        assets="/roster"
        cats={[{ name: 'Max', color: '#3366cc' }, ...cats.slice(1)]}
      />
    );
    expect(strip()).toBe(el);
    expect(strip()?.children[0]).toBe(first);
    expect(strip()).toHaveTextContent('Max');

    rerender(<CatStrip assets="/roster" cats={cats.slice(0, 2)} />);
    expect(strip()).toBe(el);
    expect(strip()?.children).toHaveLength(2);
  });
});
