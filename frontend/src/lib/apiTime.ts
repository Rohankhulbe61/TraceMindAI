// SQLite returns UTC instants without the offset. Preserve explicit offsets from other backends.
export function apiTime(value: string) {
  return new Date(/(Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : value + 'Z');
}
