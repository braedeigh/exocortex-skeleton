/**
 * micCapture.ts — the phone's microphone, as the sound the hearing wants:
 * 16-bit samples, 16,000 a second, one channel (what tools/ear/voice/hear.py
 * and scripts/hearing_server.py take). Plus the cutter that finds where she
 * starts and stops talking when the ear is always on.
 *
 * Used by EarPage.tsx. Nothing here is sent anywhere; the page posts the
 * finished stretches to /api/ear/phone/hear.
 */

export const RATE = 16000;
const FRAME = 480; // 30 ms at 16 kHz, the room ear's frame (segmenter.py)

/** Turn the browser's rate (usually 48 kHz) into 16 kHz. Keeps its place
 * between buffers, so the joins don't click. Each output sample is the
 * average of the input samples it covers — a simple low-pass that keeps
 * speech clear. */
export class Resampler {
  private ratio: number;
  private carry: number[] = [];

  constructor(inputRate: number) {
    this.ratio = inputRate / RATE;
  }

  push(input: Float32Array): Float32Array {
    const samples = this.carry.length ? Float32Array.from([...this.carry, ...input]) : input;
    const count = Math.floor(samples.length / this.ratio);
    const out = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      const start = Math.floor(i * this.ratio);
      const end = Math.max(start + 1, Math.floor((i + 1) * this.ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += samples[j];
      out[i] = sum / (end - start);
    }
    this.carry = Array.from(samples.subarray(Math.floor(count * this.ratio)));
    return out;
  }
}

/** Join stretches of 16 kHz float samples into 16-bit bytes for the hearing. */
export function toPcm16(chunks: Float32Array[]): ArrayBuffer {
  const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const view = new DataView(new ArrayBuffer(length * 2));
  let offset = 0;
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++) {
      const sample = Math.max(-1, Math.min(1, chunk[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
  }
  return view.buffer;
}

export function rms(samples: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

/**
 * Cut talk into utterances by loudness — the room ear's Segmenter
 * (tools/ear/segmenter.py) for the phone. A few loud frames in a row open
 * one, 1.2 seconds of quiet closes it, 30 seconds cuts it regardless, and a
 * little sound from just before the start is kept so the first word isn't
 * clipped. "Loud" is measured from the room: three times its quiet level,
 * never below a floor.
 */
export class Cutter {
  threshold = 0.01;
  private floor = 0.01;
  private noise = 0.003;
  private pending = new Float32Array(0);
  private preroll: Float32Array[] = [];
  private open: Float32Array[] | null = null;
  private loudRun = 0;
  private quietRun = 0;
  private readonly startFrames = 3;
  private readonly endFrames = Math.round(1.2 / 0.03);
  private readonly maxFrames = Math.round(30 / 0.03);
  private readonly prerollFrames = Math.round(0.3 / 0.03);

  get listening(): boolean {
    return this.open !== null;
  }

  /** Feed 16 kHz samples; returns each utterance finished by them. */
  push(samples: Float32Array): Float32Array[][] {
    const joined = new Float32Array(this.pending.length + samples.length);
    joined.set(this.pending);
    joined.set(samples, this.pending.length);
    const done: Float32Array[][] = [];
    let at = 0;
    for (; at + FRAME <= joined.length; at += FRAME) {
      const finished = this.frame(joined.slice(at, at + FRAME));
      if (finished) done.push(finished);
    }
    this.pending = joined.slice(at);
    return done;
  }

  /** Let go of anything half-heard (the ear went deaf, or was stopped). */
  reset() {
    this.open = null;
    this.loudRun = 0;
    this.quietRun = 0;
    this.preroll = [];
  }

  private frame(frame: Float32Array): Float32Array[] | null {
    const level = rms(frame);
    const loud = level >= this.threshold;
    if (this.open === null) {
      // Between utterances: learn the room's quiet level, keep the preroll.
      if (!loud) this.noise = this.noise * 0.95 + level * 0.05;
      this.threshold = Math.max(this.floor, this.noise * 3);
      this.preroll.push(frame);
      if (this.preroll.length > this.prerollFrames) this.preroll.shift();
      this.loudRun = loud ? this.loudRun + 1 : 0;
      if (this.loudRun >= this.startFrames) {
        this.open = [...this.preroll];
        this.preroll = [];
        this.quietRun = 0;
      }
      return null;
    }
    this.open.push(frame);
    this.quietRun = loud ? 0 : this.quietRun + 1;
    if (this.quietRun >= this.endFrames || this.open.length >= this.maxFrames) {
      const finished = this.open;
      this.open = null;
      this.loudRun = 0;
      return finished;
    }
    return null;
  }
}

/**
 * The open microphone. `onSound` gets 16 kHz samples as they arrive.
 * Start it from a tap: iOS only lets sound start inside one, which is why
 * the audio context is made before the permission is asked for.
 */
export class Mic {
  onSound: (samples: Float32Array) => void = () => {};
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: ScriptProcessorNode | null = null;

  get isOpen(): boolean {
    return this.stream !== null;
  }

  async open(): Promise<void> {
    if (this.stream) {
      if (this.context?.state === 'suspended') await this.context.resume();
      return;
    }
    const Context = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    const context = new Context();
    this.context = context;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.stream = stream;
    const source = context.createMediaStreamSource(stream);
    // A ScriptProcessor rather than an AudioWorklet: it's deprecated but it
    // works the same in every phone browser, including iOS home-screen apps.
    const node = context.createScriptProcessor(4096, 1, 1);
    const resampler = new Resampler(context.sampleRate);
    node.onaudioprocess = (event) => this.onSound(resampler.push(event.inputBuffer.getChannelData(0)));
    source.connect(node);
    node.connect(context.destination); // silent: the output buffer is never written
    this.node = node;
    if (context.state === 'suspended') await context.resume();
  }

  close() {
    this.node?.disconnect();
    this.stream?.getTracks().forEach((track) => track.stop());
    void this.context?.close();
    this.node = null;
    this.stream = null;
    this.context = null;
  }
}
