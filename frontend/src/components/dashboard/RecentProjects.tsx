import type { Project } from '@/types';
import { ProjectCard } from './ProjectCard';

interface RecentProjectsProps {
  projects: Project[];
}

export function RecentProjects({ projects }: RecentProjectsProps) {
  return (
    <section className="recent-projects">
      <div className="section-header">
        <h2 className="section-title">Recent Projects</h2>
        <p className="section-subtitle">
          Sample/demo projects only — no actual AI videos have been generated yet.
        </p>
      </div>
      <div className="projects-list">
        {projects.map((project) => (
          <ProjectCard key={project.id} project={project} />
        ))}
      </div>
    </section>
  );
}