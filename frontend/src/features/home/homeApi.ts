/** The light page's two doors (routes/home.py): every light with what it
 * is showing and what it can do, and a change to one light or all. */
import { api } from '../../api/client';

export interface LightCapabilities {
  colour: boolean;
  kelvin_min: number;
  kelvin_max: number;
  product: number | null;
}

export interface LightState {
  power: boolean;
  hue: number;
  saturation: number;
  brightness: number;
  kelvin: number;
}

export interface Light {
  id: string;
  kind: string;
  label: string;
  capabilities: LightCapabilities;
  state: LightState | null;
  reachable: boolean;
  error?: string;
}

/** Any part of a light's state; what isn't named stays as it is. */
export type LightChange = Partial<LightState> & { duration_ms?: number };

export function getLights(signal?: AbortSignal): Promise<{ lights: Light[] }> {
  return api.get('/api/home/lights', signal);
}

export function changeLight(target: string, change: LightChange): Promise<{ lights: Light[] }> {
  return api.post(`/api/home/lights/${encodeURIComponent(target)}`, change);
}
