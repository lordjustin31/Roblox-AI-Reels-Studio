import {
  useState,
  useEffect,
  useCallback,
} from 'react';
import type { Project, WorkflowStage } from '@/types';
import { DashboardStatsGrid } from '@/components/dashboard/StatCard';
import { RecentProjects } from '@/components/dashboard/RecentProjects';
import { ProductionWorkflow } from '@/components/dashboard/ProductionWorkflow';
import { fetchProjects, ApiError } from '@/api/client';
import type { ApiErrorBody } from '@/types';
import '@/components/dashboard/Dashboard.css';

/**
 * Dashboard - Main landing page for Roblox AI Reels Studio.
 *
 * Project statistics and recent projects are fetched from the real backend
 * at /api/projects. Sample/demo project records have been removed — only
 * actual backend records are displayed.
 *
 * Generated videos are shown as zero until real video generation and
 * export are implemented in a future milestone.
 */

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

export function Dashboard() {
  const [projects, setProjects] = useState<Project[]>([]);
  // Backend-reported total number of projects (may differ from projects.length
  // if pagination is added later).
  const [totalProjectsFromBackend, setTotalProjectsFromBackend] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchProjects();
      setProjects(data.projects);
      setTotalProjectsFromBackend(data.total);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Failed to load projects: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load projects'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  const totalProjects = totalProjectsFromBackend;
  const draftProjects = projects.filter((p) => p.status === 'draft').length;
  // videosGenerated is zero until real video generation/export exists.
  const videosGenerated = 0;

  if (loading) {
    return (
      <main className="dashboard-page">
        <header className="dashboard-header">
          <div className="header-content">
            <h1 className="page-title">Dashboard</h1>
            <p className="page-subtitle">
              Welcome back to Roblox AI Reels Studio.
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
        <div className="empty-state">
          <p>Loading dashboard...</p>
        </div>
      </main>
    );
  }

  return (
    <main className="dashboard-page">
      <header className="dashboard-header">
        <div className="header-content">
          <h1 className="page-title">Dashboard</h1>
          <p className="page-subtitle">
            Welcome back to Roblox AI Reels Studio. Your projects and statistics
            are loaded from your workspace.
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

      {error && (
        <div className="alert alert-error" style={{ margin: '0 0 24px 0' }}>
          {error}
        </div>
      )}

      <DashboardStatsGrid
        stats={{
          totalProjects,
          videosGenerated,
          draftProjects,
        }}
      />

      <RecentProjects projects={projects} />

      <ProductionWorkflow stages={WORKFLOW_STAGES} />
    </main>
  );
}
