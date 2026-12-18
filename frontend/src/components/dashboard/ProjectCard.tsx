import type { Project } from '@/types';

interface ProjectCardProps {
  project: Project;
}

export function ProjectCard({ project }: ProjectCardProps) {
  const statusColors: Record<string, string> = {
    draft: '#a1a1aa',
    planning: '#c084fc',
    generating: '#3b82f6',
    completed: '#22c55e',
    archived: '#71717a',
  };

  const statusColor = statusColors[project.status] ?? '#a1a1aa';

  return (
    <article className="project-card">
      <div className="project-info">
        <div className="project-status-badge" style={{ color: statusColor }}>
          {project.status.charAt(0).toUpperCase() + project.status.slice(1)}
        </div>
        <h3 className="project-title">{project.title}</h3>
        <p className="project-meta">
          Duration {Math.floor(project.duration / 60)}:{String(project.duration % 60).padStart(2, '0')}
          &nbsp;•&nbsp;
          Last modified {new Date(project.lastModified).toLocaleDateString()}
        </p>
      </div>
    </article>
  );
}