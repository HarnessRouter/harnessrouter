// The call's audio framing: the microphone goes out as PCM16 mono at 24 kHz in 100 ms frames (4,800 bytes), from
// whatever rate the browser gives, and the harness's PCM16 comes back as floats, played back to back.
import {
  FRAME_BYTES, FRAME_SAMPLES, LEVEL_DECAY, MicFramer, PcmPlayer, RATE, floatToPcm16, micLevel, pcm16ToFloat, rms, toInt16, type PlayContext,
} from './callAudio';

const samples = (buf: ArrayBuffer) => {
  const v = new DataView(buf);
  return Array.from({ length: buf.byteLength / 2 }, (_, i) => v.getInt16(i * 2, true));
};

function frames(inRate: number, chunks: Float32Array[]): ArrayBuffer[] {
  const out: ArrayBuffer[] = [];
  const f = new MicFramer(inRate, (b) => out.push(b));
  for (const c of chunks) f.push(c);
  return out;
}

const split = (all: Float32Array, sizes: number[]) => {
  const out: Float32Array[] = [];
  let at = 0, i = 0;
  while (at < all.length) { const n = sizes[i++ % sizes.length]; out.push(all.slice(at, at + n)); at += n; }
  return out;
};

test('a frame is 100 ms at 24 kHz: 2,400 samples, 4,800 bytes', () => {
  expect(RATE).toBe(24000);
  expect(FRAME_SAMPLES).toBe(2400);
  expect(FRAME_BYTES).toBe(4800);
});

test('a sample is clamped to the 16-bit range, both ends reached, and what is not a number is silence', () => {
  expect(toInt16(0)).toBe(0);
  expect(toInt16(1)).toBe(32767);
  expect(toInt16(-1)).toBe(-32768);
  expect(toInt16(2.5)).toBe(32767);
  expect(toInt16(-7)).toBe(-32768);
  expect(toInt16(0.5)).toBe(16384);
  expect(toInt16(Number.NaN)).toBe(0);
});

test('PCM16 is little-endian both ways, and a trailing odd byte is no sample', () => {
  const b = floatToPcm16(new Float32Array([0, 1, -1, 0.25]));
  expect(Array.from(new Uint8Array(b))).toEqual([0x00, 0x00, 0xff, 0x7f, 0x00, 0x80, 0x00, 0x20]);
  expect(Array.from(pcm16ToFloat(b))).toEqual([0, 32767 / 32768, -1, 0.25]);
  const odd = new Uint8Array([0x00, 0x40, 0x7f]).buffer;
  expect(Array.from(pcm16ToFloat(odd))).toEqual([0.5]);
});

test('at 24 kHz the microphone goes out in whole 100 ms frames, whatever lengths it comes in', () => {
  const all = Float32Array.from({ length: 3 * FRAME_SAMPLES + 700 }, (_, i) => Math.sin(i / 7) * 0.8);
  const whole = frames(24000, [all]);
  expect(whole).toHaveLength(3);
  expect(whole.every((f) => f.byteLength === FRAME_BYTES)).toBe(true);
  // the 128-sample blocks an AudioWorklet renders, and odd lengths: the same bytes
  for (const sizes of [[128], [1200], [333, 1, 4000]]) {
    const parts = frames(24000, split(all, sizes));
    expect(parts.map(samples)).toEqual(whole.map(samples));
  }
  expect(samples(whole[0]).slice(0, 3)).toEqual([0, toInt16(Math.sin(1 / 7) * 0.8), toInt16(Math.sin(2 / 7) * 0.8)]);
  // the 700 left over wait for the next chunk: 1,700 more make the fourth frame
  const f: ArrayBuffer[] = [];
  const framer = new MicFramer(24000, (b) => f.push(b));
  framer.push(all);
  expect(f).toHaveLength(3);
  framer.push(new Float32Array(1699));
  expect(f).toHaveLength(3);
  framer.push(new Float32Array(1));
  expect(f).toHaveLength(4);
});

test('at 48 kHz every second sample goes out: 4,800 in make one frame', () => {
  const ramp = Float32Array.from({ length: 4800 }, (_, i) => i / 4800);
  const out = frames(48000, split(ramp, [128]));
  expect(out).toHaveLength(1);
  expect(samples(out[0])).toEqual(Array.from({ length: 2400 }, (_, k) => toInt16(ramp[2 * k])));
});

test('at 44.1 kHz a second of a tone comes out as ten frames of the same tone, and a chunk edge makes no seam', () => {
  const tone = (rate: number, n: number) => Float32Array.from({ length: n }, (_, i) => 0.5 * Math.sin(2 * Math.PI * 440 * i / rate));
  const input = tone(44100, 44100);
  const once = frames(44100, [input]);
  expect(once).toHaveLength(10);
  const got = once.flatMap(samples);
  const want = Array.from(tone(24000, 24000), toInt16);
  // linear interpolation of a 440 Hz tone sampled at 44.1 kHz stays within a few hundredths of full scale
  const worst = Math.max(...got.map((v, i) => Math.abs(v - want[i])));
  expect(worst).toBeLessThan(0.01 * 32768);
  const chunked = frames(44100, split(input, [128, 441, 7, 2048]));
  expect(chunked.flatMap(samples)).toEqual(got);
});

// ── playing ──

class FakeSource {
  buffer: { length: number } | null = null;
  startedAt: number | null = null;
  stopped = false;
  connected = false;
  onended: (() => void) | null = null;
  connect() { this.connected = true; }
  disconnect() { this.connected = false; }
  start(at: number) { this.startedAt = at; }
  stop() { this.stopped = true; }
}

function fakeCtx() {
  const sources: FakeSource[] = [];
  const ctx = {
    currentTime: 10,
    destination: {} as AudioNode,
    createBuffer: (_c: number, length: number, rate: number) => {
      expect(rate).toBe(RATE);
      return { length, duration: length / rate, copyToChannel: () => {} } as unknown as AudioBuffer;
    },
    createBufferSource: () => { const s = new FakeSource(); sources.push(s); return s as unknown as AudioBufferSourceNode; },
  };
  return { ctx: ctx as PlayContext & { currentTime: number }, sources };
}

const pcmOf = (n: number) => new ArrayBuffer(n * 2);

test('the harness’s audio plays gaplessly: each chunk starts where the one before it ends', () => {
  const { ctx, sources } = fakeCtx();
  const p = new PcmPlayer(ctx, 0.06);
  p.play(pcmOf(2400));              // 100 ms
  p.play(pcmOf(1200));              // 50 ms
  p.play(pcmOf(4800));              // 200 ms
  expect(sources.map((s) => s.startedAt)).toEqual([10.06, 10.16, 10.21]);
  expect(sources.every((s) => s.connected)).toBe(true);
  expect(p.queued).toBe(3);
  // played: each lets go of itself
  sources[0].onended?.();
  expect(p.queued).toBe(2);
  expect(sources[0].connected).toBe(false);
});

test('a chunk after the queue ran dry starts a short lead ahead, not in the past', () => {
  const { ctx, sources } = fakeCtx();
  const p = new PcmPlayer(ctx, 0.06);
  p.play(pcmOf(2400));
  ctx.currentTime = 12;
  p.play(pcmOf(2400));
  expect(sources[1].startedAt).toBeCloseTo(12.06, 6);
});

test('when the caller talks over it, everything queued stops and is dropped, and the next answer starts afresh', () => {
  const { ctx, sources } = fakeCtx();
  const p = new PcmPlayer(ctx, 0.06);
  p.play(pcmOf(24000));
  p.play(pcmOf(24000));
  p.clear();
  expect(sources.every((s) => s.stopped && !s.connected)).toBe(true);
  expect(p.queued).toBe(0);
  ctx.currentTime = 10.5;
  p.play(pcmOf(2400));
  expect(sources[2].startedAt).toBeCloseTo(10.56, 6);
});

test('an empty chunk plays nothing', () => {
  const { ctx, sources } = fakeCtx();
  new PcmPlayer(ctx).play(new ArrayBuffer(1));
  expect(sources).toHaveLength(0);
});

test('the microphone’s level: silence is nothing, a full-scale tone is the whole meter, a voice somewhere between', () => {
  expect(rms(new Float32Array(0))).toBe(0);
  expect(rms(new Float32Array(480))).toBe(0);
  expect(rms(new Float32Array([0.5, -0.5, 0.5, -0.5]))).toBeCloseTo(0.5);
  expect(rms(new Float32Array([NaN, 1]))).toBeCloseTo(Math.SQRT1_2);
  expect(micLevel(0)).toBe(0);
  expect(micLevel(NaN)).toBe(0);
  expect(micLevel(0.0005)).toBe(0);                // about -66 dB: a quiet room
  expect(micLevel(1)).toBe(1);
  expect(micLevel(0.5)).toBe(1);                   // about -6 dB: past the ceiling
  const voice = micLevel(0.03);                    // about -30 dB
  expect(voice).toBeGreaterThan(0.5);
  expect(voice).toBeLessThan(0.75);
  expect(micLevel(0.01)).toBeLessThan(voice);
  expect(LEVEL_DECAY).toBeGreaterThan(0);
  expect(LEVEL_DECAY).toBeLessThan(1);
});
