import type { WorkflowStage } from '@/types';

interface ProductionWorkflowProps {
  stages: WorkflowStage[];
}

export function ProductionWorkflow({ stages }: ProductionWorkflowProps) {
  return (
    <section className="production-workflow">
      <div className="section-header">
        <h2 className="section-title">Production Workflow</h2>
        <p className="section-subtitle">
          Stages of AI-powered video creation for Roblox storytelling reels.
        </p>
      </div>
      <div className="workflow-track">
        {stages.map((stage, index) => (
          <div
            key={stage.id}
            className={`workflow-stage ${stage.status}`}
          >
            <div className="stage-marker">{index + 1}</div>
            <div className="stage-content">
              <h3 className="stage-title">{stage.title}</h3>
              <p className="stage-description">{stage.description}</p>
            </div>
            {index < stages.length - 1 && (
              <div className="stage-connector" />
            )}
          </div>
        ))}
      </div>
    </section>
  );
}