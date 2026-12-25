/**
 * pc-dash — Main application layout.
 *
 * Dark engineering theme, dense desktop layout for 1080p.
 */

import { useEffect } from 'react';
import TopBar from './components/TopBar';
import VisionPanel from './panels/VisionPanel';
import ServoPanel from './panels/ServoPanel';
import PiHealthPanel from './panels/PiHealthPanel';
import MicPanel from './panels/MicPanel';
import LogAndActionsPanel from './panels/LogAndActionsPanel';
import { useRobotLink } from './api/useRobotLink';
import { useRobotStore } from './store/robotStore';
import { postEstop } from './api/rest';

export default function App() {
  // Activate the robot link (connects WS, heartbeat, manifest fetch)
  const { sendPose, flushPose, sendTargets, flushTargets, sendTorque } = useRobotLink();

  const host = useRobotStore((s) => s.host);
  const pushLog = useRobotStore((s) => s.pushLog);

  // Global E-STOP hotkey (Spacebar)
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      const target = e.target as HTMLElement;
      if (
        target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.tagName === 'SELECT' ||
        target.isContentEditable
      ) {
        return;
      }
      e.preventDefault();
      postEstop(host, 'manual')
        .then(() => pushLog('ERR', 'E-STOP triggered (Spacebar)'))
        .catch((err) => pushLog('ERR', `E-STOP failed: ${(err as Error).message}`));
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [host, pushLog]);

  return (
    <div className="h-screen flex flex-col bg-slate-950 text-slate-200">
      <TopBar />

      <main className="flex-1 flex gap-3 p-3 min-h-0">
        {/* Left column — Vision (primary focus) */}
        <div className="flex-1 min-w-0 flex flex-col gap-3">
          <VisionPanel sendPose={sendPose} flushPose={flushPose} />
        </div>

        {/* Right column — Servos + Health + Mic */}
        <div className="w-[460px] shrink-0 flex flex-col gap-3 min-h-0">
          <ServoPanel sendTargets={sendTargets} flushTargets={flushTargets} sendTorque={sendTorque} />
          <div className="flex gap-3 flex-1 min-h-0">
            <div className="flex-1 min-w-0">
              <PiHealthPanel />
            </div>
            <div className="flex-1 min-w-0">
              <MicPanel />
            </div>
          </div>
        </div>
      </main>

      {/* Bottom drawer — Log & Actions */}
      <div className="shrink-0 px-3 pb-3">
        <LogAndActionsPanel />
      </div>
    </div>
  );
}
