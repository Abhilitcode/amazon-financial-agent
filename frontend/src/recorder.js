// Records the microphone and returns WAV audio: one channel, 16,000 samples
// a second. Browsers record in other formats, but the voice service on our
// server accepts WAV only.

const SAMPLE_RATE = 16000;

export async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const recorder = new MediaRecorder(stream);
  const parts = [];
  recorder.ondataavailable = (event) => parts.push(event.data);
  const started = new Promise((resolve) => (recorder.onstart = resolve));
  recorder.start();
  await started; // so the user is not told to speak too early

  const releaseMicrophone = () => stream.getTracks().forEach((track) => track.stop());

  return {
    async stop() {
      const stopped = new Promise((resolve) => (recorder.onstop = resolve));
      if (recorder.state !== "inactive") {
        recorder.stop();
        await stopped;
      }
      releaseMicrophone();
      return convertToWav(new Blob(parts, { type: recorder.mimeType }));
    },
    cancel() {
      if (recorder.state !== "inactive") recorder.stop();
      releaseMicrophone();
    },
  };
}

async function convertToWav(recording) {
  const context = new AudioContext();
  try {
    const decoded = await context.decodeAudioData(await recording.arrayBuffer());
    const length = Math.ceil(decoded.duration * SAMPLE_RATE);
    const offline = new OfflineAudioContext(1, length, SAMPLE_RATE);
    const source = offline.createBufferSource();
    source.buffer = decoded;
    source.connect(offline.destination);
    source.start();
    const result = await offline.startRendering();
    return encodeWav(result.getChannelData(0));
  } finally {
    context.close();
  }
}

// `samples` are numbers from -1 to 1. A WAV file is a 44-byte description
// followed by the samples as 16-bit whole numbers.
export function encodeWav(samples) {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (position, value) =>
    [...value].forEach((letter, i) => view.setUint8(position + i, letter.charCodeAt(0)));

  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // plain (PCM) audio
  view.setUint16(22, 1, true); // one channel
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true); // bytes a second
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true); // bits a sample
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);

  samples.forEach((sample, i) => {
    const limited = Math.max(-1, Math.min(1, sample));
    view.setInt16(44 + i * 2, Math.round(limited * 32767), true);
  });
  return new Blob([view], { type: "audio/wav" });
}
