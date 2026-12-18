import type { Project, WorkflowStage } from '@/types';
import { DashboardStatsGrid } from '@/components/dashboard/StatCard';
import { RecentProjects } from '@/components/dashboard/RecentProjects';
import { ProductionWorkflow } from '@/components/dashboard/ProductionWorkflow';

/**
 * Dashboard - Main landing page for Roblox AI Reels Studio.
 *
 * All project data shown here is explicitly labeled sample/demo data.
 * No actual AI videos or generated content is claimed to exist.
 */

const SAMPLE_PROJECTS: Project[] = [
  {
    id: 'proj-001',
    title: 'Neon City Mystery',
    status: 'completed',
    duration: 58,
    lastModified: '2026-12-17T14:30:00Z',
    description: 'A cyberpunk-inspired short set in a rainy Roblox metropolis.',
    thumbnail: undefined,
  },
  {
    id: 'proj-002',
    title: 'Forest Quest',
    status: 'draft',
    duration: 0,
    lastModified: '2026-12-15T09:15:00Z',
    description: 'Early storyboard for a fantasy adventure in an enchanted Roblox forest.',
    thumbnail: undefined,
  },
  {
    id: 'proj-003',
    title: 'Space Station Escape',
    status: 'planning',
    duration: 0,
    lastModified: '2026-12-14T20:45:00Z',
    description: 'Sci-fi escape story aboard a lunar research station.',
    thumbnail: undefined,
  },
  {
    id: 'proj-004',
    title: 'Café Chronicles',
    status: 'draft',
    duration: 0,
    lastModified: '2026-12-12T11:20:00Z',
    description: 'Slice-of-life story set in a cozy Roblox neighborhood café.',
    thumbnail: undefined,
  },
];

const WORKFLOW_STAGES: WorkflowStage[] = [
  {
    id: 'story',
    title: 'AI Story Generation',
    description: 'Generate original story concepts and scripts',
    status: 'pending',
  },
  {
    id: 'characters',
    title: 'Character Creation',
    description: 'Design and manage consistent characters',
    status: 'pending',
  },
  {
    id: 'storyboard',
    title: 'Storyboard Planning',
    description: 'Plan scenes and shot sequences',
    status: 'pending',
  },
  {
    id: 'video',
    title: 'AI Image & Video Generation',
    description: 'Generate visual assets for each scene',
    status: 'pending',
  },
  {
    id: 'voice',
    title: 'Voice Studio',
    description: 'Generate AI voice narration and dialogue',
    status: 'pending',
  },
  {
    id: 'captions',
    title: 'Captions, Music & SFX',
    description: 'Add captions, background music, and sound effects',
    status: 'pending',
  },
  {
    id: 'assembly',
    title: 'Video Assembly & Export',
    description: 'Assemble with FFmpeg and export MP4',
    status: 'disabled',
  },
];

const DASHBOARD_STATS = {
  totalProjects: SAMPLE_PROJECTS.length,
  videosGenerated: SAMPLE_PROJECTS.filter((p) => p.status === 'completed').length,
  draftProjects: SAMPLE_PROJECTS.filter((p) => p.status === 'draft').length,
};

export function Dashboard() {
  return (
    <main className="dashboard-page">
      <header className="dashboard-header">
        <div className="header-content">
          <h1 className="page-title">Dashboard</h1>
          <p className="page-subtitle">
            Welcome back to Roblox AI Reels Studio. All data shown below is sample/demo data.
          </p>
        </div>
        <div className="header-actions">
          <button className="btn-primary" aria-label="Create New Video">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="btn-icon"
            >
              <line x1="12" y1="5" x2="12" y2="19" />
              <line x1="5" y1="12" x2="19" y2="12" />
            </svg>
            Create New Video
          </button>
        </div>
      </header>

      <DashboardStatsGrid stats={DASHBOARD_STATS} />

      <RecentProjects projects={SAMPLE_PROJECTS} />

      <ProductionWorkflow stages={WORKFLOW_STAGES} />
    </main>
  );
}