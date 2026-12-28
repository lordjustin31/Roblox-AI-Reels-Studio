/**
 * API Client
 *
 * Thin wrapper around the browser's native fetch API for calling the Roblox AI Reels Studio
 * FastAPI backend. This is intentionally minimal - no AI provider integrations, no auth,
 * no fake backend functionality. It simply provides typed request helpers that consume
 * the API_CONFIG base URL.
 */

import { API_CONFIG } from './config';
import type {
  Project,
  ProjectCreate,
  ProjectUpdate,
  ProjectListResponse,
  StoryCreate,
  StoryUpdate,
  StoryResponse,
  StoryListResponse,
  SceneCreate,
  SceneUpdate,
  SceneResponse,
  SceneListResponse,
  SceneReorderRequest,
  SceneCharacterLink,
  SceneEnvironmentLink,
  StoryGenerationRequest,
  StoryGenerationResponse,
  StorySaveRequest,
  AssetExtractionResponse,
  Character,
  Environment,
  AssetApprovalRequest,
  AssetApprovalResponse,
  SceneKeyframeResponse,
  SceneKeyframeListResponse,
   SceneKeyframeGenerateResponse,
   SceneVideoResponse,
   SceneVideoListResponse,
} from '@/types';

export class ApiError extends Error {
  status: number;
  body?: unknown;

  constructor(message: string, status: number, body?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/**
 * Performs an HTTP request to the configured backend.
 *
 * @param endpoint - The API endpoint path (relative to BASE_URL)
 * @param options - Fetch options (method, headers, body, etc.)
 * @returns Parsed JSON response body
 */
async function request<T = unknown>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const url = `${API_CONFIG.BASE_URL}${endpoint}`;

  const headers: Record<string, string> = Object.assign(
    {},
    options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' },
    options.headers as Record<string, string>
  );

  const response = await fetch(url, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = await response.text();
    }
    throw new ApiError(
      `API request failed: ${response.status} ${response.statusText}`,
      response.status,
      body
    );
  }

  // 204 No Content and 205 Reset Content have no body; do not attempt to parse.
  if (response.status === 204 || response.status === 205) {
    return undefined as unknown as T;
  }

  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await response.json()) as T;
  }
  return (await response.text()) as unknown as T;
}

/**
 * GET helper.
 */
export async function get<T = unknown>(endpoint: string): Promise<T> {
  return request<T>(endpoint, { method: 'GET' });
}

/**
 * POST helper with an optional JSON body.
 */
export async function post<T = unknown>(
  endpoint: string,
  body?: unknown,
  isFormData = false
): Promise<T> {
  const init: RequestInit = {
    method: 'POST',
  };

  if (body !== undefined) {
    if (isFormData || body instanceof FormData) {
      init.body = body as BodyInit;
    } else {
      init.body = JSON.stringify(body);
    }
  }

  return request<T>(endpoint, init);
}

/**
 * PUT helper with an optional JSON body.
 */
export async function put<T = unknown>(
  endpoint: string,
  body?: unknown
): Promise<T> {
  return request<T>(endpoint, {
    method: 'PUT',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

/**
 * DELETE helper.
 */
export async function del<T = unknown>(endpoint: string): Promise<T> {
  return request<T>(endpoint, { method: 'DELETE' });
}

/**
 * Health check against the backend /api/health endpoint.
 * Returns true if the backend is reachable and healthy.
 */
export async function healthCheck(): Promise<boolean> {
  try {
    await get(API_CONFIG.ENDPOINTS.HEALTH);
    return true;
  } catch {
    return false;
  }
}

/**
 * Fetch all projects from the backend.
 */
export async function fetchProjects(): Promise<ProjectListResponse> {
  return get<ProjectListResponse>(API_CONFIG.ENDPOINTS.PROJECTS);
}

/**
 * Fetch a single project by ID.
 */
export async function fetchProject(projectId: number): Promise<Project> {
  return get<Project>(`${API_CONFIG.ENDPOINTS.PROJECTS}/${projectId}`);
}

/**
 * Create a new project.
 */
export async function createProject(project: ProjectCreate): Promise<Project> {
  return post<Project>(API_CONFIG.ENDPOINTS.PROJECTS, project);
}

/**
 * Update an existing project by ID.
 */
export async function updateProject(
  projectId: number,
  updates: ProjectUpdate
): Promise<Project> {
  return put<Project>(`${API_CONFIG.ENDPOINTS.PROJECTS}/${projectId}`, updates);
}

/**
 * Delete a project by ID.
 */
export async function deleteProject(projectId: number): Promise<void> {
  return del<void>(`${API_CONFIG.ENDPOINTS.PROJECTS}/${projectId}`);
}

// ---------------------------------------------------------------------------
// Story API functions
// ---------------------------------------------------------------------------

/**
 * Fetch stories with optional pagination and project filtering.
 */
export async function fetchStories(
  projectId?: number,
  skip = 0,
  limit = 100
): Promise<StoryListResponse> {
  const params = new URLSearchParams();
  if (projectId !== undefined) params.set('project_id', String(projectId));
  params.set('skip', String(skip));
  params.set('limit', String(limit));
  return get<StoryListResponse>(`${API_CONFIG.ENDPOINTS.STORIES}?${params.toString()}`);
}

/**
 * Fetch a single story by ID (includes scenes).
 */
export async function fetchStory(storyId: number): Promise<StoryResponse> {
  return get<StoryResponse>(`${API_CONFIG.ENDPOINTS.STORIES}/${storyId}`);
}

/**
 * Create a new story linked to a project.
 */
export async function createStory(story: StoryCreate): Promise<StoryResponse> {
  return post<StoryResponse>(API_CONFIG.ENDPOINTS.STORIES, story);
}

/**
 * Update an existing story by ID.
 */
export async function updateStory(
  storyId: number,
  updates: StoryUpdate
): Promise<StoryResponse> {
  return put<StoryResponse>(`${API_CONFIG.ENDPOINTS.STORIES}/${storyId}`, updates);
}

/**
 * Delete a story by ID. Associated scenes are cascade-deleted.
 */
export async function deleteStory(storyId: number): Promise<void> {
  return del<void>(`${API_CONFIG.ENDPOINTS.STORIES}/${storyId}`);
}

// ---------------------------------------------------------------------------
// Scene API functions
// ---------------------------------------------------------------------------

/**
 * Fetch scenes with optional pagination and story filtering.
 */
export async function fetchScenes(
  storyId?: number,
  skip = 0,
  limit = 100
): Promise<SceneListResponse> {
  const params = new URLSearchParams();
  if (storyId !== undefined) params.set('story_id', String(storyId));
  params.set('skip', String(skip));
  params.set('limit', String(limit));
  return get<SceneListResponse>(`${API_CONFIG.ENDPOINTS.SCENES}?${params.toString()}`);
}

/**
 * Fetch a single scene by ID.
 */
export async function fetchScene(sceneId: number): Promise<SceneResponse> {
  return get<SceneResponse>(`${API_CONFIG.ENDPOINTS.SCENES}/${sceneId}`);
}

/**
 * Create a new scene linked to a story.
 */
export async function createScene(scene: SceneCreate): Promise<SceneResponse> {
  return post<SceneResponse>(API_CONFIG.ENDPOINTS.SCENES, scene);
}

/**
 * Update an existing scene by ID.
 */
export async function updateScene(
  sceneId: number,
  updates: SceneUpdate
): Promise<SceneResponse> {
  return put<SceneResponse>(`${API_CONFIG.ENDPOINTS.SCENES}/${sceneId}`, updates);
}

/**
 * Delete a scene by ID.
 */
export async function deleteScene(sceneId: number): Promise<void> {
  return del<void>(`${API_CONFIG.ENDPOINTS.SCENES}/${sceneId}`);
}

/**
 * Reorder scenes within a story.
 */
export async function reorderScenes(
  payload: SceneReorderRequest
): Promise<SceneResponse[]> {
  return post<SceneResponse[]>(`${API_CONFIG.ENDPOINTS.SCENES}/reorder`, payload);
}

/**
  * Fetch characters assigned to a scene.
  */
export async function fetchSceneCharacters(sceneId: number): Promise<Character[]> {
  return get<Character[]>(API_CONFIG.ENDPOINTS.SCENE_CHARACTERS(sceneId));
}

/**
  * Assign a character to a scene.
  */
export async function assignCharacterToScene(
  sceneId: number,
  link: SceneCharacterLink
): Promise<Character> {
  return post<Character>(API_CONFIG.ENDPOINTS.SCENE_CHARACTERS(sceneId), link);
}

/**
  * Remove a character assignment from a scene.
  */
export async function removeCharacterAssignment(
  sceneId: number,
  characterId: number
): Promise<void> {
  return del<void>(API_CONFIG.ENDPOINTS.SCENE_CHARACTER_DETAIL(sceneId, characterId));
}

/**
  * Fetch environments assigned to a scene.
  */
export async function fetchSceneEnvironments(sceneId: number): Promise<Environment[]> {
  return get<Environment[]>(API_CONFIG.ENDPOINTS.SCENE_ENVIRONMENTS(sceneId));
}

/**
  * Assign an environment to a scene.
  */
export async function assignEnvironmentToScene(
  sceneId: number,
  link: SceneEnvironmentLink
): Promise<Environment> {
  return post<Environment>(API_CONFIG.ENDPOINTS.SCENE_ENVIRONMENTS(sceneId), link);
}

/**
  * Remove an environment assignment from a scene.
  */
export async function removeEnvironmentAssignment(
  sceneId: number,
  environmentId: number
): Promise<void> {
  return del<void>(API_CONFIG.ENDPOINTS.SCENE_ENVIRONMENT_DETAIL(sceneId, environmentId));
}

// ---------------------------------------------------------------------------
// AI story generation API functions
// ---------------------------------------------------------------------------

/**
 * Generate a story from a premise via the AI provider.
 * Does NOT persist anything to the database.
 */
export async function generateStory(
  request: StoryGenerationRequest
): Promise<StoryGenerationResponse> {
  return post<StoryGenerationResponse>(
    API_CONFIG.ENDPOINTS.AI_GENERATE_STORY,
    request
  );
}

// ---------------------------------------------------------------------------
// AI asset extraction API functions
// ---------------------------------------------------------------------------

/**
 * Extract reusable character and environment asset proposals from a saved
 * story's scenes via the AI provider. Returns transient proposals with
 * backend-computed duplicate detection; nothing is persisted.
 */
export async function extractAssets(
  storyId: number
): Promise<AssetExtractionResponse> {
  return post<AssetExtractionResponse>(API_CONFIG.ENDPOINTS.AI_EXTRACT_ASSETS, {
    story_id: storyId,
  });
}

// ---------------------------------------------------------------------------
// Story–Asset association API functions
// ---------------------------------------------------------------------------

/**
 * Fetch characters associated with a story.
 */
export async function fetchStoryCharacters(storyId: number): Promise<Character[]> {
  return get<Character[]>(`${API_CONFIG.ENDPOINTS.STORIES}/${storyId}/characters`);
}

/**
 * Fetch environments associated with a story.
 */
export async function fetchStoryEnvironments(storyId: number): Promise<Environment[]> {
  return get<Environment[]>(`${API_CONFIG.ENDPOINTS.STORIES}/${storyId}/environments`);
}

/**
 * Submit approved asset proposals for a story. The backend creates or reuses
 * project assets and writes story associations in a single transaction.
 * Only {name, description, visual_description} may be sent per proposal.
 */
export async function approveStoryAssets(
  storyId: number,
  approval: AssetApprovalRequest
): Promise<AssetApprovalResponse> {
  return post<AssetApprovalResponse>(
    `${API_CONFIG.ENDPOINTS.STORIES}/${storyId}/assets/approve`,
    approval
  );
}

// ---------------------------------------------------------------------------
// Save generated story API functions
// ---------------------------------------------------------------------------

/**
 * Save a user-reviewed generated story and its scenes to the database.
 * Persists the story and all scenes in a single backend transaction.
 */
export async function saveGeneratedStory(
  request: StorySaveRequest
): Promise<StoryResponse> {
  return post<StoryResponse>(
    API_CONFIG.ENDPOINTS.SAVE_GENERATED_STORY,
    request
  );
}

// ---------------------------------------------------------------------------
// Scene keyframe API functions
// ---------------------------------------------------------------------------

/**
 * Fetch all keyframes belonging to a scene, ordered by version.
 */
export async function fetchSceneKeyframes(
  sceneId: number
): Promise<SceneKeyframeListResponse> {
  return get<SceneKeyframeListResponse>(
    API_CONFIG.ENDPOINTS.SCENE_KEYFRAMES_LIST(sceneId)
  );
}

/**
 * Upload a keyframe image file for a scene.
 * Sends the file as multipart/form-data and returns the created keyframe record.
 */
export async function uploadSceneKeyframe(
  sceneId: number,
  file: File
): Promise<SceneKeyframeResponse> {
  const formData = new FormData();
  formData.append('file', file);

  const url = `${API_CONFIG.BASE_URL}${API_CONFIG.ENDPOINTS.SCENE_KEYFRAMES_UPLOAD(sceneId)}`;

  const response = await fetch(url, {
    method: 'POST',
    body: formData,
  });

  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = await response.text();
    }
    throw new ApiError(
      `API request failed: ${response.status} ${response.statusText}`,
      response.status,
      body
    );
  }

  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await response.json()) as SceneKeyframeResponse;
  }
  return (await response.text()) as unknown as SceneKeyframeResponse;
}

/**
 * Set a keyframe as primary for its scene. The previous primary is demoted.
 */
export async function setKeyframePrimary(
  keyframeId: number
): Promise<SceneKeyframeResponse> {
  return put<SceneKeyframeResponse>(
    API_CONFIG.ENDPOINTS.SCENE_KEYFRAME_PRIMARY(keyframeId)
  );
}

/**
 * Delete a scene keyframe and its image file.
 */
export async function deleteSceneKeyframe(keyframeId: number): Promise<void> {
  return del<void>(API_CONFIG.ENDPOINTS.SCENE_KEYFRAME_DELETE(keyframeId));
}

/**
 * Construct the URL for serving a scene keyframe image file.
 */
export function keyframeFileUrl(keyframeId: number): string {
  return `${API_CONFIG.BASE_URL}${API_CONFIG.ENDPOINTS.SCENE_KEYFRAME_FILE(
    keyframeId
  )}`;
}

/**
 * Generate a keyframe image for a scene via the AI provider.
 * Returns the created keyframe record, the prompt used, and the provider name.
 */
export async function generateSceneKeyframe(
  sceneId: number,
): Promise<SceneKeyframeGenerateResponse> {
  return post<SceneKeyframeGenerateResponse>(
    API_CONFIG.ENDPOINTS.SCENE_KEYFRAME_GENERATE(sceneId),
    {}
  );
}

export async function fetchSceneVideos(sceneId: number): Promise<SceneVideoListResponse> {
  return get<SceneVideoListResponse>(API_CONFIG.ENDPOINTS.SCENE_VIDEOS(sceneId));
}

export async function uploadSceneVideo(
  sceneId: number,
  file: File,
): Promise<SceneVideoResponse> {
  const formData = new FormData();
  formData.append('file', file);
  return post<SceneVideoResponse>(
    API_CONFIG.ENDPOINTS.SCENE_VIDEO_UPLOAD(sceneId),
    formData
  );
}

export async function setVideoPrimary(
  videoId: number,
): Promise<void> {
  await put(API_CONFIG.ENDPOINTS.SCENE_VIDEO_SET_PRIMARY(videoId), {});
}

export async function deleteSceneVideo(
  videoId: number,
): Promise<void> {
  await del(API_CONFIG.ENDPOINTS.SCENE_VIDEO_DELETE(videoId));
}

export function videoFileUrl(videoId: number): string {
  return `${API_CONFIG.BASE_URL}${API_CONFIG.ENDPOINTS.SCENE_VIDEO_FILE(videoId)}`;
}
