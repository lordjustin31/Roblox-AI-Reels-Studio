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

export interface ApiErrorBody {
  detail?: string;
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