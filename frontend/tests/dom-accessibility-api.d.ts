// dom-accessibility-api 0.5.16 includes declarations but its ESM export map does
// not expose them to TypeScript's Bundler resolver. Keep the used signature local.
declare module 'dom-accessibility-api' {
  export function computeAccessibleName(element: Element): string
}
