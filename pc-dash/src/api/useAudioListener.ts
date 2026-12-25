/**
 * useAudioListener — on-demand live mic audio playback.
 *
 * Connects to WS /ws/audio_in, converts PCM s16le → Float32, and schedules
 * gapless playback via Web Audio API with a ~100 ms jitter buffer.
 * Also provides a 5-second WAV recorder.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useRobotStore } from '../store/robotStore';
import type { AudioConfigMessage } from '../types/protocol';

const JITTER_BUFFER_MS = 500;
const RECORD_DURATION_S = 5;
const MAX_DRIFT_MS = 2000;

export interface AudioListener {
  listening: boolean;
  volume: number; // 0–100
  setVolume: (v: number) => void;
  toggleListen: () => void;
  recording: boolean;
  recordWav: () => void;
  /** Live waveform data for mini-canvas (updated ~15 Hz). */
  waveformRef: React.MutableRefObject<Float32Array>;
}

export function useAudioListener(): AudioListener {
  const host = useRobotStore((s) => s.host);
  const pushLog = useRobotStore((s) => s.pushLog);

  const [listening, setListening] = useState(false);
  const [volume, setVolumeState] = useState(80);
  const [recording, setRecording] = useState(false);

  // Refs mirroring state for use inside WS callbacks (avoids stale closures)
  const listeningRef = useRef(false);
  const recordingRef = useRef(false);
  const volumeRef = useRef(80);

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const gainNodeRef = useRef<GainNode | null>(null);
  const nextPlayTimeRef = useRef(0);
  const audioConfigRef = useRef<AudioConfigMessage | null>(null);
  const waveformRef = useRef<Float32Array>(new Float32Array(256));

  // Recording state
  const recordingChunksRef = useRef<Int16Array[]>([]);
  const recordingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // -----------------------------------------------------------------------
  // Volume
  // -----------------------------------------------------------------------

  const setVolume = useCallback((v: number) => {
    setVolumeState(v);
    volumeRef.current = v;
    if (gainNodeRef.current) {
      gainNodeRef.current.gain.value = v / 100;
    }
  }, []);

  // -----------------------------------------------------------------------
  // WAV recording
  // -----------------------------------------------------------------------

  const recordWav = useCallback(() => {
    if (!listeningRef.current) {
      pushLog('ERR', 'Cannot record: not listening');
      return;
    }
    if (recordingRef.current) return;

    recordingRef.current = true;
    setRecording(true);
    recordingChunksRef.current = [];

    pushLog('SYS', `Recording ${RECORD_DURATION_S}s WAV…`);

    recordingTimerRef.current = setTimeout(() => {
      recordingRef.current = false;
      setRecording(false);
      // Build WAV file and trigger download
      const cfg = audioConfigRef.current;
      if (!cfg) return;

      const chunks = recordingChunksRef.current;
      const totalSamples = chunks.reduce((sum, c) => sum + c.length, 0);
      const pcmData = new Int16Array(totalSamples);
      let offset = 0;
      for (const chunk of chunks) {
        pcmData.set(chunk, offset);
        offset += chunk.length;
      }

      const wavBlob = buildWavBlob(pcmData, cfg.sample_rate, cfg.channels);
      const url = URL.createObjectURL(wavBlob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `mic-recording-${Date.now()}.wav`;
      a.click();
      URL.revokeObjectURL(url);

      pushLog('SYS', `WAV saved (${totalSamples} samples, ${(totalSamples / cfg.sample_rate).toFixed(1)}s)`);
    }, RECORD_DURATION_S * 1000);
  }, [pushLog]);

  // -----------------------------------------------------------------------
  // Toggle listen
  // -----------------------------------------------------------------------

  const stopListening = useCallback(() => {
    // Guard: don't log if we were never listening (e.g. StrictMode unmount)
    const wasListening = listeningRef.current;

    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    gainNodeRef.current = null;
    audioConfigRef.current = null;
    nextPlayTimeRef.current = 0;
    if (recordingTimerRef.current) {
      clearTimeout(recordingTimerRef.current);
      recordingTimerRef.current = null;
    }
    listeningRef.current = false;
    recordingRef.current = false;
    setRecording(false);
    setListening(false);
    if (wasListening) {
      pushLog('SYS', 'Audio listener stopped');
    }
  }, [pushLog]);

  const startListening = useCallback(() => {
    // Create/resume AudioContext
    const ctx = new AudioContext();
    audioCtxRef.current = ctx;
    const gain = ctx.createGain();
    gain.gain.value = volumeRef.current / 100;
    gain.connect(ctx.destination);
    gainNodeRef.current = gain;
    nextPlayTimeRef.current = ctx.currentTime + JITTER_BUFFER_MS / 1000;

    // Connect WS
    const ws = new WebSocket(`ws://${host}/ws/audio_in`);
    ws.binaryType = 'arraybuffer';
    wsRef.current = ws;

    ws.onopen = () => {
      listeningRef.current = true;
      setListening(true);
      pushLog('SYS', 'Audio listener connected');
    };

    ws.onmessage = (event) => {
      if (typeof event.data === 'string') {
        // Metadata header
        try {
          const cfg: AudioConfigMessage = JSON.parse(event.data);
          if (cfg.type === 'audio_config') {
            audioConfigRef.current = cfg;
          }
        } catch {
          // ignore
        }
        return;
      }

      // Binary PCM chunk
      const arrayBuffer = event.data as ArrayBuffer;
      const int16 = new Int16Array(arrayBuffer);

      // Record if active (use ref, not stale state)
      if (recordingRef.current) {
        recordingChunksRef.current.push(new Int16Array(int16));
      }

      // Convert to Float32 and schedule playback
      const ctx = audioCtxRef.current;
      const gain = gainNodeRef.current;
      const cfg = audioConfigRef.current;
      if (!ctx || !gain || !cfg) return;

      const float32 = new Float32Array(int16.length);
      for (let i = 0; i < int16.length; i++) {
        float32[i] = int16[i] / 32768.0;
      }

      // Update waveform ref (downsample to 256 points)
      const step = Math.max(1, Math.floor(float32.length / 256));
      for (let i = 0; i < 256; i++) {
        waveformRef.current[i] = float32[Math.min(i * step, float32.length - 1)];
      }

      // Schedule gapless playback
      const buffer = ctx.createBuffer(cfg.channels, int16.length, cfg.sample_rate);
      for (let ch = 0; ch < cfg.channels; ch++) {
        const channelData = buffer.getChannelData(ch);
        for (let i = 0; i < int16.length; i++) {
          channelData[i] = float32[i];
        }
      }
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(gain);

      const now = ctx.currentTime;
      // If we've drifted too far ahead (e.g. tab was backgrounded), snap back
      if (nextPlayTimeRef.current - now > MAX_DRIFT_MS / 1000) {
        nextPlayTimeRef.current = now + JITTER_BUFFER_MS / 1000;
      }
      // If the chunk arrived late, play it immediately — don't add silence.
      // Reset the schedule so subsequent chunks are relative to this snap point.
      if (nextPlayTimeRef.current < now) {
        nextPlayTimeRef.current = now;
      }
      source.start(nextPlayTimeRef.current);
      nextPlayTimeRef.current += buffer.duration;
    };

    ws.onclose = () => {
      if (listeningRef.current) {
        pushLog('SYS', 'Audio listener disconnected');
      }
      listeningRef.current = false;
      setListening(false);
    };

    ws.onerror = () => {
      pushLog('ERR', 'Audio listener WebSocket error');
      ws.close();
    };
  }, [host, pushLog]);

  const toggleListen = useCallback(() => {
    if (listeningRef.current) {
      stopListening();
    } else {
      startListening();
    }
  }, [startListening, stopListening]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      stopListening();
    };
  }, [stopListening]);

  return {
    listening,
    volume,
    setVolume,
    toggleListen,
    recording,
    recordWav,
    waveformRef,
  };
}

// ---------------------------------------------------------------------------
// WAV file builder
// ---------------------------------------------------------------------------

function buildWavBlob(pcm: Int16Array, sampleRate: number, channels: number): Blob {
  const numSamples = pcm.length;
  const byteRate = sampleRate * channels * 2;
  const blockAlign = channels * 2;
  const dataSize = numSamples * 2;
  const bufferSize = 44 + dataSize;
  const buffer = new ArrayBuffer(bufferSize);
  const view = new DataView(buffer);

  // RIFF header
  writeString(view, 0, 'RIFF');
  view.setUint32(4, bufferSize - 8, true);
  writeString(view, 8, 'WAVE');

  // fmt sub-chunk
  writeString(view, 12, 'fmt ');
  view.setUint32(16, 16, true); // sub-chunk size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, channels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, byteRate, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, 16, true); // bits per sample

  // data sub-chunk
  writeString(view, 36, 'data');
  view.setUint32(40, dataSize, true);

  // PCM data
  for (let i = 0; i < numSamples; i++) {
    view.setInt16(44 + i * 2, pcm[i], true);
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

function writeString(view: DataView, offset: number, str: string): void {
  for (let i = 0; i < str.length; i++) {
    view.setUint8(offset + i, str.charCodeAt(i));
  }
}
