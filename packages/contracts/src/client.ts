import type {
  BoundarySuggestionReviewRequest,
  BoundaryBatchReviewRequest,
  AudioAlignmentRequest,
  F0Frame,
  JobResponse,
  LyricsAlignRequest,
  MelodyOptions,
  ProjectSummary,
  ProjectCatalogSummary,
  ProjectBulkDeleteRequest,
  ProjectBulkDeleteResponse,
  RequantizeRequest,
  ScoreProject,
  ScoreProjectNote,
  StructurePatch,
  UploadResponse,
} from "./index";
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown,
  ) {
    super(message);
  }
}

export type ProjectExportFormat =
  | "midi"
  | "musicxml"
  | "staff.svg"
  | "staff.png"
  | "staff.pdf"
  | "jianpu.svg"
  | "jianpu.png"
  | "jianpu.pdf";

export interface ProjectExportDownload {
  blob: Blob;
  fileName: string;
}

export class VocalScoreApi {
  constructor(private baseUrl = "/api") {}
  private async fail(response: Response): Promise<never> {
    let message = `API request failed (${response.status})`;
    let detail: unknown;
    try {
      const body = await response.json();
      detail = body.detail;
      if (typeof detail === "string") message = detail;
      else if (detail && typeof detail === "object" && "code" in detail)
        message = String(detail.code);
    } catch {}
    throw new ApiError(response.status, message, detail);
  }
  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`${this.baseUrl}${path}`, init);
    if (!response.ok) await this.fail(response);
    return response.status === 204
      ? (undefined as T)
      : (response.json() as Promise<T>);
  }
  upload(file: File, signal?: AbortSignal): Promise<UploadResponse> {
    const body = new FormData();
    body.append("file", file);
    return this.request("/v1/uploads", { method: "POST", body, signal });
  }
  createJob(
    uploadId: string,
    quality: "demo" | "high" | "experimental" = "demo",
    projectId?: string,
  ): Promise<JobResponse> {
    return this.request("/v1/jobs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        upload_id: uploadId,
        project_id: projectId,
        options:
          quality === "experimental"
            ? { separator: "demucs", transcriber: "game_f0" }
            : quality === "high"
              ? { separator: "demucs", transcriber: "basic_pitch" }
              : { separator: "fake", transcriber: "fake" },
      }),
    });
  }
  getJob(id: string): Promise<JobResponse> {
    return this.request(`/v1/jobs/${id}`);
  }
  getProject(id: string): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}`);
  }
  updateStructure(id: string, request: StructurePatch): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/structure`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  createProject(uploadId: string): Promise<ScoreProject> {
    return this.request("/v1/projects", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ upload_id: uploadId }),
    });
  }
  listProjects(): Promise<ProjectSummary[]> {
    return this.request("/v1/projects");
  }
  listProjectCatalog(): Promise<ProjectCatalogSummary[]> {
    return this.request("/v1/project-catalog");
  }
  renameProject(id: string, expectedRevision: number, name: string): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/name`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, name }),
    });
  }
  renameAudioProject(id: string, name: string): Promise<UploadResponse> {
    return this.request(`/v1/uploads/${id}/name`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ expected_revision: 1, name }),
    });
  }
  deleteUpload(id: string): Promise<void> {
    return this.request(`/v1/uploads/${id}`, { method: "DELETE" });
  }
  deleteProject(id: string): Promise<void> {
    return this.request(`/v1/projects/${id}`, { method: "DELETE" });
  }
  bulkDeleteProjects(request: ProjectBulkDeleteRequest): Promise<ProjectBulkDeleteResponse> {
    return this.request("/v1/projects/bulk-delete", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  updateProject(
    id: string,
    expectedRevision: number,
    notes: ScoreProjectNote[],
  ): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, notes }),
    });
  }
  reviewBoundarySuggestion(
    id: string,
    suggestionId: string,
    request: BoundarySuggestionReviewRequest,
  ): Promise<ScoreProject> {
    return this.request(
      `/v1/projects/${id}/boundary-suggestions/${suggestionId}`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(request),
      },
    );
  }
  reviewBoundaryBatch(id: string, request: BoundaryBatchReviewRequest): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/boundary-suggestions/batch`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  updateAudioAlignment(id: string, request: AudioAlignmentRequest): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/alignment`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  requantizeProject(
    id: string,
    request: RequantizeRequest,
  ): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/requantize`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  exportUrl(
    id: string,
    format: ProjectExportFormat,
    version: "score" | "performance" = "score",
  ): string {
    const query = format === "midi" ? `?version=${version}` : "";
    return `${this.baseUrl}/v1/projects/${id}/exports/${format}${query}`;
  }
  async downloadExport(
    id: string,
    format: ProjectExportFormat,
    version: "score" | "performance" = "score",
  ): Promise<ProjectExportDownload> {
    const response = await fetch(this.exportUrl(id, format, version));
    if (!response.ok) await this.fail(response);
    const disposition = response.headers.get("content-disposition") || "";
    const match = /filename="?([^";]+)"?/i.exec(disposition);
    return {
      blob: await response.blob(),
      fileName: match?.[1] || `${id}.${format}`,
    };
  }
  audioUrl(id: string, variant: "source" | "vocals" = "source"): string {
    return `${this.baseUrl}/v1/projects/${id}/audio${variant === "vocals" ? "?variant=vocals" : ""}`;
  }
  async getF0Track(id: string): Promise<F0Frame[]> {
    const response = await fetch(`${this.baseUrl}/v1/projects/${id}/evidence/f0`);
    if (!response.ok) await this.fail(response);
    return (await response.text())
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line) as F0Frame);
  }
  refineMelody(
    id: string,
    expectedRevision: number,
    options: MelodyOptions,
  ): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/melody`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, ...options }),
    });
  }
  alignLyrics(id: string, request: LyricsAlignRequest): Promise<ScoreProject> {
    return this.request(`/v1/projects/${id}/lyrics`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(request),
    });
  }
  cancelJob(id: string): Promise<JobResponse> {
    return this.request(`/v1/jobs/${id}/cancel`, { method: "POST" });
  }
  retryJob(id: string): Promise<JobResponse> {
    return this.request(`/v1/jobs/${id}/retry`, { method: "POST" });
  }
  async waitForJob(
    id: string,
    onProgress: (job: JobResponse) => void,
    signal?: AbortSignal,
  ): Promise<JobResponse> {
    while (true) {
      if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
      const job = await this.getJob(id);
      onProgress(job);
      if (job.status === "completed") return job;
      if (job.status === "failed" || job.status === "cancelled")
        throw new Error(job.error_message ?? `Job ${job.status}`);
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }

  waitForJobEvents(
    id: string,
    onProgress: (job: JobResponse) => void,
    signal?: AbortSignal,
  ): Promise<JobResponse> {
    if (typeof EventSource === "undefined")
      return this.waitForJob(id, onProgress, signal);
    return new Promise((resolve, reject) => {
      const events = new EventSource(`${this.baseUrl}/v1/jobs/${id}/events`);
      let receivedEvent = false;
      const close = () => events.close();
      signal?.addEventListener(
        "abort",
        () => {
          close();
          reject(new DOMException("Cancelled", "AbortError"));
        },
        { once: true },
      );
      events.addEventListener("progress", (event) => {
        receivedEvent = true;
        const job = JSON.parse(
          (event as MessageEvent<string>).data,
        ) as JobResponse;
        onProgress(job);
        if (job.status === "completed") {
          close();
          resolve(job);
        } else if (job.status === "failed" || job.status === "cancelled") {
          close();
          reject(new Error(job.error_message ?? `Job ${job.status}`));
        }
      });
      events.onerror = () => {
        close();
        if (receivedEvent)
          reject(new Error("Job progress stream ended unexpectedly"));
        else this.waitForJob(id, onProgress, signal).then(resolve, reject);
      };
    });
  }
}
