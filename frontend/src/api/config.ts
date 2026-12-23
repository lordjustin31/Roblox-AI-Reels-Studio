/**
 * API Configuration
 *
 * Central configuration for the frontend's connection to the Roblox AI Reels Studio
 * FastAPI backend. Uses Vite environment variables so the base URL can be changed
 * per environment without modifying source code.
 *
 * Available environment variables:
 *   VITE_API_BASE_URL  - Base URL of the FastAPI backend (default: '' — relative requests use the Vite proxy)
 */

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

export const API_CONFIG = {
  BASE_URL: API_BASE_URL,
  ENDPOINTS: {
    HEALTH: '/api/health',
    ROOT: '/',
    PROJECTS: '/api/projects',
    STORIES: '/api/stories',
    SAVE_GENERATED_STORY: '/api/stories/save-generated',
    SCENES: '/api/scenes',
    SCENE_CHARACTERS: (sceneId: number) => `/api/scenes/${sceneId}/characters`,
    SCENE_CHARACTER_DETAIL: (sceneId: number, characterId: number) => `/api/scenes/${sceneId}/characters/${characterId}`,
    SCENE_ENVIRONMENTS: (sceneId: number) => `/api/scenes/${sceneId}/environments`,
    SCENE_ENVIRONMENT_DETAIL: (sceneId: number, environmentId: number) => `/api/scenes/${sceneId}/environments/${environmentId}`,
    AI: '/api/ai',
    AI_GENERATE_STORY: '/api/ai/generate-story',
    AI_EXTRACT_ASSETS: '/api/ai/extract-assets',
  } as const,
};

export type ApiEndpoint = (typeof API_CONFIG.ENDPOINTS)[keyof typeof API_CONFIG.ENDPOINTS];