import {
  useState,
  useEffect,
  useCallback,
  useRef,
} from 'react';
import type {
  FormEvent,
  ChangeEvent,
  FocusEvent,
  MouseEvent,
} from 'react';
import type {
  Project,
  ProjectCreate,
  ProjectUpdate,
  ProjectStatus,
  ApiErrorBody,
} from '@/types';
import {
  fetchProjects,
  fetchProject,
  createProject,
  updateProject,
  deleteProject,
  ApiError,
} from '@/api/client';

const INITIAL_FORM: ProjectCreate = {
  title: '',
  description: '',
  status: 'planning',
  duration: 0,
};

type PageView = 'list' | 'create' | 'edit' | 'detail';

export function Projects() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [view, setView] = useState<PageView>('list');
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);
  const [form, setForm] = useState<ProjectCreate>({ ...INITIAL_FORM });
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  // Tracks the project ID currently being deleted, to prevent duplicate DELETE
  // requests for the same project and to disable its Delete button in-flight.
  const [deletingProjectId, setDeletingProjectId] = useState<number | null>(null);

  // Tracks the most recent loadProjects() call so stale GET responses cannot
  // overwrite newer state from a more recent request.
  const pendingLoads = useRef(0);

  const loadProjects = useCallback(async () => {
    const loadId = ++pendingLoads.current;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchProjects();
      // Only apply state from the most recent request; discard results from
      // superseded (stale) GET calls.
      if (loadId === pendingLoads.current) {
        setProjects(data.projects);
        setTotal(data.total);
      }
    } catch (err) {
      if (loadId !== pendingLoads.current) {
        // Stale request failed — ignore; a newer request is in flight or done.
        return;
      }
      setError(
        err instanceof ApiError
          ? `Failed to load projects: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load projects'
      );
    } finally {
      if (loadId === pendingLoads.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  const clearForm = useCallback(() => {
    setForm({ ...INITIAL_FORM });
    setFormErrors({});
  }, []);

  const validateForm = useCallback((values: ProjectCreate): boolean => {
    const errors: Record<string, string> = {};
    if (!values.title || values.title.trim().length === 0) {
      errors.title = 'Title is required';
    } else if (values.title.length > 255) {
      errors.title = 'Title must be 255 characters or less';
    }
    if (values.description !== undefined && values.description !== null && values.description.length > 2000) {
      errors.description = 'Description must be 2000 characters or less';
    }
    const validStatuses: ProjectStatus[] = ['planning', 'draft', 'in_progress', 'completed'];
    if (values.status && !validStatuses.includes(values.status)) {
      errors.status = 'Invalid status';
    }
    if (values.duration !== undefined && (values.duration < 0 || !Number.isInteger(values.duration))) {
      errors.duration = 'Duration must be a non-negative whole number';
    }
    setFormErrors(errors);
    return Object.keys(errors).length === 0;
  }, []);

  const handleInputChange = useCallback((e: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
    const { name, value, type } = e.target;
    setForm((prev) => {
      const fieldName = name as keyof ProjectCreate;
      const next: Record<string, unknown> = { ...prev };
      if (type === 'number') {
        next[fieldName] = value === '' ? 0 : Number(value);
      } else {
        next[fieldName] = value;
      }
      return next as unknown as ProjectCreate;
    });
    if (formErrors[name]) {
      setFormErrors((prev) => {
        const next = { ...prev };
        delete next[name];
        return next;
      });
    }
  }, [formErrors]);

  const handleInputFocus = useCallback((e: FocusEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
    const { name } = e.target;
    if (formErrors[name]) {
      setFormErrors((prev) => {
        const next = { ...prev };
        delete next[name];
        return next;
      });
    }
  }, [formErrors]);

  const handleCreateSubmit = useCallback(
    async (e: FormEvent) => {
      e.preventDefault();
      if (!validateForm(form)) return;
      setSubmitting(true);
      setError(null);
      try {
        const payload: ProjectCreate = {
          title: form.title.trim(),
          description: form.description?.trim() || null,
          status: form.status,
          duration: form.duration,
        };
        const created = await createProject(payload);
        // Optimistically add the new project so it appears immediately without
        // relying exclusively on a subsequent GET request.
        setProjects((prev) => [created, ...prev]);
        setTotal((prev) => prev + 1);
        setSuccess('Project created successfully.');
        clearForm();
        setView('list');
        try {
          await loadProjects();
        } catch {
          // Refresh failed after a successful create. The project is already in
          // state; show a non-misleading message without clobbering the success.
          setError('Project created, but failed to refresh the project list.');
        }
      } catch (err) {
        setError(
          err instanceof ApiError
            ? `Failed to create project: ${(err.body as ApiErrorBody)?.detail || err.status}`
            : 'Failed to create project'
        );
      } finally {
        setSubmitting(false);
      }
    },
    [form, validateForm, clearForm, loadProjects]
  );

  const handleEditSubmit = useCallback(
    async (_e: FormEvent) => {
      if (!selectedProject) return;
      if (!validateForm(form as ProjectCreate)) return;
      setSubmitting(true);
      setError(null);
      try {
        const updates: ProjectUpdate = {};
        if (form.title.trim() !== selectedProject.title) updates.title = form.title.trim();
        if ((form.description?.trim() || null) !== selectedProject.description) {
          updates.description = form.description?.trim() || null;
        }
        if (form.status !== selectedProject.status) updates.status = form.status;
        if (form.duration !== selectedProject.duration) updates.duration = form.duration;
        if (Object.keys(updates).length === 0) {
          setSuccess('No changes detected.');
          setView('list');
          return;
        }
        const updated = await updateProject(selectedProject.id, updates);
        // Optimistically replace the updated project in state so it appears
        // immediately without relying exclusively on a subsequent GET request.
        setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
        setSuccess('Project updated successfully.');
        setView('list');
        try {
          await loadProjects();
        } catch {
          // Refresh failed after a successful update. The updated project is
          // already in state; show a non-misleading message without clobbering
          // the success.
          setError('Project updated, but failed to refresh the project list.');
        }
      } catch (err) {
        setError(
          err instanceof ApiError
            ? `Failed to update project: ${(err.body as ApiErrorBody)?.detail || err.status}`
            : 'Failed to update project'
        );
      } finally {
        setSubmitting(false);
      }
    },
    [selectedProject, form, validateForm, loadProjects]
  );

  const handleDeleteConfirm = useCallback(async (projectId: number) => {
    // Prevent duplicate DELETE requests for the same project while one is in flight.
    if (deletingProjectId === projectId) {
      return;
    }
    setError(null);
    setDeletingProjectId(projectId);
    try {
      await deleteProject(projectId);
      // Remove immediately so the UI reflects the deletion without waiting for
      // a GET refresh (HTTP 204 returns no body).
      setProjects((prev) => prev.filter((p) => p.id !== projectId));
      setTotal((prev) => Math.max(0, prev - 1));
      setSuccess('Project deleted successfully.');
      try {
        await loadProjects();
      } catch {
        // Refresh failed after a successful delete. The project is already
        // removed from state; show a non-misleading message without clobbering
        // the success.
        setError('Project deleted, but failed to refresh the project list.');
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Failed to delete project: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to delete project'
      );
    } finally {
      // Always clear the deleting state, whether the request succeeded or failed.
      if (deletingProjectId === projectId) {
        setDeletingProjectId(null);
      }
    }
  }, [deletingProjectId, loadProjects]);

  const handleViewProject = useCallback(async (projectId: number) => {
    setLoading(true);
    setError(null);
    try {
      const project = await fetchProject(projectId);
      setSelectedProject(project);
      setView('detail');
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Failed to load project: ${(err.body as ApiErrorBody)?.detail || err.status}`
          : 'Failed to load project'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  const startCreate = useCallback(() => {
    clearForm();
    setView('create');
    setError(null);
    setSuccess(null);
  }, [clearForm]);

  const startEdit = useCallback((project: Project) => {
    setForm({
      title: project.title,
      description: project.description || '',
      status: project.status,
      duration: project.duration,
    });
    setSelectedProject(project);
    setView('edit');
    setError(null);
    setSuccess(null);
  }, []);

  const backToList = useCallback(() => {
    setView('list');
    setSelectedProject(null);
    clearForm();
    setError(null);
    setSuccess(null);
  }, [clearForm]);

  const formatDate = (isoString: string) => {
    try {
      return new Date(isoString).toLocaleDateString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
      });
    } catch {
      return isoString;
    }
  };

  const statusLabel = (status: ProjectStatus) =>
    status.charAt(0).toUpperCase() + status.slice(1).replace('_', ' ');

  const statusColor: Record<ProjectStatus, string> = {
    planning: '#c084fc',
    draft: '#a1a1aa',
    in_progress: '#3b82f6',
    completed: '#22c55e',
  };

  // ==================================================================
  // CREATE view
  // ==================================================================
  if (view === 'create') {
    return (
      <main className="page-container">
        <div className="page-actions">
          <button className="btn-secondary" onClick={backToList}>
            ← Back to Projects
          </button>
        </div>
        <header className="page-header">
          <h1 className="page-title">Create Project</h1>
          <p className="page-description">
            Enter the details for a new Roblox AI Reels Studio project.
          </p>
        </header>

        {error && <div className="alert alert-error">{error}</div>}
        {success && <div className="alert alert-success">{success}</div>}

        <form className="project-form" onSubmit={handleCreateSubmit}>
          <div className="form-group">
            <label htmlFor="title">Project Title <span className="required">*</span></label>
            <input
              id="title"
              name="title"
              type="text"
              value={form.title}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              maxLength={255}
              autoFocus
              disabled={submitting}
            />
            {formErrors.title && <span className="form-error">{formErrors.title}</span>}
          </div>

          <div className="form-group">
            <label htmlFor="description">Description</label>
            <textarea
              id="description"
              name="description"
              value={form.description || ''}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              maxLength={2000}
              rows={4}
              disabled={submitting}
            />
            {formErrors.description && <span className="form-error">{formErrors.description}</span>}
            <p className="form-hint">Maximum 2000 characters.</p>
          </div>

          <div className="form-group">
            <label htmlFor="status">Status</label>
            <select
              id="status"
              name="status"
              value={form.status}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              disabled={submitting}
            >
              <option value="planning">Planning</option>
              <option value="draft">Draft</option>
              <option value="in_progress">In Progress</option>
              <option value="completed">Completed</option>
            </select>
            {formErrors.status && <span className="form-error">{formErrors.status}</span>}
          </div>

          <div className="form-group">
            <label htmlFor="duration">Duration (seconds)</label>
            <input
              id="duration"
              name="duration"
              type="number"
              value={form.duration}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              min="0"
              disabled={submitting}
            />
            {formErrors.duration && <span className="form-error">{formErrors.duration}</span>}
            <p className="form-hint">Duration in seconds. Must be a whole number.</p>
          </div>

          <div className="form-actions">
            <button type="button" className="btn-secondary" onClick={backToList}>
              Cancel
            </button>
            <button type="submit" className="btn-primary" disabled={submitting}>
              {submitting ? 'Creating...' : 'Create Project'}
            </button>
          </div>
        </form>
      </main>
    );
  }

  // ==================================================================
  // EDIT view
  // ==================================================================
  if (view === 'edit' && selectedProject) {
    return (
      <main className="page-container">
        <div className="page-actions">
          <button className="btn-secondary" onClick={backToList}>
            ← Back to Projects
          </button>
        </div>
        <header className="page-header">
          <h1 className="page-title">Edit Project</h1>
          <p className="page-description">
            Edit the details for "{selectedProject.title}".
          </p>
        </header>

        {error && <div className="alert alert-error">{error}</div>}
        {success && <div className="alert alert-success">{success}</div>}

        <form className="project-form" onSubmit={handleEditSubmit}>
          <div className="form-group">
            <label htmlFor="title">Project Title <span className="required">*</span></label>
            <input
              id="title"
              name="title"
              type="text"
              value={form.title}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              maxLength={255}
              autoFocus
              disabled={submitting}
            />
            {formErrors.title && <span className="form-error">{formErrors.title}</span>}
          </div>

          <div className="form-group">
            <label htmlFor="description">Description</label>
            <textarea
              id="description"
              name="description"
              value={form.description || ''}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              maxLength={2000}
              rows={4}
              disabled={submitting}
            />
            {formErrors.description && <span className="form-error">{formErrors.description}</span>}
            <p className="form-hint">Maximum 2000 characters.</p>
          </div>

          <div className="form-group">
            <label htmlFor="status">Status</label>
            <select
              id="status"
              name="status"
              value={form.status}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              disabled={submitting}
            >
              <option value="planning">Planning</option>
              <option value="draft">Draft</option>
              <option value="in_progress">In Progress</option>
              <option value="completed">Completed</option>
            </select>
            {formErrors.status && <span className="form-error">{formErrors.status}</span>}
          </div>

          <div className="form-group">
            <label htmlFor="duration">Duration (seconds)</label>
            <input
              id="duration"
              name="duration"
              type="number"
              value={form.duration}
              onChange={handleInputChange}
              onFocus={handleInputFocus}
              min="0"
              disabled={submitting}
            />
            {formErrors.duration && <span className="form-error">{formErrors.duration}</span>}
            <p className="form-hint">Duration in seconds. Must be a whole number.</p>
          </div>

          <div className="form-actions">
            <button type="button" className="btn-secondary" onClick={backToList}>
              Cancel
            </button>
            <button type="submit" className="btn-primary" disabled={submitting}>
              {submitting ? 'Updating...' : 'Save Changes'}
            </button>
          </div>
        </form>
      </main>
    );
  }

  // ==================================================================
  // DETAIL view
  // ==================================================================
  if (view === 'detail' && selectedProject) {
    return (
      <main className="page-container">
        <div className="page-actions">
          <button className="btn-secondary" onClick={backToList}>
            ← Back to Projects
          </button>
        </div>
        <header className="page-header">
          <h1 className="page-title">Project Details</h1>
          <p className="page-description">
            View details for "{selectedProject.title}".
          </p>
        </header>

        {error && <div className="alert alert-error">{error}</div>}
        {success && <div className="alert alert-success">{success}</div>}

        <section className="project-detail">
          <div className="detail-row">
            <span className="detail-label">Title</span>
            <span className="detail-value">{selectedProject.title}</span>
          </div>
          <div className="detail-row">
            <span className="detail-label">Status</span>
            <span
              className="detail-value"
              style={{ color: statusColor[selectedProject.status] ?? '#a1a1aa', fontWeight: 600 }}
            >
              {statusLabel(selectedProject.status)}
            </span>
          </div>
          <div className="detail-row">
            <span className="detail-label">Description</span>
            <span className="detail-value">
              {selectedProject.description || 'No description'}
            </span>
          </div>
          <div className="detail-row">
            <span className="detail-label">Duration</span>
            <span className="detail-value">
              {Math.floor(selectedProject.duration / 60)}:{String(selectedProject.duration % 60).padStart(2, '0')}
              ({selectedProject.duration} seconds)
            </span>
          </div>
          <div className="detail-row">
            <span className="detail-label">ID</span>
            <span className="detail-value">#{selectedProject.id}</span>
          </div>
          <div className="detail-row">
            <span className="detail-label">Created</span>
            <span className="detail-value">{formatDate(selectedProject.created_at)}</span>
          </div>
          <div className="detail-row">
            <span className="detail-label">Last Updated</span>
            <span className="detail-value">{formatDate(selectedProject.updated_at)}</span>
          </div>
        </section>

        <div className="project-actions">
          <button className="btn-secondary" onClick={() => startEdit(selectedProject)}>
            Edit
          </button>
          <button
            className="btn-danger"
            disabled={deletingProjectId === selectedProject?.id}
            onClick={() => {
              if (window.confirm(`Are you sure you want to delete "${selectedProject.title}"?`)) {
                handleDeleteConfirm(selectedProject.id);
              }
            }}
          >
            {deletingProjectId === selectedProject?.id ? 'Deleting...' : 'Delete'}
          </button>
          <button type="button" className="btn-secondary" onClick={backToList}>
            Back to List
          </button>
        </div>
      </main>
    );
  }

  // ==================================================================
  // LIST view (default)
  // ==================================================================
  return (
    <main className="page-container">
      <div className="page-actions">
        <button className="btn-primary" onClick={startCreate}>
          + New Project
        </button>
      </div>
      <header className="page-header">
        <h1 className="page-title">Projects</h1>
        <p className="page-description">
          Manage your Roblox AI Reels Studio projects. {total} project{total !== 1 ? 's' : ''} found.
        </p>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {success && <div className="alert alert-success">{success}</div>}

      {loading ? (
        <div className="empty-state">
          <p>Loading projects...</p>
        </div>
      ) : projects.length === 0 ? (
        <div className="empty-state">
          <p>No projects yet. Create your first project to get started.</p>
        </div>
      ) : (
        <div className="projects-table-wrap">
          <table className="projects-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Status</th>
                <th>Description</th>
                <th>Duration</th>
                <th>Created</th>
                <th className="actions-col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {projects.map((project) => (
                <tr key={project.id} className="project-row">
                  <td className="cell-title">
                    <button
                      className="title-link"
                      onClick={() => handleViewProject(project.id)}
                    >
                      {project.title}
                    </button>
                  </td>
                  <td>
                    <span
                      className="status-badge"
                      style={{ color: statusColor[project.status] ?? '#a1a1aa' }}
                    >
                      {statusLabel(project.status)}
                    </span>
                  </td>
                  <td className="cell-description">
                    {project.description || '—'}
                  </td>
                  <td className="cell-duration">
                    {Math.floor(project.duration / 60)}:{String(project.duration % 60).padStart(2, '0')}
                  </td>
                  <td className="cell-date">{formatDate(project.created_at)}</td>
                  <td className="cell-actions">
                    <button
                      className="icon-btn"
                      title="View details"
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        handleViewProject(project.id);
                      }}
                    >
                      👁
                    </button>
                    <button
                      className="icon-btn"
                      title="Edit"
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        startEdit(project);
                      }}
                    >
                      ✏
                    </button>
                    <button
                      className="icon-btn btn-delete"
                      title="Delete"
                      disabled={deletingProjectId === project.id}
                      onClick={(e: MouseEvent) => {
                        e.stopPropagation();
                        if (
                          window.confirm(
                            `Are you sure you want to delete "${project.title}"?`
                          )
                        ) {
                          handleDeleteConfirm(project.id);
                        }
                      }}
                    >
                      {deletingProjectId === project.id ? 'Deleting...' : '🗑'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}