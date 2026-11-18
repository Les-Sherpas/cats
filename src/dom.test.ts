import { waitFor } from '@testing-library/dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import atlas from '../assets/atlas.json';
import { loadAtlas, mountCatStrip } from './dom.js';

const svg =
  '<svg xmlns="http://www.w3.org/2000/svg" width="1620" height="540"></svg>';

const okFetch = (url: string) =>
  Promise.resolve(
    new Response(url.endsWith('.json') ? JSON.stringify(atlas) : svg)
  );
const fetchMock = vi.fn(okFetch);

const rafMock = vi.fn((): number => 1);

const quietMedia = (matches: boolean) => (query: string) => ({
  matches: matches && query.includes('reduced-motion'),
  media: query,
  onchange: null,
  addEventListener: () => {},
  removeEventListener: () => {},
  addListener: () => {},
  removeListener: () => {},
  dispatchEvent: () => false,
});

const stripEl = () => document.querySelector('[data-cats-strip]');

const fourCats = () =>
  waitFor(() => expect(stripEl()?.children).toHaveLength(4));

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(okFetch);
  rafMock.mockReset();
  rafMock.mockImplementation(() => 1);
  Reflect.set(globalThis, 'fetch', fetchMock);
  Reflect.set(window, 'requestAnimationFrame', rafMock);
  Reflect.set(window, 'cancelAnimationFrame', () => {});
  Reflect.set(window, 'matchMedia', quietMedia(false));
});

afterEach(() => {
  for (const el of document.querySelectorAll('[data-cats-strip]')) el.remove();
});

describe('Le bandeau des chats', () => {
  it('ne rend rien quand l’atlas est injoignable', async () => {
    fetchMock.mockImplementation(() => Promise.reject(new Error('offline')));
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    mountCatStrip({ assets: '/offline' });
    await waitFor(() => expect(error).toHaveBeenCalled());
    expect(stripEl()).toBeNull();
    error.mockRestore();
  });

  it('monte quatre chats nommés, hors du flux et invisibles aux lecteurs d’écran', async () => {
    mountCatStrip({ assets: '/cats' });
    const strip = stripEl();
    expect(strip).toHaveAttribute('aria-hidden', 'true');
    await fourCats();
    expect(strip).toHaveTextContent('Biscuit');
    expect(strip).toHaveTextContent('Butter');
    expect(fetchMock).toHaveBeenCalledWith('/cats/atlas.json');
    expect(rafMock).toHaveBeenCalled();
  });

  it('ne charge l’atlas qu’une fois sur deux montages', async () => {
    const first = mountCatStrip({ assets: '/twice' });
    await fourCats();
    first.destroy();
    fetchMock.mockClear();
    mountCatStrip({ assets: '/twice' });
    await fourCats();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('en mouvement réduit, pose les chats debout sans lancer la boucle', async () => {
    Reflect.set(window, 'matchMedia', quietMedia(true));
    mountCatStrip({ assets: '/reduced' });
    await fourCats();
    expect(rafMock).not.toHaveBeenCalled();
  });

  it('destroy avant le chargement ne laisse rien', async () => {
    mountCatStrip({ assets: '/early' }).destroy();
    // Same cached promise as the mount's: its handler, registered first, has run.
    await loadAtlas('/early');
    expect(stripEl()).toBeNull();
    expect(rafMock).not.toHaveBeenCalled();
  });
});
