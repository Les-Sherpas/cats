import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

// Without Vitest `globals`, Testing Library does not register its own cleanup.
afterEach(cleanup);

// jsdom has no `ResizeObserver`. The observation is a no-op here: jsdom never
// lays anything out, so nothing would resize.
class NoopResizeObserver implements ResizeObserver {
  observe(): void {}

  unobserve(): void {}

  disconnect(): void {}
}

if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = NoopResizeObserver;
}
