// API shapes, generated from the API's own OpenAPI schema (lib/openapi.json, kept in step
// with the API by an integration test). Never hand-written: two copies drift.
import type { components } from "./api-schema";

type Schemas = components["schemas"];

export type Me = Schemas["MeOut"];
export type TokenResponse = Schemas["TokenResponse"];
export type Role = Schemas["Role"];
export type VideoStatus = Schemas["VideoStatus"];
export type VideoSummary = Schemas["VideoSummary"];
export type VideoPage = Schemas["VideoPage"];
export type VideoDetail = Schemas["VideoDetail"];
export type VideoStatusOut = Schemas["VideoStatusOut"];
export type StatusStep = Schemas["StatusStep"];
export type Attempt = Schemas["AttemptOut"];
export type Rendition = Schemas["RenditionOut"];
export type Playback = Schemas["PlaybackOut"];
export type UploadInitResponse = Schemas["UploadInitResponse"];
export type User = Schemas["UserOut"];
export type UserWithPassword = Schemas["UserWithPassword"];

/** The six pipeline states in order (FR-5). */
export const STATUS_ORDER: readonly VideoStatus[] = [
  "PENDING",
  "UPLOADED",
  "QUEUED",
  "PROCESSING",
  "COMPLETED",
  "FAILED",
];

export const TERMINAL: ReadonlySet<VideoStatus> = new Set(["COMPLETED", "FAILED"]);

export const ROLE_LABEL: Record<Role, string> = {
  viewer: "Viewer",
  creator: "Creator",
  admin: "Admin",
};
