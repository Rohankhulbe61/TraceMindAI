export function isValidCoordinate(latitude: unknown, longitude: unknown): boolean {
  return (
    typeof latitude === 'number' &&
    typeof longitude === 'number' &&
    Number.isFinite(latitude) &&
    Number.isFinite(longitude) &&
    latitude >= -90 &&
    latitude <= 90 &&
    longitude >= -180 &&
    longitude <= 180
  );
}

export function wrapLongitude(longitude: number): number {
  return ((longitude + 180) % 360 + 360) % 360 - 180;
}

export function formatLocation(city?: string | null, country?: string | null): string {
  return [city, country].filter(Boolean).join(', ') || 'Location unavailable';
}

export function formatCoordinates(latitude: number, longitude: number): string {
  const lat = Math.abs(latitude) < 0.00005 ? 0 : latitude;
  const lon = Math.abs(longitude) < 0.00005 ? 0 : longitude;
  return `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
}
