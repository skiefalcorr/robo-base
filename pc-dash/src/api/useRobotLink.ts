/**
 * useRobotLink — manages the two persistent WebSocket connections:
 *   /ws/telemetry  (server → client, 15 Hz)
 *   /ws/control    (client → server, commands + heartbeat)
 *
 * Features:
 *   - Auto-reconnect with exponential backoff (1 s → 30 s cap)
 *   - 300 ms heartbeat on /ws/control
 *   - 2 s RTT ping/pong on /ws/control
 *   - Staleness detection (>1.5 s without telemetry → "stale")
 *   - Throttled set_pose / set_targets sender (max 20 Hz, flush on release)
 */

import { useCallback, useEffect, useRef } from 'react';
import { useRobotStore } from '../store/robotStore';
import type { TelemetrySnapshot } from '../types/protocol';

const HEARTBEAT_INTERVAL_MS = 300;
const PING_INTERVAL_MS = 2000;
const STALE_THRESHOLD_MS = 1500;
const POSE_THROTTLE_MS = 50; // 20 Hz
const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30000;

export interface RobotLink {
  /** Send a set_pose command (throttled to 20 Hz). */
  sendPose: (panDeg: number, tiltDeg: number, speed?: number) => void;
  /** Flush the last pending pose immediately (call on pointer release). */
  flushPose: () => void;
  /** Send a generic set_targets command (throttled to 20 Hz). */
  sendTargets: (targets: Record<string, number>, speed?: number) => void;
  /** Flush the last pending targets immediately. */
  flushTargets: () => void;
  /** Send a set_torque command. */
  sendTorque: (servo: string, enabled: boolean) => void;
  /** Whether the link is currently connected. */
  connected: boolean;
}

export function useRobotLink(): RobotLink {
  const host = useRobotStore((s) => s.host);
  const setConnection = useRobotStore((s) => s.setConnection);
  const setPing = useRobotStore((s) => s.setPing);
  const setTelemetry = useRobotStore((s) => s.setTelemetry);
  const setManifest = useRobotStore((s) => s.setManifest);
  const pushLog = useRobotStore((s) => s.pushLog);

  const telemetryWsRef = useRef<WebSocket | null>(null);
  const controlWsRef = useRef<WebSocket | null>(null);
  const heartbeatTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pingTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const staleTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptRef = useRef(0);
  const connectedRef = useRef(false);
  const poseThrottleRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingPoseRef = useRef<{ pan: number; tilt: number; speed?: number } | null>(null);
  const targetsThrottleRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingTargetsRef = useRef<{ targets: Record<string, number>; speed?: number } | null>(null);
  // Guard: when we intentionally close a WS (reconnect, unmount, host change),
  // don't trigger the onclose → scheduleReconnect loop.
  const intentionalCloseRef = useRef(false);

  // -----------------------------------------------------------------------
  // Pose sender (throttled)
  // -----------------------------------------------------------------------

  const flushPose = useCallback(() => {
    const pending = pendingPoseRef.current;
    if (!pending) return;
    pendingPoseRef.current = null;
    if (poseThrottleRef.current) {
      clearTimeout(poseThrottleRef.current);
      poseThrottleRef.current = null;
    }
    const ws = controlWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'set_pose',
          pan_deg: pending.pan,
          tilt_deg: pending.tilt,
          ...(pending.speed !== undefined ? { speed: pending.speed } : {}),
          ts: Date.now() / 1000,
        }),
      );
    }
  }, []);

  const sendPose = useCallback(
    (panDeg: number, tiltDeg: number, speed?: number) => {
      pendingPoseRef.current = { pan: panDeg, tilt: tiltDeg, speed };
      if (!poseThrottleRef.current) {
        flushPose();
        poseThrottleRef.current = setTimeout(() => {
          poseThrottleRef.current = null;
          flushPose();
        }, POSE_THROTTLE_MS);
      }
    },
    [flushPose],
  );

  // -----------------------------------------------------------------------
  // Generic targets sender (throttled)
  // -----------------------------------------------------------------------

  const flushTargets = useCallback(() => {
    const pending = pendingTargetsRef.current;
    if (!pending) return;
    pendingTargetsRef.current = null;
    if (targetsThrottleRef.current) {
      clearTimeout(targetsThrottleRef.current);
      targetsThrottleRef.current = null;
    }
    const ws = controlWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'set_targets',
          targets: pending.targets,
          ...(pending.speed !== undefined ? { speed: pending.speed } : {}),
          ts: Date.now() / 1000,
        }),
      );
    }
  }, []);

  const sendTargets = useCallback(
    (targets: Record<string, number>, speed?: number) => {
      pendingTargetsRef.current = { targets, speed };
      if (!targetsThrottleRef.current) {
        flushTargets();
        targetsThrottleRef.current = setTimeout(() => {
          targetsThrottleRef.current = null;
          flushTargets();
        }, POSE_THROTTLE_MS);
      }
    },
    [flushTargets],
  );

  const sendTorque = useCallback((servo: string, enabled: boolean) => {
    const ws = controlWsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'set_torque', servo, enabled }));
    }
  }, []);

  // -----------------------------------------------------------------------
  // Connection management
  // -----------------------------------------------------------------------

  const connect = useCallback(() => {
    // Mark intentional close so onclose handlers don't schedule reconnect.
    // The flag is reset in onopen (async), NOT synchronously — because
    // WebSocket.onclose fires asynchronously after .close() is called.
    intentionalCloseRef.current = true;
    telemetryWsRef.current?.close();
    controlWsRef.current?.close();
    if (heartbeatTimerRef.current) clearInterval(heartbeatTimerRef.current);
    if (pingTimerRef.current) clearInterval(pingTimerRef.current);
    if (staleTimerRef.current) clearInterval(staleTimerRef.current);
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);

    setConnection('connecting');
    pushLog('SYS', `Connecting to ${host}…`);

    const wsBase = `ws://${host}`;

    // --- Telemetry WS ---
    const telemetryWs = new WebSocket(`${wsBase}/ws/telemetry`);
    telemetryWsRef.current = telemetryWs;

    telemetryWs.onopen = () => {
      intentionalCloseRef.current = false;
      reconnectAttemptRef.current = 0;
      connectedRef.current = true;
      setConnection('connected');
      pushLog('SYS', 'Telemetry connected');

      // Start staleness checker
      staleTimerRef.current = setInterval(() => {
        const lastTs = useRobotStore.getState().lastTelemetryTs;
        if (lastTs && Date.now() - lastTs > STALE_THRESHOLD_MS) {
          setConnection('stale');
        }
      }, 500);
    };

    telemetryWs.onmessage = (event) => {
      try {
        const snapshot: TelemetrySnapshot = JSON.parse(event.data);
        setTelemetry(snapshot);
        if (useRobotStore.getState().connection === 'stale') {
          setConnection('connected');
        }
      } catch {
        // ignore malformed messages
      }
    };

    telemetryWs.onclose = () => {
      if (intentionalCloseRef.current) {
        intentionalCloseRef.current = false;
        return;
      }
      connectedRef.current = false;
      setConnection('reconnecting');
      pushLog('SYS', 'Telemetry disconnected — reconnecting…');
      scheduleReconnect();
    };

    telemetryWs.onerror = () => {
      telemetryWs.close();
    };

    // --- Control WS ---
    const controlWs = new WebSocket(`${wsBase}/ws/control`);
    controlWsRef.current = controlWs;

    controlWs.onopen = () => {
      pushLog('SYS', 'Control connected');

      // Start heartbeat (300 ms)
      heartbeatTimerRef.current = setInterval(() => {
        if (controlWs.readyState === WebSocket.OPEN) {
          controlWs.send(JSON.stringify({ type: 'heartbeat', ts: Date.now() / 1000 }));
        }
      }, HEARTBEAT_INTERVAL_MS);

      // Start RTT ping (2 s)
      pingTimerRef.current = setInterval(() => {
        if (controlWs.readyState === WebSocket.OPEN) {
          controlWs.send(JSON.stringify({ type: 'ping', ts: Date.now() }));
        }
      }, PING_INTERVAL_MS);
    };

    controlWs.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'pong' && typeof msg.ts === 'number') {
          const rtt = Date.now() - msg.ts;
          setPing(rtt);
        }
      } catch {
        // ignore
      }
    };

    controlWs.onclose = () => {
      if (heartbeatTimerRef.current) {
        clearInterval(heartbeatTimerRef.current);
        heartbeatTimerRef.current = null;
      }
      if (pingTimerRef.current) {
        clearInterval(pingTimerRef.current);
        pingTimerRef.current = null;
      }
    };

    controlWs.onerror = () => {
      controlWs.close();
    };

    // --- Fetch manifest ---
    fetch(`http://${host}/api/v1/manifest`)
      .then((r) => r.json())
      .then((manifest) => {
        setManifest(manifest);
        pushLog('SYS', `Manifest loaded: ${manifest.robot.name}`);
      })
      .catch((err) => {
        pushLog('ERR', `Manifest fetch failed: ${err.message}`);
      });

    // --- Reconnect scheduler ---
    function scheduleReconnect() {
      const delay = Math.min(
        RECONNECT_BASE_MS * Math.pow(2, reconnectAttemptRef.current),
        RECONNECT_MAX_MS,
      );
      reconnectAttemptRef.current += 1;
      reconnectTimerRef.current = setTimeout(connect, delay);
    }
  }, [host, setConnection, setPing, setTelemetry, setManifest, pushLog]);

  // Connect on mount and when host changes
  useEffect(() => {
    connect();
    return () => {
      intentionalCloseRef.current = true;
      telemetryWsRef.current?.close();
      controlWsRef.current?.close();
      if (heartbeatTimerRef.current) clearInterval(heartbeatTimerRef.current);
      if (pingTimerRef.current) clearInterval(pingTimerRef.current);
      if (staleTimerRef.current) clearInterval(staleTimerRef.current);
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (poseThrottleRef.current) clearTimeout(poseThrottleRef.current);
      if (targetsThrottleRef.current) clearTimeout(targetsThrottleRef.current);
    };
  }, [connect]);

  return {
    sendPose,
    flushPose,
    sendTargets,
    flushTargets,
    sendTorque,
    connected: connectedRef.current,
  };
}
