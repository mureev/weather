// Never print the exception itself. Even its name can contain a request URL.
const known = new Set([
  'Error',
  'TypeError',
  'RangeError',
  'SyntaxError',
  'SecurityError',
  'QuotaExceededError',
  'AbortError',
  'TimeoutError',
  'NetworkError',
]);

export function warn(operation: string, error: unknown) {
  const name = error instanceof Error ? error.name : '';
  console.warn(operation, known.has(name) ? name : 'unknown');
}
