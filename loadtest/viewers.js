// Viewer load for the scenario runs: each k6 virtual user is one viewer playing a stream
// through the gateway's edge cache at playback pace. Run by `docker compose --profile test
// run --rm viewers` (see README); the scenario runner stops it with SIGINT when the upload
// burst ends, and k6 still writes the summary (exit code 105 on interrupt).
//
// The master path is a signed link (a credential, CLAUDE §7.5), so: k6 logging is off
// (`--log-output=none`: a failed request would log its URL), the `url` system tag is not
// recorded, and the summary holds aggregates only.

import http from "k6/http";
import exec from "k6/execution";
import { sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const GATEWAY = __ENV.GATEWAY || "http://gateway:8080";
const MASTER_PATH = __ENV.MASTER_PATH;
const VIEWERS = parseInt(__ENV.VIEWERS || "10", 10);
const OUT = __ENV.OUT || "/results/viewers.json";
// Long enough for any scenario; the runner interrupts it when the burst is done
const MAX_DURATION = __ENV.MAX_DURATION || "3h";
// Viewers start spread over one segment, not all on the same instant
const START_SPREAD_S = 4;
const REQUEST_TIMEOUT = "30s";

if (!MASTER_PATH) {
  throw new Error("MASTER_PATH is not set");
}

export const options = {
  scenarios: {
    viewers: { executor: "constant-vus", vus: VIEWERS, duration: MAX_DURATION },
  },
  // No `url` tag: it would carry the signature into every metric sample
  systemTags: ["status", "method", "name", "scenario", "expected_response", "error_code"],
  discardResponseBodies: true,
  summaryTrendStats: ["min", "med", "avg", "p(95)", "p(99)", "max", "count"],
};

const segmentSeconds = new Trend("viewer_segment_fetch_s");
const segments = new Counter("viewer_segments");
const lateSegments = new Counter("viewer_late_segments");
const failures = new Counter("viewer_failures");
const cacheHits = new Counter("viewer_cache_hit");
const cacheMisses = new Counter("viewer_cache_miss");

const base = MASTER_PATH.slice(0, MASTER_PATH.lastIndexOf("/") + 1);

// Playlists are small text and must be read, so their bodies are kept
function getText(path, name) {
  const res = http.get(GATEWAY + path, {
    tags: { name },
    responseType: "text",
    timeout: REQUEST_TIMEOUT,
  });
  if (res.status !== 200) {
    failures.add(1, { name });
    return null;
  }
  return res.body;
}

function uris(playlist) {
  return playlist.split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
}

// [duration_s, uri] for each segment of a variant playlist
function segmentList(playlist) {
  const out = [];
  let duration = 0;
  for (const raw of playlist.split("\n")) {
    const line = raw.trim();
    if (line.startsWith("#EXTINF:")) {
      duration = parseFloat(line.slice("#EXTINF:".length));
    } else if (line && !line.startsWith("#")) {
      out.push([duration, line]);
    }
  }
  return out;
}

// One play-through of the clip; k6 loops it for as long as the run lasts
export default function () {
  if (exec.vu.iterationInScenario === 0) {
    sleep(Math.random() * START_SPREAD_S);
  }
  const master = getText(MASTER_PATH, "master");
  if (master === null) {
    sleep(START_SPREAD_S);
    return;
  }
  const variants = uris(master);
  // Fixed rendition per viewer, spread evenly over the ladder (no ABR emulation)
  const variant = variants[(exec.vu.idInTest - 1) % variants.length];
  const variantDir = variant.slice(0, variant.lastIndexOf("/") + 1);
  const playlist = getText(base + variant, "variant");
  if (playlist === null) {
    sleep(START_SPREAD_S);
    return;
  }
  for (const [duration, uri] of segmentList(playlist)) {
    const started = Date.now();
    const res = http.get(GATEWAY + base + variantDir + uri, {
      tags: { name: "segment" },
      timeout: REQUEST_TIMEOUT,
    });
    const took = (Date.now() - started) / 1000;
    segments.add(1);
    segmentSeconds.add(took);
    if (res.status !== 200) {
      failures.add(1, { name: "segment" });
    }
    const cache = res.headers["X-Cache-Status"];
    if (cache === "HIT") {
      cacheHits.add(1);
    } else if (cache) {
      cacheMisses.add(1);
    }
    // Slower than the segment's own length: a real player would run dry and rebuffer
    if (took > duration) {
      lateSegments.add(1);
    }
    // Playback pace: the next segment is wanted once this one's video time has passed
    sleep(Math.max(0, duration - took));
  }
}

function count(data, name) {
  const metric = data.metrics[name];
  return metric ? metric.values.count : 0;
}

export function handleSummary(data) {
  const fetch = data.metrics.viewer_segment_fetch_s;
  const requests = data.metrics.http_reqs;
  const summary = {
    viewers: VIEWERS,
    duration_s: data.state.testRunDurationMs / 1000,
    requests: requests ? requests.values.count : 0,
    requests_per_s: requests ? requests.values.rate : 0,
    bytes_received: data.metrics.data_received.values.count,
    segments: count(data, "viewer_segments"),
    late_segments: count(data, "viewer_late_segments"),
    failures: count(data, "viewer_failures"),
    cache_hit: count(data, "viewer_cache_hit"),
    cache_miss: count(data, "viewer_cache_miss"),
    segment_fetch_s: fetch ? fetch.values : null,
  };
  return {
    [OUT]: JSON.stringify(summary, null, 2) + "\n",
    stdout: `viewers ${VIEWERS}: ${summary.segments} segments, ${summary.failures} failures, ` +
      `${summary.late_segments} late, written to ${OUT}\n`,
  };
}
