// Names for the generated API types of Vigilantia's endpoints (@core/api/schema, from the server's Pydantic models:
// its router is part of the API's description). The core's own names are in @core/api/types.
import type { components } from "@core/api/schema";

type Schemas = components["schemas"];
export type CameraRow = Schemas["CameraRow"];
export type ZoneMask = Schemas["ZoneMask"];
export type VigilantiaRow = Schemas["VigilantiaRow"];
export type RtspCamera = Schemas["RtspCamera"];
export type RtspCameras = Schemas["RtspCameras"];
export type AlertRules = Schemas["AlertRules"];
export type StoredVisionData = Schemas["StoredVisionData"];
export type CasusPage = Schemas["CasusPage"];
export type CasusEvent = Schemas["CasusEvent"];
export type CasusChoices = Schemas["CasusChoices"];
export type FilmClipInfo = Schemas["FilmClipInfo"];
export type CasusFilm = Schemas["CasusFilm"];
export type CasusRuns = Schemas["CasusRuns"];
export type FaceSummary = Schemas["FaceSummary"];
export type FaceEmbedding = Schemas["FaceEmbedding"];
export type OpenFace = Schemas["OpenFace"];
export type RematchState = Schemas["RematchState"];
export type EnrollSession = Schemas["EnrollSession"];
export type CasusRecent = Schemas["CasusRecent"];
export type LiveView = Schemas["LiveView"];
export type LiveAnalysisRow = Schemas["LiveAnalysisRow"];
export type SpeakerInfo = Schemas["SpeakerInfo"];
