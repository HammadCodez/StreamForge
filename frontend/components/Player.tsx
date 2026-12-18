"use client";

// Hls.js player with the Stream panel (S11). The panel exists to make adaptive switching
// visible in the demo (A3 §3.1, CLAUDE §8): the rendition playing now, its declared
// bitrate, the player's bandwidth estimate, the buffer, and the last switches.

import Hls, { ErrorTypes, Events, type Level } from "hls.js";
import { useCallback, useEffect, useRef, useState } from "react";

import { formatDuration, formatKbps } from "@/lib/format";

import { Button, Spinner } from "./ui";

// The Stream panel's figures refresh twice a second
const PANEL_REFRESH_MS = 500;
const MAX_SWITCHES = 10;
const AUTO = -1;

type Switch = { at: number; height: number; direction: "start" | "up" | "down" };
type Rung = { index: number; height: number; bitrateKbps: number };

function rungs(levels: Level[]): Rung[] {
  return levels
    .map((l, index) => ({ index, height: l.height, bitrateKbps: Math.round(l.bitrate / 1000) }))
    .sort((a, b) => b.height - a.height);
}

export function Player({
  src,
  refreshSource,
}: {
  src: string;
  /** Fetches a fresh signed link (the old one expired mid-watch); null if that failed. */
  refreshSource: () => Promise<string | null>;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<Hls | null>(null);
  const refreshedRef = useRef(false);
  // Height playing now, read by the switch handler (not state: the handler outlives renders)
  const playingRef = useRef<number | null>(null);
  const [levels, setLevels] = useState<Rung[]>([]);
  const [playing, setPlaying] = useState<number | null>(null);
  const [choice, setChoice] = useState<number>(AUTO);
  const [bandwidthKbps, setBandwidthKbps] = useState<number | null>(null);
  const [bufferS, setBufferS] = useState(0);
  const [switches, setSwitches] = useState<Switch[]>([]);
  const [manifestLoading, setManifestLoading] = useState(true);
  const [fatal, setFatal] = useState(false);
  const [native, setNative] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [source, setSource] = useState(src);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    let disposed = false;

    if (!Hls.isSupported()) {
      // Safari plays HLS itself; the Stream panel then has nothing to read
      if (video.canPlayType("application/vnd.apple.mpegurl")) {
        video.src = source;
        void Promise.resolve().then(() => {
          if (!disposed) {
            setNative(true);
            setManifestLoading(false);
          }
        });
      }
      return () => {
        disposed = true;
      };
    }

    const hls = new Hls({ enableWorker: true });
    hlsRef.current = hls;
    hls.on(Events.MANIFEST_PARSED, (_e, data) => {
      setLevels(rungs(data.levels));
      setManifestLoading(false);
    });
    hls.on(Events.LEVEL_SWITCHED, (_e, data) => {
      const height = hls.levels[data.level]?.height ?? 0;
      const before = playingRef.current;
      if (before !== height) {
        const direction = before === null ? "start" : height > before ? "up" : "down";
        setSwitches((list) => [{ at: video.currentTime, height, direction } as Switch, ...list].slice(0, MAX_SWITCHES));
      }
      playingRef.current = height;
      setPlaying(height);
    });
    hls.on(Events.ERROR, (_e, data) => {
      // Hls.js recovers from non-fatal errors itself; only fatal ones reach the viewer
      if (!data.fatal) return;
      const expired = data.type === ErrorTypes.NETWORK_ERROR && data.response?.code === 410;
      if (expired && !refreshedRef.current) {
        // The signed link expired mid-watch: get a new one once and carry on from here
        refreshedRef.current = true;
        const resumeAt = video.currentTime;
        void refreshSource().then((fresh) => {
          if (disposed) return;
          if (!fresh) {
            setFatal(true);
            return;
          }
          video.addEventListener("loadedmetadata", () => (video.currentTime = resumeAt), { once: true });
          setSource(fresh);
        });
        return;
      }
      setFatal(true);
    });
    hls.loadSource(source);
    hls.attachMedia(video);

    return () => {
      disposed = true;
      hls.destroy();
      hlsRef.current = null;
    };
  }, [source, attempt, refreshSource]);

  // Buffer ahead and bandwidth estimate, refreshed on a timer
  useEffect(() => {
    const timer = window.setInterval(() => {
      const video = videoRef.current;
      const hls = hlsRef.current;
      if (!video) return;
      let ahead = 0;
      for (let i = 0; i < video.buffered.length; i += 1) {
        if (video.buffered.start(i) <= video.currentTime && video.currentTime <= video.buffered.end(i)) {
          ahead = video.buffered.end(i) - video.currentTime;
        }
      }
      setBufferS(ahead);
      if (hls && Number.isFinite(hls.bandwidthEstimate)) setBandwidthKbps(Math.round(hls.bandwidthEstimate / 1000));
    }, PANEL_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, []);

  const pick = useCallback((index: number) => {
    const hls = hlsRef.current;
    setChoice(index);
    // Pinning switches at once; Auto hands the choice back to the ABR controller
    if (hls) hls.currentLevel = index;
  }, []);

  const retry = () => {
    refreshedRef.current = false;
    setFatal(false);
    setManifestLoading(true);
    setAttempt((n) => n + 1);
  };

  const current = levels.find((l) => l.height === playing);

  return (
    <div className="watch">
      <div className="player">
        {/* No caption track: captions are A2 future work, out of A3 scope */}
        <video ref={videoRef} controls playsInline className="player-video" />
        {manifestLoading && !fatal ? (
          <div className="player-overlay">
            <Spinner label="Loading video" />
          </div>
        ) : null}
        {fatal ? (
          <div className="player-overlay" role="alert">
            <p>Playback stopped. Check your connection.</p>
            <Button onClick={retry}>Retry</Button>
          </div>
        ) : null}
      </div>

      <details className="stream-panel" open>
        <summary>Stream details</summary>
        {native ? (
          <p className="muted">This browser plays the stream itself, so its quality choices are not shown.</p>
        ) : (
          <>
            <dl className="facts tabular" aria-live="polite">
              <dt>Playing</dt>
              <dd data-testid="playing-height">{playing ? `${playing}p` : "-"}</dd>
              <dt>Bitrate</dt>
              <dd>{current ? formatKbps(current.bitrateKbps) : "-"}</dd>
              <dt>Bandwidth</dt>
              <dd>{bandwidthKbps ? `${formatKbps(bandwidthKbps)} (estimate)` : "-"}</dd>
              <dt>Buffer</dt>
              <dd>{bufferS.toFixed(1)} s</dd>
            </dl>
            <fieldset className="quality">
              <legend>Quality</legend>
              <label>
                <input type="radio" name="quality" checked={choice === AUTO} onChange={() => pick(AUTO)} /> Auto
              </label>
              {levels.map((l) => (
                <label key={l.index}>
                  <input type="radio" name="quality" checked={choice === l.index} onChange={() => pick(l.index)} />{" "}
                  {l.height}p
                </label>
              ))}
            </fieldset>
            <h3 className="panel-heading">Switches</h3>
            {switches.length === 0 ? (
              <p className="muted">None yet.</p>
            ) : (
              <ol className="switches tabular">
                {switches.map((s, i) => (
                  <li key={`${s.at}-${i}`}>
                    {formatDuration(s.at)} {s.direction === "start" ? `${s.height}p start` : `to ${s.height}p (${s.direction})`}
                  </li>
                ))}
              </ol>
            )}
          </>
        )}
      </details>
    </div>
  );
}
