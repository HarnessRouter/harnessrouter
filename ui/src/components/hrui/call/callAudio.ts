// A voice call's audio, both ways (CallSheet.tsx). The call speaks PCM16 mono at 24 kHz in both directions, as
// binary messages: the microphone goes out in 100 ms frames, and the harness's answer comes back in whatever
// lengths it sends and is played gaplessly.
//
// The microphone is read by an AudioWorklet on an AudioContext at 24 kHz, so the browser resamples it. A browser
// that cannot run a 24 kHz context, or cannot feed it the microphone (Firefox refused a stream at another rate),
// gets one at its own rate, and MicFramer resamples to 24 kHz itself. The worklet only hands its samples over; the
// framing is done here, on the page, where it is tested (callAudio.test.ts).
//
// What is played is a queue of AudioBufferSources, each started where the one before it ends. When the caller
// talks over the harness, the call says so (realtime.output_audio.cleared) and clear() stops and drops all of it.

/** The call's rate, both ways. */
export const RATE = 24000;
/** One frame of microphone audio: 100 ms. */
export const FRAME_SAMPLES = RATE / 10;
/** One frame's bytes (PCM16: two per sample). */
export const FRAME_BYTES = FRAME_SAMPLES * 2;

/** One sample as PCM16: clamped to [-1, 1], and silence for anything that is not a number. */
export function toInt16(x: number): number {
  if (!(x === x)) return 0;                     // NaN
  const v = x < -1 ? -1 : x > 1 ? 1 : x;
  return v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff);
}

/** Float samples as PCM16, little-endian (the call's byte order on every platform). */
export function floatToPcm16(f: Float32Array): ArrayBuffer {
  const out = new ArrayBuffer(f.length * 2);
  const v = new DataView(out);
  for (let i = 0; i < f.length; i++) v.setInt16(i * 2, toInt16(f[i]), true);
  return out;
}

/** PCM16, little-endian, as float samples. A trailing odd byte is not a sample and is left out. */
export function pcm16ToFloat(buf: ArrayBuffer): Float32Array<ArrayBuffer> {
  const n = buf.byteLength >> 1;
  const v = new DataView(buf);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = v.getInt16(i * 2, true) / 0x8000;
  return out;
}

/** The microphone's samples, at whatever rate they come, as 100 ms PCM16 frames at 24 kHz. Resampling (only when
 *  the rate is not 24 kHz) is linear and carries across chunks, so a chunk's edge makes no seam. */
export class MicFramer {
  private readonly ratio: number;
  private frame = new DataView(new ArrayBuffer(FRAME_BYTES));
  private n = 0;
  // the next output sample's place in the input, counted from the current chunk's first sample: -1 up to 0 is
  // between the previous chunk's last sample (`prev`) and this chunk's first
  private t = 0;
  private prev = 0;

  constructor(inRate: number, private readonly onFrame: (frame: ArrayBuffer) => void) {
    this.ratio = inRate > 0 ? inRate / RATE : 1;
  }

  push(chunk: Float32Array): void {
    if (this.ratio === 1) {
      for (let i = 0; i < chunk.length; i++) this.put(chunk[i]);
      return;
    }
    const len = chunk.length;
    if (!len) return;
    while (this.t <= len - 1) {
      const i = Math.floor(this.t);
      const frac = this.t - i;
      const a = i < 0 ? this.prev : chunk[i];
      const b = frac === 0 ? a : chunk[i + 1];
      this.put(a + (b - a) * frac);
      this.t += this.ratio;
    }
    this.t -= len;
    this.prev = chunk[len - 1];
  }

  private put(x: number): void {
    this.frame.setInt16(this.n * 2, toInt16(x), true);
    if (++this.n === FRAME_SAMPLES) {
      const done = this.frame.buffer as ArrayBuffer;
      this.frame = new DataView(new ArrayBuffer(FRAME_BYTES));
      this.n = 0;
      this.onFrame(done);
    }
  }
}

/** What the player needs of an AudioContext (a test gives it a stand-in). */
export interface PlayContext {
  readonly currentTime: number;
  readonly destination: AudioNode;
  createBuffer(channels: number, length: number, rate: number): AudioBuffer;
  createBufferSource(): AudioBufferSourceNode;
}

/** The harness's audio, played in order with no gap between chunks. A chunk that arrives after the queue ran dry
 *  starts a short lead ahead, so the next one lands in time. */
export class PcmPlayer {
  private at = 0;
  private readonly live = new Set<AudioBufferSourceNode>();

  constructor(private readonly ctx: PlayContext, private readonly lead = 0.06) {}

  play(pcm: ArrayBuffer): void {
    const f = pcm16ToFloat(pcm);
    if (!f.length) return;
    const b = this.ctx.createBuffer(1, f.length, RATE);
    b.copyToChannel(f, 0);
    const s = this.ctx.createBufferSource();
    s.buffer = b;
    s.connect(this.ctx.destination);
    const now = this.ctx.currentTime;
    if (this.at < now + 0.01) this.at = now + this.lead;
    s.start(this.at);
    this.at += f.length / RATE;
    this.live.add(s);
    s.onended = () => { this.live.delete(s); s.disconnect(); };
  }

  /** The caller talked over it: everything queued and not yet heard is stopped and dropped. */
  clear(): void {
    for (const s of this.live) {
      s.onended = null;
      try { s.stop(); } catch { /* not started yet, or already ended */ }
      s.disconnect();
    }
    this.live.clear();
    this.at = 0;
  }

  /** How many chunks are queued or playing. */
  get queued(): number { return this.live.size; }
}

// The worklet hands its input over in 50 ms chunks (its rate / 20), each a transferred Float32Array, and says
// nothing else. It is kept running (returns true) until its node is disconnected.
const WORKLET = `class HrCallMic extends AudioWorkletProcessor {
  constructor() { super(); this.size = Math.max(128, Math.round(sampleRate / 20)); this.buf = new Float32Array(this.size); this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = ch[i];
      if (this.n === this.size) { this.port.postMessage(this.buf, [this.buf.buffer]); this.buf = new Float32Array(this.size); this.n = 0; }
    }
    return true;
  }
}
registerProcessor('hr-call-mic', HrCallMic);`;
let workletUrl = '';

/** The call's audio once it runs: the microphone going out, the answer coming in. */
export interface CallAudio {
  play(pcm: ArrayBuffer): void;
  clear(): void;
  /** a muted microphone sends nothing: its track is turned off as well */
  setMuted(muted: boolean): void;
  /** stops the microphone and everything playing, and lets go of the audio device */
  close(): void;
}

type ACtor = new (o?: AudioContextOptions) => AudioContext;

/** Starts the call's audio on a microphone already granted. Throws when the browser cannot; the caller stops the
 *  stream then. Each 100 ms frame goes to `onFrame`. */
export async function startAudio(stream: MediaStream, onFrame: (frame: ArrayBuffer) => void): Promise<CallAudio> {
  const w = window as unknown as { AudioContext?: ACtor; webkitAudioContext?: ACtor };
  const AC = w.AudioContext || w.webkitAudioContext;
  if (!AC || typeof AudioWorkletNode === 'undefined') throw new Error('no audio worklet');
  let ctx: AudioContext | null = null;
  try {
    let src: MediaStreamAudioSourceNode;
    try {
      ctx = new AC({ sampleRate: RATE, latencyHint: 'interactive' });
      src = ctx.createMediaStreamSource(stream);
    } catch {
      // a 24 kHz context this browser will not make, or will not feed the microphone to: its own rate, resampled here
      if (ctx) void ctx.close().catch(() => {});
      ctx = new AC({ latencyHint: 'interactive' });
      src = ctx.createMediaStreamSource(stream);
    }
    if (!workletUrl) workletUrl = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
    await ctx.audioWorklet.addModule(workletUrl);
    const node = new AudioWorkletNode(ctx, 'hr-call-mic', {
      numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], channelCount: 1, channelCountMode: 'explicit',
    });
    const framer = new MicFramer(ctx.sampleRate, onFrame);
    node.port.onmessage = (e: MessageEvent) => { if (e.data instanceof Float32Array) framer.push(e.data); };
    // the worklet is drawn through a silent gain to the speakers, so every browser keeps running it
    const sink = ctx.createGain();
    sink.gain.value = 0;
    src.connect(node);
    node.connect(sink);
    sink.connect(ctx.destination);
    if (ctx.state === 'suspended') await ctx.resume().catch(() => {});
    const player = new PcmPlayer(ctx);
    const running = ctx;
    let closed = false;
    return {
      play: (pcm) => { if (!closed) player.play(pcm); },
      clear: () => player.clear(),
      setMuted: (muted) => { for (const t of stream.getAudioTracks()) t.enabled = !muted; },
      close: () => {
        if (closed) return;
        closed = true;
        node.port.onmessage = null;
        player.clear();
        try { src.disconnect(); node.disconnect(); sink.disconnect(); } catch { /* already apart */ }
        for (const t of stream.getTracks()) t.stop();
        void running.close().catch(() => {});
      },
    };
  } catch (e) {
    if (ctx) void ctx.close().catch(() => {});
    throw e;
  }
}
