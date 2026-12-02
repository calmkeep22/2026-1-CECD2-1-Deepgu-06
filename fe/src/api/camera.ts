import client from "./client";

export interface Camera {
  id: number;
  cameraId: string;
  name: string;
  location: string | null;
  status: string;
  active: boolean;
}

export interface CameraDetail extends Camera {
  streamKey: string;
  description: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface CameraPublishCredentials {
  publishToken: string;
  publishTokenExpiresAt: string;
  publishUrl: string;
  path?: string;
}

export type CreatedCamera = CameraDetail & CameraPublishCredentials;

export interface StreamStatus {
  camera_id: string;
  camera_status: string;
  current_session: {
    session_id: number;
    status: string;
    hls_url: string | null;
    started_at: string;
    stopped_at: string | null;
  } | null;
}

export interface MediaToken {
  token: string;
  token_type: "Bearer";
  expires_at: string;
  path: string;
}

export const getCameras = async (): Promise<Camera[]> => {
  const res = await client.get("/api/cameras");
  return res.data.data;
};

export const getCameraDetail = async (cameraId: string): Promise<CameraDetail> => {
  const res = await client.get(`/api/cameras/${cameraId}`);
  return res.data.data;
};

export const createCamera = async (data: {
  cameraId: string;
  name: string;
  location: string;
  streamKey: string;
  description?: string;
}): Promise<CreatedCamera> => {
  const res = await client.post("/api/cameras", data);
  return res.data.data;
};

export const issueCameraPublishToken = async (cameraId: string): Promise<CameraPublishCredentials> => {
  const res = await client.post(`/api/cameras/${cameraId}/publish-token`, {});
  return res.data.data;
};

export const deleteCamera = async (cameraId: string) => {
  const res = await client.delete(`/api/cameras/${cameraId}`);
  return res.data.data;
};

export const startStream = async (cameraId: string) => {
  const res = await client.post(`/api/cameras/${cameraId}/stream/start`, {});
  return res.data.data;
};

export const stopStream = async (cameraId: string) => {
  const res = await client.post(`/api/cameras/${cameraId}/stream/stop`, {});
  return res.data.data;
};

export const getStreamStatus = async (cameraId: string): Promise<StreamStatus> => {
  const res = await client.get(`/api/cameras/${cameraId}/stream`);
  return res.data.data;
};

export const getMediaToken = async (cameraId: string): Promise<MediaToken> => {
  const res = await client.post(`/api/cameras/${cameraId}/media-token`, {});
  return res.data.data;
};

export const heartbeatDemoStream = async () => {
  const res = await client.post("/api/demo/heartbeat");
  return res.data.data;
};
