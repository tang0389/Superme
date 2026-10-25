import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// Standard browser APIs used by responsive UI and Radix are absent in jsdom.
// These shims do not replace App components or application behavior.
Object.defineProperty(window, 'matchMedia', {
  configurable: true,
  value: vi.fn((query: string): MediaQueryList => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: () => true,
  })),
})

if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
}

if (!window.PointerEvent) {
  window.PointerEvent = MouseEvent as typeof PointerEvent
}

for (const [name, implementation] of Object.entries({
  scrollIntoView: (): void => {},
  hasPointerCapture: (): boolean => false,
  setPointerCapture: (): void => {},
  releasePointerCapture: (): void => {},
})) {
  if (!(name in HTMLElement.prototype)) {
    Object.defineProperty(HTMLElement.prototype, name, {
      configurable: true,
      value: implementation,
    })
  }
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
