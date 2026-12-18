/**
 * API Configuration
 *
 * Central configuration for the frontend's connection to the Roblox AI Reels Studio
 * FastAPI backend. Uses Vite environment variables so the base URL can be changed
 * per environment without modifying source code.
 *
 * Available environment variables:
 *   VITE_API_BASE_URL  - Base URL of the FastAPI backend (default: http://127.0.0.1:8000)
 */

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000';

export const API_CONFIG = {
  BASE_URL: API_BASE_URL,
  ENDPOINTS: {
    HEALTH: '/api/health',
    ROOT: '/',
  } as const,
};

export type ApiEndpoint = (typeof API_CONFIG.ENDPOINTS)[keyof typeof API_CONFIG.ENDPOINTS];