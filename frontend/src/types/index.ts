/**
 * Shared TypeScript types for the Roblox AI Reels Studio frontend.
 *
 * These types describe the shape of sample/demo data and backend API contracts.
 * All sample data is explicitly labeled as demo data - no actual AI videos
 * or generated content is claimed to exist.
 */

export type ProjectStatus = 'planning' | 'draft' | 'in_progress' | 'completed';

export interface Project {
  id: number;
  title: string;
  description: string | null;
  status: ProjectStatus;
  duration: number; // in seconds
  created_at: string; // ISO date string from backend
  updated_at: string; // ISO date string from backend
}

export interface ProjectCreate {
  title: string;
  description?: string | null;
  status?: ProjectStatus;
  duration?: number;
}

export interface ProjectUpdate {
  title?: string;
  description?: string | null;
  status?: ProjectStatus;
  duration?: number;
}

export interface ProjectListResponse {
  projects: Project[];
  total: number;
}

// ---------------------------------------------------------------------------
// Story types (matching backend schemas.py)
// ---------------------------------------------------------------------------

export type StoryStatus = 'draft' | 'generating' | 'completed' | 'failed';
export type StoryLanguage = 'en' | 'fil' | 'mixed';

export interface Story {
  id: number;
  project_id: number;
  title: string;
  hook: string | null;
  theme: string | null;
  language: StoryLanguage;
  status: StoryStatus;
  estimated_duration_seconds: number;
  created_at: string;
  updated_at: string;
  scenes: Scene[];
}

export interface StoryCreate {
  project_id: number;
  title: string;
  hook?: string | null;
  theme?: string | null;
  language?: StoryLanguage;
  status?: StoryStatus;
  estimated_duration_seconds?: number;
}

export interface StoryUpdate {
  title?: string;
  hook?: string | null;
  theme?: string | null;
  language?: StoryLanguage;
  status?: StoryStatus;
  estimated_duration_seconds?: number;
}

export interface StoryResponse {
  id: number;
  project_id: number;
  title: string;
  hook: string | null;
  theme: string | null;
  language: StoryLanguage;
  status: StoryStatus;
  estimated_duration_seconds: number;
  scenes: SceneResponse[];
  created_at: string;
  updated_at: string;
}

export interface StoryListResponse {
  stories: StoryResponse[];
  total: number;
}

// ---------------------------------------------------------------------------
// Scene types (matching backend schemas.py)
// ---------------------------------------------------------------------------

export type SceneStatus = 'pending' | 'completed';

export interface Scene {
  id: number;
  story_id: number;
  scene_number: number;
  order_index: number;
  title: string;
  description: string | null;
  dialogue_en: string[] | null;
  dialogue_filipino: string[] | null;
  duration_seconds: number | null;
  visual_prompt: string | null;
  audio_cues: string | null;
  status: SceneStatus;
  created_at: string;
  updated_at: string;
}

export interface SceneCreate {
  story_id: number;
  scene_number: number;
  order_index: number;
  title: string;
  description?: string | null;
  dialogue_en?: string[] | null;
  dialogue_filipino?: string[] | null;
  duration_seconds?: number | null;
  visual_prompt?: string | null;
  audio_cues?: string | null;
  status?: SceneStatus;
}

export interface SceneUpdate {
  scene_number?: number;
  order_index?: number;
  title?: string;
  description?: string | null;
  dialogue_en?: string[] | null;
  dialogue_filipino?: string[] | null;
  duration_seconds?: number | null;
  visual_prompt?: string | null;
  audio_cues?: string | null;
  status?: SceneStatus;
}

export interface SceneResponse {
  id: number;
  story_id: number;
  scene_number: number;
  order_index: number;
  title: string;
  description: string | null;
  dialogue_en: string[] | null;
  dialogue_filipino: string[] | null;
  duration_seconds: number | null;
  visual_prompt: string | null;
  audio_cues: string | null;
  status: SceneStatus;
  created_at: string;
  updated_at: string;
}

export interface SceneListResponse {
  scenes: SceneResponse[];
  total: number;
}

export interface SceneReorderRequest {
  story_id: number;
  scene_ids: number[];
}

export interface SceneCharacterLink {
  character_id: number;
}

export interface SceneEnvironmentLink {
  environment_id: number;
}

// ---------------------------------------------------------------------------
// AI story generation types (matching backend ai/story_generator.py)
// ---------------------------------------------------------------------------

export interface StoryGenerationRequest {
  premise: string;
  language: StoryLanguage;
  target_duration_seconds: number;
  scene_count: number;
}

export interface GeneratedScene {
  scene_number: number;
  order_index: number;
  title: string;
  description: string | null;
  dialogue_en: string[] | null;
  dialogue_filipino: string[] | null;
  duration_seconds: number | null;
  visual_prompt: string | null;
  audio_cues: string | null;
  status: string;
}

export interface StoryGenerationResponse {
  title: string;
  hook: string | null;
  theme: string | null;
  language: StoryLanguage;
  estimated_duration_seconds: number;
  scenes: GeneratedScene[];
}

// ---------------------------------------------------------------------------
// Save generated story request (matches backend schemas.StorySaveRequest)
// ---------------------------------------------------------------------------

export interface StorySaveRequest {
  project_id: number;
  title: string;
  hook?: string | null;
  theme?: string | null;
  language: StoryLanguage;
  status?: StoryStatus;
  estimated_duration_seconds?: number;
  scenes: GeneratedScene[];
}

// ---------------------------------------------------------------------------
// Scene video types (matching backend scene_video model)
// ---------------------------------------------------------------------------

// Scene video types consolidated below

// ---------------------------------------------------------------------------
// AI asset extraction types (matching backend ai/asset_extractor.py)
// ---------------------------------------------------------------------------

export interface AssetExtractionRequest {
  story_id: number;
}

export interface AssetProposal {
  name: string;
  description: string | null;
  visual_description: string | null;
  scene_ids: number[];
  is_duplicate: boolean;
  existing_asset_id: number | null;
  existing_asset_name: string | null;
}

export interface AssetExtractionResponse {
  characters: AssetProposal[];
  environments: AssetProposal[];
}

// ---------------------------------------------------------------------------
// Story–Asset association types (matching backend schemas.py)
// ---------------------------------------------------------------------------

export interface CharacterReference {
  id: number;
  version: number;
  file_path: string;
  is_primary: boolean;
  created_at: string;
  updated_at: string;
}

export interface Character {
  id: number;
  project_id: number;
  name: string;
  description: string | null;
  visual_description: string | null;
  status: string;
  references: CharacterReference[];
  created_at: string;
  updated_at: string;
}

export interface EnvironmentReference {
  id: number;
  version: number;
  file_path: string;
  is_primary: boolean;
  created_at: string;
  updated_at: string;
}

export interface Environment {
  id: number;
  project_id: number;
  name: string;
  description: string | null;
  visual_description: string | null;
  status: string;
  references: EnvironmentReference[];
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Batch asset approval types (matching backend schemas.py AssetApproval*)
// ---------------------------------------------------------------------------

export interface ApprovedCharacterProposal {
  name: string;
  description?: string | null;
  visual_description?: string | null;
}

export interface ApprovedEnvironmentProposal {
  name: string;
  description?: string | null;
  visual_description?: string | null;
}

export interface AssetApprovalRequest {
  characters: ApprovedCharacterProposal[];
  environments: ApprovedEnvironmentProposal[];
}

export interface ApprovedAssetResult {
  id: number;
  name: string;
  created: boolean;
}

export interface AssetApprovalResponse {
  story_id: number;
  project_id: number;
  characters: ApprovedAssetResult[];
  environments: ApprovedAssetResult[];
  created_count: number;
  reused_count: number;
}

export interface ApiErrorBody {
  detail?: string;
}

// ---------------------------------------------------------------------------
// Scene keyframe types (matching backend schemas.py SceneKeyframe*)
// ---------------------------------------------------------------------------

export interface SceneKeyframeResponse {
  id: number;
  scene_id: number;
  version: number;
  file_path: string;
  is_primary: boolean;
  created_at: string;
  updated_at: string;
}

export interface SceneKeyframeListResponse {
  keyframes: SceneKeyframeResponse[];
  total: number;
}

export interface SceneKeyframeGenerateResponse {
  keyframe: SceneKeyframeResponse;
  prompt_used: string;
  provider: string;
}

export interface WorkflowStage {
  id: string;
  title: string;
  description: string;
  status: 'pending' | 'active' | 'completed' | 'disabled';
}

export interface NavigationItem {
  id: string;
  label: string;
  href: string;
  icon: React.ReactNode;
}

export interface DashboardStats {
  totalProjects: number;
  videosGenerated: number;
  draftProjects: number;
}

// ---------------------------------------------------------------------------
// Scene video types (matching backend schemas.py SceneVideo*)
// ---------------------------------------------------------------------------

export type SceneVideoStatus = 'pending' | 'generating' | 'completed' | 'failed';

export interface SceneVideoResponse {
  id: number;
  scene_id: number;
  version: number;
  file_path: string;
  duration_seconds: number | null;
  status: SceneVideoStatus;
  is_primary: boolean;
  created_at: string;
  updated_at: string;
}

export interface SceneVideoListResponse {
  videos: SceneVideoResponse[];
  total: number;
}