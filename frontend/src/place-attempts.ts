import { warn } from './warn';
export type PlaceResult =
  'applied' | 'network' | 'invalid-response' | 'render-error' | 'timed-out' | 'cancelled' | `http-${number}`;

interface PlaceAttempt {
  id: string;
  at: number;
  ms: number;
  result: PlaceResult | 'pending';
}

const KEY = 'yw.placeAttempts';
const LIMIT = 5;
const DAY = 24 * 60 * 60 * 1000;
let recent: PlaceAttempt[] = [];
try {
  const stored = JSON.parse(localStorage.getItem(KEY) || '[]');
  if (Array.isArray(stored)) recent = stored.slice(0, LIMIT);
} catch (error) {
  warn('read attempts', error); /* local diagnostics still work in memory */
}

export function placeAttempts() {
  return recent.filter(entry => Date.now() - entry.at < DAY);
}

function retain(attempt: PlaceAttempt) {
  recent = [attempt, ...placeAttempts().filter(entry => entry.id !== attempt.id)].slice(0, LIMIT);
  try {
    localStorage.setItem(KEY, JSON.stringify(recent));
  } catch (error) {
    warn('save attempts', error); /* in memory only */
  }
}

export function beginPlaceAttempt() {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(6)), byte => byte.toString(16).padStart(2, '0')).join('');
  const attempt: PlaceAttempt = { id, at: Date.now(), ms: 0, result: 'pending' };
  const started = performance.now();
  retain(attempt);
  return {
    id,
    finish(result: PlaceResult) {
      retain({ ...attempt, result, ms: Math.round(performance.now() - started) });
    },
  };
}
