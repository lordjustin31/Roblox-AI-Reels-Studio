/**
 * Shared TypeScript types for the Roblox AI Reels Studio frontend.
 *
 * These types describe the shape of sample/demo data and backend API contracts.
 * All sample data is explicitly labeled as demo data - no actual AI videos
 * or generated content is claimed to exist.
 */

export type ProjectStatus = 'draft' | 'planning' | 'generating' | 'completed' | 'archived';

export interface Project {
  id: string;
  title: string;
  status: ProjectStatus;
  duration: number; // in seconds
  lastModified: string; // ISO date string
  description?: string;
  thumbnail?: string;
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